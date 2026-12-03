import asyncio
import json

from panel import amp_cards
from panel.config import PanelConfig, ServerConfig
from panel.db import PanelDB
from panel.servers import ServerManager, ServerState


def make_instance(root, name, rcon_port=19999, password="pw", a2s=17777):
    conf = root / name / "arma-reforger" / "1874900" / "Configs"
    conf.mkdir(parents=True)
    (conf / "serverconfig.json").write_text(json.dumps(
        {"rcon": {"address": "0.0.0.0", "port": rcon_port, "password": password}, "a2s": {"port": a2s}}))
    (root / name / "arma-reforger" / "1874900" / "AReforgerMaster" / "logs").mkdir(parents=True)


def state(config):
    return ServerState(config)


def test_new_instance_becomes_a_server(tmp_path):
    make_instance(tmp_path, "OGEveron01")
    add, drop = amp_cards.plan({}, {"OGEveron01": {"FriendlyName": "OG Everon"}}, tmp_path)
    assert drop == []
    assert len(add) == 1
    c = add[0]
    assert (c.id, c.name, c.amp_instance) == ("ogeveron01", "OG Everon", "OGEveron01")
    assert (c.rcon_port, c.rcon_password, c.query_port) == (19999, "pw", 17777)
    assert c.log_dir.endswith("OGEveron01/arma-reforger/1874900/AReforgerMaster/logs")
    assert c.configured


def test_instance_without_serverconfig_waits(tmp_path):
    (tmp_path / "Fresh01").mkdir()
    add, drop = amp_cards.plan({}, {"Fresh01": {}}, tmp_path)
    assert add == [] and drop == []


def test_deleted_instance_and_orphans_are_dropped(tmp_path):
    states = {
        "server-1": state(ServerConfig(id="server-1", name="S1", log_dir=f"{tmp_path}/OGEveron01/x/y/z/logs")),
        "plus01": state(ServerConfig(id="plus01", name="Plus01")),                     # no AMP link, no service
        "svc": state(ServerConfig(id="svc", name="Systemd", service="reforger.service")),   # kept: not AMP's
        "kept": state(ServerConfig(id="kept", name="Kept", amp_instance="Plus02")),
    }
    add, drop = amp_cards.plan(states, {"Plus02": {"FriendlyName": "Plus 2"}}, tmp_path)
    assert sorted(drop) == ["plus01", "server-1"]
    assert add == []


def test_ids_never_clash(tmp_path):
    make_instance(tmp_path, "Plus01")
    states = {"plus01": state(ServerConfig(id="plus01", name="Old", service="x.service"))}
    add, _ = amp_cards.plan(states, {"Plus01": {}}, tmp_path)
    assert add[0].id == "plus01-2"


class FakeAmp:
    def __init__(self, found=None, fail=False):
        self.found, self.fail = found or {}, fail

    async def instances(self):
        if self.fail:
            raise RuntimeError("AMP down")
        return dict(self.found)


def manager(tmp_path, servers):
    m = ServerManager(PanelConfig(servers=servers, database=str(tmp_path / "p.sqlite3")),
                      PanelDB(str(tmp_path / "p.sqlite3")))
    m.instances_root = tmp_path
    return m


def test_manager_follows_amp(tmp_path):
    make_instance(tmp_path, "New01", rcon_port=0, password="")          # no RCON: no network task started
    m = manager(tmp_path, [ServerConfig(id="gone", name="Gone", amp_instance="Deleted01")])

    async def go():
        m.amp = FakeAmp({"New01": {"FriendlyName": "New one"}})
        await m.sync_amp()
        assert list(m.states) == ["new01"]
        assert m.states["new01"].config.name == "New one"
        m.amp = FakeAmp(fail=True)                     # AMP not answering: nothing removed
        await m.sync_amp()
        assert list(m.states) == ["new01"]
        m.amp = FakeAmp({})
        await m.sync_amp()
        assert m.states == {}
        m._stopping = True
        await m.stop()
    asyncio.run(go())
