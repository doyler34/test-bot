import asyncio
import io
import json
import os
import re
import shutil
import tarfile
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestClient, TestServer

from dev.fake_rcon import SAMPLE_PLAYERS, serve
import sqlite3

from aiohttp import web as aioweb

from bot.storage.account_links import AccountLinks
from bot.storage.combat_store import migrate as migrate_combat, record as record_kill
from bot.tracking.combat_parser import KillEvent
from bot.discord import welcome_doc
from panel import auth, ballistics, console, memory
from panel.alerts import Alerts
from panel.connections import LogReader
from panel.oyb_stats import OybStats
from panel.web import memory_chart
from deploy.setup_config import render_unit
from panel.config import PanelConfig, PanelConfigError, ServerConfig, load_config
from panel.db import PanelDB, now
from panel.rcon import RconClient, RconError, packet, parse
from panel.servers import ServerManager, ServerState, parse_players
from panel.suspicion import LIMITS as SUS_LIMITS, Detector
from panel.web import STATS as STATS_KEY, create_app

HAVOC = SAMPLE_PLAYERS[0][2]


class PacketTests(unittest.TestCase):
    def test_round_trip(self):
        self.assertEqual(parse(packet(1, b"\x05#players")), (1, b"\x05#players"))

    def test_rejects_bad_checksum(self):
        data = bytearray(packet(1, b"\x00hello"))
        data[-1] ^= 1
        self.assertIsNone(parse(bytes(data)))

    def test_rejects_other_traffic(self):
        self.assertIsNone(parse(b"GET / HTTP/1.1"))


class ConfigTests(unittest.TestCase):
    def load(self, data):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "panel.json"
            path.write_text(json.dumps(data))
            return load_config(path)

    def test_example_loads(self):
        config = load_config(Path(__file__).parents[1] / "panel.example.json")
        self.assertEqual([s.id for s in config.servers], ["server-1", "server-2", "server-3"])
        self.assertFalse(any(s.configured for s in config.servers))
        self.assertEqual(config.listen, "127.0.0.1")

    def test_command_overrides_keep_the_rest(self):
        config = self.load({"servers": [{"id": "s1", "commands": {"players": "players"}}]})
        self.assertEqual(config.servers[0].commands["players"], "players")
        self.assertEqual(config.servers[0].commands["kick"], "#kick {player}")

    def test_log_dir_falls_back_to_the_bots(self):
        with tempfile.TemporaryDirectory() as tmp:
            bot = Path(tmp, "servers.json")
            bot.write_text(json.dumps([{"id": "s1", "enabled": True, "log_dir": "${TEST_LOGS}/one"}]))
            with unittest.mock.patch.dict(os.environ, {"SERVERS_CONFIG": str(bot), "TEST_LOGS": "/srv/logs"}):
                config = self.load({"servers": [{"id": "s1"}, {"id": "s2", "log_dir": "/own"}]})
        self.assertEqual([s.log_dir for s in config.servers], ["/srv/logs/one", "/own"])

    def test_webhook_must_be_discord(self):
        with self.assertRaises(PanelConfigError):
            self.load({"discord_webhook": "https://example.com/hook"})
        url = "https://discord.com/api/webhooks/1/abc"
        self.assertEqual(self.load({"discord_webhook": url}).discord_webhook, url)

    def test_bad_values_are_refused(self):
        for server in ({"id": "bad id"}, {"id": "s1", "service": "x; rm -rf /"}):
            with self.assertRaises(PanelConfigError):
                self.load({"servers": [server]})
        with self.assertRaises(PanelConfigError):
            self.load({"servers": [{"id": "s1"}, {"id": "s1"}]})
        with self.assertRaises(PanelConfigError):
            load_config("/nonexistent/panel.json")

    def test_service_unit(self):
        unit = render_unit("/home/gaz/Arma-bot", "gaz", "oyb-panel.service.tpl")
        self.assertIn('ExecStart="/home/gaz/Arma-bot/.venv/bin/python" -m panel serve', unit)
        self.assertIn("User=gaz", unit)


class ParsePlayersTests(unittest.TestCase):
    def test_semicolon_list(self):
        players = parse_players("Players on server:\n0 ; Sgt Havoc ; 5F1C2A90-8B1E-4A57-9A3E-2D4B6C8E0F11\n")
        self.assertEqual(players, [{"id": "0", "name": "Sgt Havoc", "identity": HAVOC}])

    def test_real_reforger_reply(self):
        output = ("Players on server: [Player#] ; [Player UID] ; [Player Name]\n"
                  "1 ; d0d8bcaf-e30b-49e2-b32a-9618871f3b89 ; GazLagom")
        self.assertEqual(parse_players(output),
                         [{"id": "1", "name": "GazLagom", "identity": "d0d8bcaf-e30b-49e2-b32a-9618871f3b89"}])

    def test_without_identity(self):
        self.assertEqual(parse_players("3  Rook"), [{"id": "3", "name": "Rook", "identity": ""}])

    def test_headers_and_blank_lines_are_skipped(self):
        self.assertEqual(parse_players("Players:\n\n[#] [Name]\n(2 players in total)"), [])


class AuthTests(unittest.TestCase):
    def test_password_hash(self):
        stored = auth.hash_password("correct horse")
        self.assertTrue(auth.check_password("correct horse", stored))
        self.assertFalse(auth.check_password("wrong horse", stored))
        self.assertFalse(auth.check_password("x", "garbage"))

    def test_roles(self):
        self.assertTrue(auth.can("moderator", "kick"))
        self.assertFalse(auth.can("moderator", "ban"))
        self.assertTrue(auth.can("admin", "ban"))
        self.assertFalse(auth.can("admin", "users"))
        self.assertTrue(auth.can("owner", "users"))
        self.assertFalse(auth.can("nobody", "view"))

    def test_throttle(self):
        throttle = auth.LoginThrottle(limit=3)
        for _ in range(3):
            self.assertFalse(throttle.blocked("Bob"))
            throttle.failed("bob")
        self.assertTrue(throttle.blocked("BOB"))
        throttle.cleared("bob")
        self.assertFalse(throttle.blocked("bob"))


class BanQueueTests(unittest.TestCase):
    def setUp(self):
        self.db = PanelDB(":memory:")
        self.addCleanup(self.db.close)

    def test_pending_until_applied(self):
        ban = self.db.add_ban(HAVOC, "Havoc", "teamkilling", "owner")
        self.assertEqual([b["id"] for b in self.db.pending_bans("server-1")], [ban])
        self.db.mark_synced(ban, "server-1", "ban")
        self.assertEqual(self.db.pending_bans("server-1"), [])
        self.assertEqual(len(self.db.pending_bans("server-2")), 1)

    def test_unban_only_where_it_was_applied(self):
        ban = self.db.add_ban(HAVOC, "Havoc", "teamkilling", "owner")
        self.db.mark_synced(ban, "server-1", "ban")
        self.db.remove_ban(ban, "owner")
        self.assertEqual([b["id"] for b in self.db.pending_unbans("server-1")], [ban])
        self.assertEqual(self.db.pending_unbans("server-2"), [])
        self.assertEqual(self.db.pending_bans("server-2"), [])

    def test_expired_bans_are_not_pushed(self):
        self.db.add_ban(HAVOC, "Havoc", "spam", "owner", expires_at=now() - 5)
        self.assertEqual(self.db.pending_bans("server-1"), [])
        self.assertIsNone(self.db.active_ban(HAVOC))


GB = 1024 ** 3


class MemoryTests(unittest.TestCase):
    def test_reads_proc(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "42").mkdir()
            Path(root, "42", "status").write_text("Name:\tArmaReforgerSer\nVmRSS:\t 2097152 kB\n")
            ticks = os.sysconf("SC_CLK_TCK")
            fields = ["S"] + ["0"] * 18 + [str(100 * ticks)]
            Path(root, "42", "stat").write_text("42 (Arma Reforger) " + " ".join(fields) + " 0 0")
            Path(root, "uptime").write_text("400.5 1000.0\n")
            Path(root, "meminfo").write_text("MemTotal:       8000000 kB\n")
            self.assertEqual(memory.process_memory(42, root), {"pid": 42, "rss": 2 * GB, "age": 300})
            self.assertIsNone(memory.process_memory(43, root))
            self.assertEqual(memory.box_total(root), 8000000 * 1024)


class FakeProcess:
    def __init__(self):
        self.sample = {"pid": 100, "rss": 3 * GB, "age": 200}

    async def __call__(self, unit):
        return dict(self.sample) if self.sample else None


class FreshMemoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = PanelDB(":memory:")
        self.addCleanup(self.db.close)
        config = panel_config(1, service="reforger-test")
        self.proc = FakeProcess()
        self.manager = ServerManager(config, self.db, sampler=self.proc)
        self.manager.settle = 0
        self.state = self.manager.state("server-1")

    async def test_fresh_start_reading(self):
        await self.manager.refresh_memory(self.state)
        self.assertEqual(self.state.fresh, 3 * GB)
        self.proc.sample.update(rss=5 * GB, age=5000)
        await self.manager.refresh_memory(self.state)
        self.assertEqual(self.state.fresh, 3 * GB)
        self.proc.sample.update(pid=101, rss=6 * GB, age=5000)
        await self.manager.refresh_memory(self.state)
        self.assertEqual(self.state.fresh, 0)

    async def test_fresh_reading_survives_a_panel_restart(self):
        await self.manager.refresh_memory(self.state)
        self.proc.sample.update(rss=int(3.5 * GB))
        again = ServerManager(panel_config(1, service="reforger-test"), self.db, sampler=self.proc)
        state = again.state("server-1")
        await again.refresh_memory(state)
        self.assertEqual(state.fresh, 3 * GB)
        self.proc.sample.update(pid=101, age=4000)
        await again.refresh_memory(state)
        self.assertEqual(state.fresh, 0)


ENEMY = "11111111-2222-4333-8444-555555555555"


def bot_data(root):
    """Databases shaped by the bot's own code, holding one linked player with some kills."""
    with sqlite3.connect(Path(root, "playtime.sqlite3")) as db:
        db.execute("CREATE TABLE totals (server TEXT, identity TEXT, name TEXT, seconds REAL NOT NULL, PRIMARY KEY(server, identity))")
        db.execute("CREATE TABLE global_time(identity TEXT PRIMARY KEY, milliseconds INTEGER NOT NULL)")
        db.executemany("INSERT INTO totals VALUES (?, ?, ?, ?)",
                       [("server-1", HAVOC, "Sgt Havoc", 7200), ("server-2", HAVOC, "Sgt Havoc", 3600)])
        db.execute("INSERT INTO global_time VALUES (?, ?)", (HAVOC, 10_000_000))
    links = AccountLinks(str(Path(root, "account_links.sqlite3")))
    migrate_combat(links.db)
    with links.db:
        for n in range(3):
            record_kill(links.db, "server-1", f"2026-09-20T10:00:0{n}+00:00", KillEvent("10:00:00", "ENEMY", ENEMY, HAVOC))
        record_kill(links.db, "server-1", "2026-09-20T11:00:00+00:00", KillEvent("11:00:00", "ENEMY", HAVOC, ENEMY))
        links.db.execute("INSERT INTO account_links VALUES (1, 42, ?, 0, 'test')", (HAVOC,))
    links.db.close()


class OybStatsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        bot_data(self.tmp.name)
        self.stats = OybStats(self.tmp.name)

    def test_matches_the_bot(self):
        stats = self.stats.player(HAVOC)
        self.assertEqual((stats["kills"], stats["deaths"], stats["teamkills"]), (3, 1, 0))
        self.assertEqual(stats["playtime"], 10_000)
        self.assertEqual([r["server"] for r in stats["servers"]], ["server-1", "server-2"])
        self.assertEqual((stats["discord"], stats["name"]), (42, "Sgt Havoc"))
        self.assertNotIn("xp", stats)

    def test_playtimes_for_a_list(self):
        unknown = "00000000-0000-4000-8000-000000000000"
        self.assertEqual(self.stats.playtimes([HAVOC, unknown, HAVOC]), {HAVOC: 10_000})
        self.assertEqual(self.stats.playtimes([HAVOC]), {HAVOC: 10_000})
        self.assertEqual(OybStats("/nonexistent").playtimes([HAVOC]), {})

    def test_unknown_and_missing(self):
        self.assertIsNone(self.stats.player("00000000-0000-4000-8000-000000000000"))
        self.assertIsNone(OybStats("/nonexistent").player(HAVOC))
        self.assertFalse(OybStats("/nonexistent").available)

    def test_read_only(self):
        before = Path(self.tmp.name, "account_links.sqlite3").read_bytes()
        self.stats.player(HAVOC)
        self.assertEqual(Path(self.tmp.name, "account_links.sqlite3").read_bytes(), before)

    def test_search(self):
        self.assertEqual(self.stats.search("havoc"), [{"identity": HAVOC, "name": "Sgt Havoc"}])


class HealthTests(unittest.TestCase):
    def setUp(self):
        self.db = PanelDB(":memory:")
        self.addCleanup(self.db.close)

    def test_uptime(self):
        t = now()
        self.assertIsNone(self.db.uptime("s", t - 100))
        self.db.add_event("s", "online", at=t - 1000)
        self.db.add_event("s", "offline", at=t - 60)
        self.db.add_event("s", "online", at=t - 30)
        self.assertAlmostEqual(self.db.uptime("s", t - 100), 0.7, delta=0.03)

    def test_memory_chart(self):
        rows = [{"at": 0, "rss": 1 * GB}, {"at": 50, "rss": 2 * GB}, {"at": 100, "rss": 1 * GB}]
        chart = memory_chart(rows, 0, 100, fresh=1 * GB)
        self.assertEqual(chart["peak"], 2 * GB)
        self.assertTrue(chart["line"].startswith("0.0,"))
        self.assertIsNone(memory_chart(rows[:1], 0, 100))


class FakeAlerts(Alerts):
    def __init__(self):
        super().__init__("")
        self.sent = []

    def send(self, title, description="", colour=0, fields=()):
        self.sent.append((title, description, dict(fields)))


class AlertTests(unittest.IsolatedAsyncioTestCase):
    async def test_posts_an_embed(self):
        received = []

        async def hook(request):
            received.append(await request.json())
            return aioweb.Response(status=204)

        app = aioweb.Application()
        app.router.add_post("/api/webhooks/1/x", hook)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        alerts = Alerts(str(server.make_url("/api/webhooks/1/x")))
        alerts.send("Banned Havoc", "teamkilling", fields=[("By", "gaz")])
        await alerts.close()
        embed = received[0]["embeds"][0]
        self.assertEqual((embed["title"], embed["fields"][0]["value"]), ("Banned Havoc", "gaz"))
        self.assertEqual(received[0]["allowed_mentions"], {"parse": []})

    async def test_off_without_a_webhook(self):
        alerts = Alerts("")
        alerts.send("nothing")
        self.assertFalse(alerts._tasks)


class CrashTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = PanelDB(":memory:")
        self.addCleanup(self.db.close)
        self.proc = FakeProcess()
        self.alerts = FakeAlerts()
        self.manager = ServerManager(panel_config(1, service="reforger-test"), self.db,
                                     sampler=self.proc, alerts=self.alerts)
        self.state = self.manager.state("server-1")

    async def test_unexpected_restart_is_a_crash(self):
        await self.manager.refresh_memory(self.state)
        self.proc.sample.update(pid=200, age=5)
        await self.manager.refresh_memory(self.state)
        kinds = [e["kind"] for e in self.db.events("server-1")]
        self.assertEqual(kinds[:2], ["started", "crashed"])
        self.assertIn("crashed", self.alerts.sent[0][0])

    async def test_admin_restart_is_not_a_crash(self):
        await self.manager.refresh_memory(self.state)
        self.manager.expect_restart("server-1")
        self.proc.sample.update(pid=200, age=5)
        await self.manager.refresh_memory(self.state)
        self.assertEqual([e["kind"] for e in self.db.events("server-1")][:2], ["started", "stopped"])
        self.assertEqual(self.alerts.sent, [])

    async def test_memory_is_sampled_each_minute(self):
        await self.manager.refresh_memory(self.state)
        await self.manager.refresh_memory(self.state)
        self.assertEqual(len(self.db.memory("server-1", 0)), 1)

    async def test_panel_restart_adds_no_duplicate_online(self):
        self.manager._changed(self.state, True)
        other = ServerManager(panel_config(1, service="reforger-test"), self.db, sampler=self.proc, alerts=self.alerts)
        other._changed(other.state("server-1"), True)
        self.assertEqual([e["kind"] for e in self.db.events("server-1")], ["online"])

    async def test_offline_alert(self):
        self.manager._offline(self.state, RconError("gone"))
        self.assertEqual(self.alerts.sent, [])
        self.manager._changed(self.state, True)
        self.manager._offline(self.state, RconError("gone"))
        self.assertEqual(self.alerts.sent[-1][0], "Server 1 went offline")
        self.assertEqual([e["kind"] for e in self.db.events("server-1")], ["offline", "online", "offline"])


GAZ = "d0d8bcaf-e30b-49e2-b32a-9618871f3b89"
BURD = "d35f38a2-aff1-4155-870c-29407fdf49ea"
REAL_LOG = """10:16:40.000  ENGINE       : Arma Reforger server
10:17:12.153  DEFAULT      : BattlEye Server: Adding player identity=0x00000000, name='GazLagom'
10:17:12.153  DEFAULT      : BattlEye Server: 'Player #0 GazLagom (203.0.113.7:57449) connected'
10:17:12.153  DEFAULT      : BattlEye Server: 'Player #0 GazLagom - BE GUID: 2ec9f958b59989197d397674c956d316'
10:17:20.000   NETWORK      : ### Updating player: PlayerId=1, Name=GazLagom, rplIdentity=0x00000000, IdentityId=D0D8BCAF-E30B-49E2-B32A-9618871F3B89
10:18:29.653  DEFAULT      : BattlEye Server: 'Player #1 Sgt_Burd (198.51.100.4:58289) connected'
10:18:29.653  DEFAULT      : BattlEye Server: 'Player #1 Sgt_Burd - BE GUID: 1cbf92c878ccc9d6441e2b52aa7e9654'
10:18:42.155   NETWORK      : ### Updating player: PlayerId=2, Name=Sgt_Burd, rplIdentity=0x00000001, IdentityId=d35f38a2-aff1-4155-870c-29407fdf49ea
10:46:51.302   NETWORK      : ### Updating player: PlayerId=1, Name=GazLagom, rplIdentity=0x00000000, IdentityId=d0d8bcaf-e30b-49e2-b32a-9618871f3b89
"""


def write_log(root, folder, text):
    path = Path(root, folder)
    path.mkdir(parents=True, exist_ok=True)
    with open(path / "console.log", "a") as fh:
        fh.write(text)


class ConnectionLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.reader = LogReader(self.tmp.name)
        self.db = PanelDB(":memory:")
        self.addCleanup(self.db.close)

    def scan(self):
        events, moved = self.reader.scan(self.db.log_positions("server-1"))
        self.db.add_connections("server-1", events, moved)
        return [e for e in events if e["kind"] == "identity"]

    def test_feed_from_the_log(self):
        kill = ("10:30:00.000   SCRIPT       : INFO: KILL ENEMY: Sgt_Burd (playerID = 2 | UUID = " + BURD + ") "
                "from US faction at <1, 2, 3> was killed by GazLagom (playerID = 1 | UUID = " + GAZ + ") "
                "from USSR faction [120.4m away from the corpse] With last inflicted damage type KINETIC\n")
        side = ("10:20:00.000   SCRIPT       : INFO: Faction: player GazLagom (playerID = 1 | UUID = " + GAZ + ") "
                "has joined faction #AR-Faction_USSR (USSR)\n")
        leave = "10:49:23.433  DEFAULT      : BattlEye Server: 'Player #1 Sgt_Burd disconnected'\n"
        write_log(self.tmp.name, "logs_2026-09-25_10-16-32", REAL_LOG + side + kill + leave)
        self.scan()
        feed = [(r["kind"], r["text"]) for r in self.db.feed("server-1")]
        self.assertEqual(feed[:3], [("leave", "Sgt_Burd disconnected"), ("kill", "GazLagom killed Sgt_Burd (120 m)"),
                                    ("side", "GazLagom joined USSR")])
        self.assertIn(("join", "GazLagom connected"), feed)
        self.db.log("boss", "kick", "server-1", "Sgt_Burd")
        self.assertEqual(self.db.feed("server-1")[0]["text"], "boss: kick Sgt_Burd")

    def test_real_reforger_lines(self):
        write_log(self.tmp.name, "logs_2026-09-25_10-16-32", REAL_LOG)
        events = self.scan()
        self.assertEqual([(e["name"], e["ip"], e["guid"][:6]) for e in events],
                         [("GazLagom", "203.0.113.7", "2ec9f9"), ("Sgt_Burd", "198.51.100.4", "1cbf92"), ("GazLagom", "", "")])
        self.assertEqual(events[0]["identity"], GAZ)
        start = time.mktime((2026, 9, 25, 10, 17, 20, 0, 0, -1))
        self.assertEqual(events[0]["at"], int(start))
        self.assertEqual(self.db.ips(GAZ)[0]["ip"], "203.0.113.7")
        self.assertEqual(self.db.player(BURD)["name"], "Sgt_Burd")

    def test_reads_only_new_lines_and_whole_lines(self):
        write_log(self.tmp.name, "logs_2026-09-25_10-16-32", REAL_LOG[:REAL_LOG.index("10:18:29")])
        self.assertEqual(len(self.scan()), 1)
        self.assertEqual(self.scan(), [])
        write_log(self.tmp.name, "logs_2026-09-25_10-16-32", REAL_LOG[REAL_LOG.index("10:18:29"):] + "10:50:00.000  half a li")
        self.assertEqual([e["name"] for e in self.scan()], ["Sgt_Burd", "GazLagom"])

    def test_same_ip_finds_alts_and_banned_ones(self):
        log = REAL_LOG.replace("198.51.100.4", "203.0.113.7")
        write_log(self.tmp.name, "logs_2026-09-25_10-16-32", log)
        self.scan()
        self.assertEqual([a["name"] for a in self.db.alts(GAZ)], ["Sgt_Burd"])
        self.assertEqual(self.db.alt_summary([GAZ]), {GAZ: {"count": 1, "banned": []}})
        self.db.add_ban(BURD, "Sgt_Burd", "cheating", "boss")
        self.assertEqual(self.db.alt_summary([GAZ])[GAZ]["banned"], ["Sgt_Burd"])
        self.assertEqual([r["identity"] for r in self.db.search_ip("203.0.113")], [GAZ, BURD])

    def test_after_midnight(self):
        write_log(self.tmp.name, "logs_2026-09-25_23-59-00", "23:59:30.000 x\n" + REAL_LOG.replace("10:1", "00:1"))
        events = self.scan()
        self.assertEqual(events[0]["at"], int(time.mktime((2026, 9, 26, 0, 17, 20, 0, 0, -1))))

    def test_server_fps(self):
        write_log(self.tmp.name, "logs_2026-09-25_10-16-32",
                  "10:17:00.000  DEFAULT      : FPS: 58.3, frame time (avg: 17.2 ms), Mem: 1234 kB, Player: 1, AI: 20\n")
        events, _ = self.reader.scan({})
        self.assertEqual([e["fps"] for e in events if e["kind"] == "fps"], [58.3])
        self.db.add_connections("server-1", events, {})
        self.assertEqual(self.db.feed("server-1"), [])

    def test_missing_folder(self):
        self.assertEqual(LogReader("/nonexistent").scan({}), ([], {}))


BUFORD = "4bd39e3d-a6e3-4090-a338-00e1dc08ca69"


def person(n):
    return f"00000000-0000-4000-8000-{n:012d}"


def blast(clock, victim, x, y, zone="Head", damage="FRAGMENTATION"):
    return (f"{clock}   SCRIPT       : INFO: KILL KILLED_BY_NEUTRAL_OR_FACTIONLESS: Victim{victim} "
            f"(playerID = {victim + 10} | UUID = {person(victim)}) from US faction at <{x}, 30, {y}> "
            f"was killed by AI [0m away from the corpse]. With last inflicted damage type {damage} "
            f"to the '{zone}' hit zone\n")


def shot(clock, killer, killer_id, victim, x, y, zone="Head", metres=40):
    return (f"{clock}   SCRIPT       : INFO: KILL ENEMY: Victim{victim} (playerID = {victim + 10} | UUID = {person(victim)}) "
            f"from US faction at <{x}, 30, {y}> was killed by {killer} (playerID = 3 | UUID = {killer_id}) "
            f"from FIA faction who was at that time at <{x + 60}, 30, {y + 20}> [{metres}m away from the corpse]. "
            f"With last inflicted damage type KINETIC to the '{zone}' hit zone\n")


def arrive(clock, name, identity, ip):
    return (f"{clock}  DEFAULT      : BattlEye Server: 'Player #3 {name} ({ip}:2304) connected'\n"
            f"{clock}   NETWORK      : ### Updating player: PlayerId=3, Name={name}, rplIdentity=0x3, IdentityId={identity}\n")


class SuspicionTests(unittest.TestCase):
    """Replays the pattern from the Buford investigation."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def flags(self, text, **settings):
        root = tempfile.mkdtemp(dir=self.tmp.name)
        write_log(root, "logs_2026-09-26_04-14-00", text)
        events, _ = LogReader(root).scan({})
        detector = Detector(settings)
        return [f for e in events for f in detector.feed(e)] + detector.flush(10 ** 10)

    def test_explosions_credited_to_ai_name_the_new_arrival(self):
        log = (arrive("06:10:00.000", "Regular", person(90), "10.0.0.9")
               + "06:16:09.000  DEFAULT      : BattlEye Server: 'Player #3 Regular disconnected'\n"
               + arrive("06:16:46.000", "Regular", person(90), "10.0.0.9")
               + arrive("06:16:52.000", "Buford", BUFORD, "146.70.168.126")
               + arrive("06:17:02.000", "pook4lyfe", person(1), "10.0.0.1")
               + arrive("06:17:30.000", "Gone", person(91), "10.0.0.2")
               + "06:19:00.000  DEFAULT      : BattlEye Server: 'Player #4 Gone disconnected'\n"
               + blast("06:19:09.000", 1, 3810, 5448) + blast("06:19:09.000", 2, 3812, 5450, zone="Chest")
               + blast("06:19:09.000", 3, 3815, 5446)
               + shot("06:19:40.000", "Buford", BUFORD, 4, 3700, 5400))
        flags = self.flags(log)
        self.assertEqual(len(flags), 1)
        text = flags[0]["text"]
        self.assertTrue(flags[0]["incident"])
        self.assertIn("3 players were blown up in the same second by explosions the game credits to AI", text)
        self.assertIn("2 of the 3 were hit in the head.", text)
        self.assertIn("Joined shortly before: Buford.", text)
        self.assertNotIn("146.70.168.126", text)
        self.assertIn("Getting kills close by at the time: Buford.", text)
        for innocent in ("pook4lyfe", "Gone", "Regular"):
            self.assertNotIn(innocent, text)

    def test_a_steady_trickle_of_ai_explosions_adds_up(self):
        log = "".join(blast(f"06:2{i}:00.000", i, 1000 * i, 500, zone="Chest") for i in range(1, 6))
        flags = self.flags(log)
        self.assertEqual(len(flags), 1)
        self.assertIn("5 players were killed by explosions in the last 5 minutes that the game credits to AI", flags[0]["text"])

    def test_gunships_and_attribution_quirks_are_left_alone(self):
        log = "".join(shot(f"06:0{i}:00.000", "SEPHRAP", person(80), i, 100 * i, 100, zone="Chest", metres=700)
                      .replace("KINETIC", "EXPLOSIVE") for i in range(1, 9))
        log += blast("06:30:00.000", 1, 0, 0, damage="COLLISION") * 3
        log += shot("06:31:00.000", "DauntlessNZr", person(81), 5, 0, 0, metres=2700) * 6
        log += (shot("06:40:00.000", "SOF Reaper1254", person(82), 6, 0, 0).replace(person(82), "")
                .replace("KINETIC", "EXPLOSIVE") * 5)
        self.assertEqual(self.flags(log), [])

    def test_player_patterns(self):
        rapid = "".join(shot(f"07:00:{i * 4:02d}.000", "Spray", person(70), i, 0, 0, zone="Chest") for i in range(6))
        heads = "".join(shot(f"08:{i:02d}:00.000", "Aimer", person(71), i, 0, 0) for i in range(10))
        tks = "".join(shot(f"09:0{i}:00.000", "Rogue", person(72), i, 0, 0).replace("KILL ENEMY", "KILL TK")
                      for i in range(5))
        texts = [f["text"] for f in self.flags(rapid + heads + tks)]
        self.assertEqual(texts, ["Spray got 6 bullet kills in 30 seconds", "Aimer got 10 kills in 15 minutes and 10 of them were headshots",
                                 "Rogue has teamkilled 5 times this game. Killed: Victim0, Victim1, Victim2, Victim3, Victim4"])
        # Four isn't enough any more: grenades and mortars make that much by accident.
        self.assertEqual(self.flags(tks.replace("09:04:00", "09:24:00")), [])

    def test_a_teamkiller_gets_one_running_line(self):
        tks = "".join(shot(f"09:{i:02d}:00.000", "Rogue", person(72), i % 4, 0, 0).replace("KILL ENEMY", "KILL TK")
                      for i in range(12))
        flags = self.flags(tks)
        self.assertEqual({f["key"] for f in flags}, {("teamkills", person(72))})
        self.assertEqual(flags[-1]["text"], "Rogue has teamkilled 12 times this game. "
                                            "Killed: Victim0 (3x), Victim1 (3x), Victim2 (3x), Victim3 (3x)")
        # Spread out, they never add up to a flag.
        slow = "".join(shot(f"0{i}:00:00.000", "Clumsy", person(78), i, 0, 0).replace("KILL ENEMY", "KILL TK")
                       for i in range(5))
        self.assertEqual(self.flags(slow), [])

    def test_teleporting_between_kills(self):
        jump = shot("07:00:00.000", "Blink", person(73), 1, 1000, 1000) + shot("07:00:05.000", "Blink", person(73), 2, 4000, 1000)
        flags = self.flags(jump)
        self.assertEqual([f["text"] for f in flags], ["Blink got a kill 3,000 m away from their last one only 5 seconds later, without dying in between. Nothing in the game moves that fast. That kill: bullet to the head from 40 m"])
        self.assertEqual(flags[0]["identity"], person(73))
        died = (shot("07:00:00.000", "Blink", person(73), 1, 1000, 1000)
                + shot("07:00:02.000", "Someone", person(74), 73, 1000, 1000).replace("Victim73", "Blink")
                + shot("07:00:30.000", "Blink", person(73), 2, 4000, 1000))
        self.assertEqual(self.flags(died), [])
        heli = shot("07:00:00.000", "Pilot", person(75), 1, 1000, 1000) + shot("07:00:40.000", "Pilot", person(75), 2, 4000, 1000)
        self.assertEqual(self.flags(heli), [])

    def test_long_shots_and_kills_far_apart(self):
        far = "".join(shot(f"07:0{i}:00.000", "Eagle", person(76), i, 0, 0, zone="Chest" if i else "Head", metres=900 + i * 100)
                      for i in range(3))
        self.assertEqual([f["text"] for f in self.flags(far)],
                         ["Eagle shot and killed 3 players from over 800 m away in 15 minutes. The longest was 1,100 m and 1 was a headshot."])
        apart = (shot("07:00:00.000", "Split", person(77), 1, 0, 0, metres=100)
                 + shot("07:00:01.000", "Split", person(77), 2, 0, 900, metres=100).replace("<60, 30, 920>", "<0, 30, 0>"))
        self.assertEqual([f["text"] for f in self.flags(apart)], [
            "Split killed two players who were 900 m apart from each other within 1 second. "
            "Victim1: bullet to the head from 100 m. Victim2: bullet to the head from 100 m."])
        mines = "".join(shot(f"07:10:0{i}.000", "Sapper", person(78), 3 + i, 0, i * 1000, zone="RFoot", metres=0)
                        .replace("KINETIC", "EXPLOSIVE").replace(f"<60, 30, {i * 1000 + 20}>", "<0, 30, 0>") for i in range(2))
        self.assertIn("Victim3: explosion to the right foot. Victim4: explosion to the right foot. "
                      "Both explosions to the feet, most likely AP mines left earlier.",
                      " ".join(f["text"] for f in self.flags(mines)))

    def test_script_error_spike(self):
        def error(clock, where):
            return (f"{clock} SCRIPT    (E): Virtual Machine Exception\n\nReason: NULL pointer to instance\n\n"
                    f"Class:      '{where}'\nFunction: 'Something'\n")
        ai_loop = error("06:10:00.100", "SCR_AIChangeCompartment") * 70
        one_frame = error("06:12:00.100", "SCR_MapMarkerSquadLeader") * 40
        spawns = "".join(error(f"06:18:{i:02d}.000", "SCR_PlayerControllerGroupComponent") for i in range(15, 40))
        flags = self.flags(ai_loop + one_frame + arrive("06:16:52.000", "Buford", BUFORD, "146.70.168.126") + spawns)
        self.assertEqual(len(flags), 1)
        self.assertIn("The server hit script errors in 20 separate seconds over the last 5 minutes, mostly in SCR_PlayerControllerGroupComponent",
                      flags[0]["text"])
        self.assertIn("Joined shortly before: Buford", flags[0]["text"])

    def test_a_burst_waits_for_the_killers_around_it(self):
        write_log(self.tmp.name, "logs_2026-09-26_04-14-00", blast("06:19:09.000", 1, 0, 0) * 3)
        events, _ = LogReader(self.tmp.name).scan({})
        detector = Detector()
        self.assertEqual([f for e in events for f in detector.feed(e)], [])
        at = events[-1]["at"]
        self.assertEqual(detector.flush(at + 60), [])
        self.assertEqual(len(detector.flush(at + 120)), 1)

    def test_thresholds_come_from_the_config(self):
        log = blast("06:19:09.000", 1, 0, 0) + blast("06:19:09.000", 2, 0, 0)
        self.assertEqual(self.flags(log), [])
        self.assertEqual(len(self.flags(log, same_second=2)), 1)


def mine(clock, relation, victim, owner, owner_id="", foot="RFoot", away=2408.2):
    """A kill line as the game writes it for an AP mine: explosion to the foot, credited to whoever placed it."""
    by = (f"{owner} (playerID = 76 | UUID = {owner_id}) from FIA faction who was at that time at <10, 5, 10> "
          f"[{away}m away from the corpse]." if owner_id else f"{owner} (playerID = 76 | UUID = )")
    return (f"{clock}   SCRIPT       : INFO: KILL {relation}: {victim} (playerID = 9 | UUID = {person(abs(hash(victim)) % 80)})"
            f" from US faction at <7411.86, 9.74, 6795.28> was killed by {by} With last inflicted damage type "
            f"EXPLOSIVE to the '{foot}' hit zone\n")


class MineTests(unittest.TestCase):
    def flags(self, text, **settings):
        root = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(root, ignore_errors=True))
        write_log(root, "logs_2026-10-10_12-38-31", text)
        events, _ = LogReader(root).scan({})
        detector = Detector(settings)
        return [f for e in events for f in detector.feed(e)]

    def test_mines_counted_all_game_including_after_they_leave(self):
        owner = person(70)
        log = (arrive("13:00:00.000", "Zeedog", owner, "10.0.0.7")
               + mine("13:32:16.206", "ENEMY", "DrinkableLeaf15", "Zeedog", owner, away=54.8)
               + mine("14:20:45.000", "TK", "Teammate1", "Zeedog", owner, foot="LFoot", away=174.5)
               + mine("15:26:12.000", "ENEMY", "Far1", "Zeedog", owner, away=5878.1)
               + mine("16:53:10.000", "TK", "Teammate2", "Zeedog", owner)
               + mine("18:21:11.432", "KILLED_BY_NEUTRAL_OR_FACTIONLESS", "sheaffer_1", "Zeedog")
               + mine("18:34:07.562", "KILLED_BY_NEUTRAL_OR_FACTIONLESS", "cjhendrxx", "Zeedog"))
        flags = self.flags(log)
        self.assertEqual([f["count"] for f in flags], [5, 6])
        self.assertTrue(flags[0]["first"] and not flags[1]["first"])
        self.assertEqual(flags[0]["identity"], owner)
        self.assertEqual(flags[1]["key"], ("mines", owner))
        self.assertIn("Zeedog has killed 6 players this game with explosions to the feet, most likely AP mines "
                      "(2 teammates, 2 enemies, 2 after they'd left or switched side)", flags[1]["text"])

    def test_other_explosions_and_their_own_mine_do_not_count(self):
        owner = person(70)
        log = "".join(mine(f"13:0{n}:00.000", "ENEMY", f"V{n}", "Zeedog", owner, foot="Chest") for n in range(6))
        log += mine("13:09:00.000", "ENEMY", "Zeedog", "Zeedog", owner)
        self.assertEqual(self.flags(log), [])
        self.assertEqual(self.flags("".join(mine(f"13:0{n}:00.000", "ENEMY", f"V{n}", "Zeedog", owner)
                                            for n in range(6)), mine_kills=0), [])


class MassTeamkillTests(unittest.TestCase):
    def setUp(self):
        self.db = PanelDB(":memory:")
        self.addCleanup(self.db.close)
        self.manager = ServerManager(PanelConfig(servers=[ServerConfig("one", "Server 1")]), self.db, alerts=FakeAlerts())

    def teamkills(self, *victims):
        at = now()
        return [{"kind": "teamkill", "at": at + n, "killer": BUFORD, "killer_name": "Buford", "victim_name": v}
                for n, v in enumerate(victims)]

    def test_queued_for_the_staff_channel(self):
        self.manager.mass_teamkills(self.manager.states["one"], self.teamkills("A", "B", "C"))
        alert = self.db.staff_alerts()[0]
        self.assertEqual(alert["title"], "Mass teamkill on Server 1")
        self.assertIn("**Buford** teamkilled 3 players in 2 seconds: A, B, C.", alert["text"])
        self.assertEqual([r for r in self.db.feed("one") if r["kind"] == "sus"], [])

    def test_crashes_do_not_make_a_staff_alert(self):
        crashes = [dict(e, damage="COLLISION") for e in self.teamkills("A", "B", "C", "D")]
        self.assertEqual(self.manager.mass_teamkills(self.manager.states["one"], crashes), [])
        self.assertEqual(self.db.staff_alerts(), [])

    def test_mine_spam_goes_to_the_staff_channel_once(self):
        at = now()
        events = [{"kind": "kill", "at": at + n, "relation": "TK" if n == 4 else "ENEMY", "killer": BUFORD,
                   "killer_name": "Buford", "killer_label": "Buford", "victim": person(n), "victim_name": f"V{n}",
                   "damage": "EXPLOSIVE", "zone": "LFoot", "distance": 2400.0} for n in range(7)]
        self.manager.check(self.manager.states["one"], events)
        alerts = self.db.staff_alerts()
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["title"], "AP mine spam on Server 1")
        self.assertTrue(alerts[0]["text"].startswith("**Buford** has killed 5 players"))
        sus = [r for r in self.db.feed("one") if r["kind"] == "sus"]
        self.assertEqual(len(sus), 1)
        self.assertIn("7 players", sus[0]["text"])
        self.assertEqual(alerts[0]["quiet"], 1)

    def test_mines_reach_discord_once_teammates_die(self):
        at = now()
        mine = lambda n, relation: {"kind": "kill", "at": at + n, "relation": relation, "killer": BUFORD,
                                    "killer_name": "Buford", "killer_label": "Buford", "victim": person(n),
                                    "victim_name": f"V{n}", "damage": "EXPLOSIVE", "zone": "LFoot", "distance": 300.0}
        state = self.manager.states["one"]
        self.manager.check(state, [mine(n, "ENEMY") for n in range(5)])
        self.manager.check(state, [mine(5, "TK")])
        self.manager.check(state, [mine(6, "TK"), mine(7, "TK")])
        self.assertEqual([a["quiet"] for a in self.db.staff_alerts()[::-1]], [1, 0])

    def test_mine_alerts_have_their_own_switch(self):
        self.db.publish_discord_doc("staffalerts", json.dumps({"on": True, "mines_on": False, "mines": 3}), "gaz")
        events = [{"kind": "kill", "at": now() + n, "relation": "TK", "killer": BUFORD, "killer_name": "Buford",
                   "killer_label": "Buford", "victim": person(n), "victim_name": f"V{n}", "damage": "EXPLOSIVE",
                   "zone": "RFoot", "distance": 50.0} for n in range(3)]
        self.manager.check(self.manager.states["one"], events)
        self.assertEqual(self.db.staff_alerts(), [])
        self.assertIn("3 players", self.db.feed("one")[0]["text"])

    def test_owners_settings_apply(self):
        self.db.publish_discord_doc("staffalerts", json.dumps({"on": True, "count": 4, "seconds": 60}), "gaz")
        self.manager.mass_teamkills(self.manager.states["one"], self.teamkills("A", "B", "C"))
        self.assertEqual(self.db.staff_alerts(), [])
        self.db.publish_discord_doc("staffalerts", json.dumps({"on": False, "count": 2, "seconds": 60}), "gaz")
        self.manager.mass_teamkills(self.manager.states["one"], self.teamkills("A", "B", "C", "D"))
        self.assertEqual(self.db.staff_alerts(), [])


class AutoPunishTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = PanelDB(":memory:")
        self.addCleanup(self.db.close)
        self.alerts = FakeAlerts()
        self.manager = ServerManager(PanelConfig(servers=[ServerConfig("one", "Server 1")]), self.db, alerts=self.alerts)
        self.state = self.manager.states["one"]
        self.state.players = [{"id": "7", "identity": BUFORD, "name": "Buford"}]
        self.kicked = []

        async def kick(server_id, player_id):
            self.kicked.append(player_id)
            return "ok"
        self.manager.kick = kick
        self.manager.push_ban = unittest.mock.AsyncMock(return_value={})

    def settings(self, **extra):
        self.db.publish_discord_doc("staffalerts", json.dumps({"on": True, "count": 3, "seconds": 60, **extra}), "gaz")

    async def teamkill(self, n, damage="KINETIC"):
        event = {"kind": "teamkill", "at": now(), "killer": BUFORD, "killer_name": "Buford", "victim_name": f"V{n}",
                 "damage": damage}
        for action in self.manager.mass_teamkills(self.state, [event]):
            await self.manager.auto_punish(self.state, *action)

    def close_tk(self, **extra):
        return {"kind": "teamkill", "at": now(), "killer": BUFORD, "killer_name": "Buford", "victim_name": "V",
                "distance": 40, "damage": "KINETIC", "by_ai": False, **extra}

    async def test_a_warning_turns_the_next_close_teamkill_into_a_ten_hour_ban(self):
        from panel.servers import warned_teamkill
        await self.manager.ban_warned(self.state, self.close_tk())
        self.assertIsNone(self.db.active_ban(BUFORD))          # no warning, no ban
        self.db.add_warning(BUFORD, "Buford", "gaz", "friendly fire")
        for far in (self.close_tk(distance=101), self.close_tk(distance=None, killer_at=(0, 0), victim_at=(300, 0)),
                    self.close_tk(distance=None), self.close_tk(damage="EXPLOSIVE"), self.close_tk(damage="COLLISION"),
                    self.close_tk(by_ai=True)):
            self.assertFalse(warned_teamkill(far), far)
        self.assertTrue(warned_teamkill(self.close_tk(distance=None, killer_at=(0, 0), victim_at=(60, 80))))
        self.assertTrue(warned_teamkill(self.close_tk(distance=100)))
        await self.manager.ban_warned(self.state, self.close_tk())
        ban = self.db.active_ban(BUFORD)
        self.assertEqual(ban["created_by"], "Automatic")
        self.assertAlmostEqual(ban["expires_at"], now() + 36000, delta=5)
        self.manager.push_ban.assert_awaited_once()
        self.assertEqual(self.kicked, ["7"])
        self.assertEqual(self.db.staff_alerts()[0]["title"], "Warned player banned on Server 1")
        self.assertIsNone(self.db.open_warning(BUFORD))
        self.assertEqual(self.db.audit()[0]["username"], "Automatic")

    async def test_a_used_warning_goes_once_they_are_unbanned(self):
        self.db.add_warning(BUFORD, "Buford", "gaz", "slurs")
        await self.manager.ban_warned(self.state, self.close_tk())
        shown = self.db.visible_warnings(BUFORD)
        self.assertEqual(len(shown), 1)
        self.assertIsNotNone(shown[0]["used_at"])
        self.db.remove_ban(self.db.active_ban(BUFORD)["id"], "gaz")
        self.assertEqual(self.db.visible_warnings(BUFORD), [])
        self.assertEqual(len(self.db.warnings(BUFORD)), 1)            # kept in the record
        self.assertIsNone(self.db.open_warning(BUFORD))              # and no longer in effect

    async def test_an_older_used_warning_is_matched_to_its_ban_by_time(self):
        warning = self.db.add_warning(BUFORD, "Buford", "gaz", "")
        self.db.use_warning(warning, "teamkilled someone")
        ban = self.db.add_ban(BUFORD, "Buford", "Teamkill after a warning (automatic, 10 hours until an admin reviews it)",
                              "Automatic", now() + 3600)
        self.assertEqual(len(self.db.visible_warnings(BUFORD)), 1)
        self.db.remove_ban(ban, "gaz")
        self.assertEqual(self.db.visible_warnings(BUFORD), [])

    async def test_a_withdrawn_or_staff_warning_does_nothing(self):
        warning = self.db.add_warning(BUFORD, "Buford", "gaz", "")
        self.assertTrue(self.db.withdraw_warning(warning, "gaz"))
        await self.manager.ban_warned(self.state, self.close_tk())
        self.assertIsNone(self.db.active_ban(BUFORD))
        self.assertFalse(self.db.use_warning(warning, "x"))

    async def test_kick_then_ban_for_teamkills(self):
        self.settings(tk_kick=3, tk_ban=5, tk_ban_length=3600)
        for n in range(4):
            await self.teamkill(n)
        self.assertEqual(self.kicked, ["7"])
        self.assertIsNone(self.db.active_ban(BUFORD))
        await self.teamkill(5)
        ban = self.db.active_ban(BUFORD)
        self.assertEqual((ban["created_by"], ban["reason"]), ("Automatic", "Mass teamkilling (automatic ban)"))
        self.assertAlmostEqual(ban["expires_at"], now() + 3600, delta=5)
        self.manager.push_ban.assert_awaited_once()
        titles = [a["title"] for a in self.db.staff_alerts()]
        self.assertEqual(titles[:2], ["Auto-banned on Server 1", "Auto-kicked on Server 1"])
        self.assertIn("**Buford** was banned for 1 hour for teamkilling 5 players in 60 seconds.",
                      self.db.staff_alerts()[0]["text"])
        self.assertEqual(self.db.audit()[0]["username"], "Automatic")
        await self.teamkill(6)
        self.manager.push_ban.assert_awaited_once()

    async def test_works_with_the_alert_off_and_never_touches_admins(self):
        self.settings(on=False, tk_kick=2)
        self.db.set_staff(BUFORD, "gaz", True)
        for n in range(3):
            await self.teamkill(n)
        self.assertEqual(self.kicked, [])
        self.db.set_staff(BUFORD, "gaz", False)
        await self.teamkill(4)
        self.assertEqual(self.kicked, ["7"])
        self.assertEqual([a["title"] for a in self.db.staff_alerts()], ["Auto-kicked on Server 1"])

    async def test_crashes_never_punish(self):
        self.settings(tk_kick=2)
        for n in range(5):
            event = {"kind": "teamkill", "at": now(), "killer": BUFORD, "killer_name": "Buford",
                     "victim_name": f"V{n}", "damage": "COLLISION"}
            self.assertEqual(self.manager.mass_teamkills(self.state, [event]), [])
        self.assertEqual(self.kicked, [])
        self.assertEqual(self.db.staff_alerts(), [])

    async def test_old_log_lines_never_punish(self):
        self.settings(tk_kick=2)
        events = [{"kind": "teamkill", "at": now() - 3600 + n, "killer": BUFORD, "killer_name": "Buford",
                   "victim_name": f"V{n}"} for n in range(5)]
        self.assertEqual(self.manager.mass_teamkills(self.state, events), [])

    async def test_mines_ban_even_after_they_left(self):
        self.settings(mines=3, mines_ban=4, mines_ban_length=0)
        self.state.players = []
        events = [{"kind": "kill", "at": now() + n, "relation": "TK", "killer": BUFORD, "killer_name": "Buford",
                   "killer_label": "Buford", "victim": person(n), "victim_name": f"V{n}", "damage": "EXPLOSIVE",
                   "zone": "LFoot", "distance": 900.0} for n in range(4)]
        for action in self.manager.check(self.state, events):
            await self.manager.auto_punish(self.state, *action)
        ban = self.db.active_ban(BUFORD)
        self.assertEqual((ban["reason"], ban["expires_at"]), ("AP mine spam (automatic ban)", None))
        self.assertIn("banned permanently for killing 4 teammates with AP mines", self.db.staff_alerts()[0]["text"])

    def mine_kill(self, n, relation):
        return {"kind": "kill", "at": now() + n, "relation": relation, "killer": BUFORD, "killer_name": "Buford",
                "killer_label": "Buford", "victim": person(n), "victim_name": f"V{n}", "damage": "EXPLOSIVE",
                "zone": "LFoot", "distance": 300.0}

    async def test_mines_on_enemies_are_alerted_but_never_punished(self):
        self.settings(mines=3, mines_kick=2, mines_ban=4)
        events = [self.mine_kill(n, "ENEMY") for n in range(5)] + [self.mine_kill(5, "TK")]
        for action in self.manager.check(self.state, events):
            await self.manager.auto_punish(self.state, *action)
        self.assertEqual((self.kicked, self.db.active_ban(BUFORD)), ([], None))
        self.assertEqual([a["title"] for a in self.db.staff_alerts()], ["AP mine spam on Server 1"])

    async def test_mine_kick_counts_teammates_even_below_the_alert(self):
        self.settings(mines=10, mines_kick=2)
        events = [self.mine_kill(0, "ENEMY"), self.mine_kill(1, "TK"), self.mine_kill(2, "TK")]
        for action in self.manager.check(self.state, events):
            await self.manager.auto_punish(self.state, *action)
        self.assertEqual(self.kicked, ["7"])
        self.assertIn("was kicked for killing 2 teammates with AP mines", self.db.staff_alerts()[0]["text"])

    async def test_explosive_teamkills_are_alerted_but_never_punished(self):
        self.settings(tk_kick=2, tk_ban=3)
        for n in range(4):
            await self.teamkill(n, damage="EXPLOSIVE")
        self.assertEqual((self.kicked, self.db.active_ban(BUFORD)), ([], None))
        self.assertEqual([a["title"] for a in self.db.staff_alerts()], ["Mass teamkill on Server 1"])


class IncidentTests(unittest.TestCase):
    def setUp(self):
        self.db = PanelDB(":memory:")
        self.addCleanup(self.db.close)
        self.manager = ServerManager(PanelConfig(servers=[ServerConfig("one", "One"), ServerConfig("two", "Two")]),
                                     self.db, alerts=FakeAlerts())

    def incident(self, server, *players):
        state = self.manager.states[server]
        state.recent = {i: (n, now()) for n, i in players}
        self.manager.suspicious(state, {"at": now(), "text": "3 players killed", "identity": "", "incident": True})

    def test_the_same_face_at_incidents_on_both_servers(self):
        self.incident("one", ("Buford", BUFORD), ("M1SF1T", person(5)))
        self.assertNotIn("playtime explains", self.db.feed("one")[0]["text"])
        self.incident("two", ("Buford", BUFORD), ("Someone", person(6)))
        self.assertNotIn("playtime explains", self.db.feed("two")[0]["text"])   # twice could be chance
        self.incident("two", ("Buford", BUFORD), ("Someone", person(6)))
        self.assertEqual(self.db.feed("two")[0]["kind"], "sus")
        self.assertIn("At more incidents than their playtime explains: Buford (3 times)", self.db.feed("two")[0]["text"])
        title, _, fields = self.manager.alerts.sent[-1]
        self.assertEqual(title, "Suspicious on Two")
        self.assertIn(BUFORD, fields["Buford"])
        self.assertEqual(len(self.db.incidents_for(BUFORD)), 3)
        self.assertEqual(len(self.db.incidents_for(person(5))), 1)

    def test_regulars_at_incidents_are_left_out_unless_its_more_than_their_hours(self):
        regular, sneaky, admin = person(7), person(8), person(9)
        self.db.add_game_players("one", "logs_2026-10-01_10-00-00", now() - 3600, [
            {"identity": regular, "name": "Regular", "first": 0, "last": 200 * 3600, "kills": 0, "deaths": 0, "rifle": 0, "heads": 0, "long": 0, "metres": 0.0, "measured": 0},
            {"identity": sneaky, "name": "Sneaky", "first": 0, "last": 5 * 3600, "kills": 0, "deaths": 0, "rifle": 0, "heads": 0, "long": 0, "metres": 0.0, "measured": 0},
            {"identity": admin, "name": "Admin", "first": 0, "last": 5 * 3600, "kills": 0, "deaths": 0, "rifle": 0, "heads": 0, "long": 0, "metres": 0.0, "measured": 0},
            *[{"identity": person(20 + n), "name": f"Filler{n}", "first": 0, "last": 100 * 3600, "kills": 0, "deaths": 0, "rifle": 0, "heads": 0, "long": 0, "metres": 0.0, "measured": 0}
              for n in range(5)]])
        self.db.set_staff(admin, "boss")
        for _ in range(4):
            self.incident("one", ("Regular", regular), ("Sneaky", sneaky), ("Admin", admin))
        text = self.db.feed("one")[0]["text"]
        self.assertIn("At more incidents than their playtime explains: Sneaky (4 times, ", text)
        self.assertNotIn("Regular (", text)
        self.assertNotIn("Admin (", text)

    def test_a_running_tally_updates_its_line(self):
        state = self.manager.states["one"]
        for count in (3, 4, 10, 11):
            self.manager.suspicious(state, {"at": now(), "text": f"Rogue has teamkilled {count} times this game.",
                                            "identity": person(7), "incident": False,
                                            "key": ("teamkills", person(7)), "count": count})
        rows = [r for r in self.db.feed("one") if r["kind"] == "sus"]
        self.assertEqual([r["text"] for r in rows], ["Rogue has teamkilled 11 times this game."])
        self.assertEqual([a[1] for a in self.manager.alerts.sent],
                         ["Rogue has teamkilled 3 times this game.", "Rogue has teamkilled 10 times this game."])

    def test_old_flags_from_a_backlog_only_go_in_the_feed(self):
        state = self.manager.states["one"]
        state.recent = {BUFORD: ("Buford", now())}
        self.manager.suspicious(state, {"at": now() - 86400, "text": "old", "identity": "", "incident": True})
        self.assertEqual(self.manager.alerts.sent, [])
        self.assertEqual(self.db.incidents_for(BUFORD), [])
        self.assertEqual(self.db.feed("one")[0]["text"], "old")


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.logs = Path(self.tmp.name, "logs")
        server = ServerConfig(id="server-1", name="Server 1", log_dir=str(self.logs))
        self.config = PanelConfig(database=str(Path(self.tmp.name, "data", "panel.sqlite3")), cookie_secure=False,
                                  servers=[server])
        self.db = PanelDB(self.config.database)
        self.addCleanup(self.db.close)
        self.db.add_user("boss", auth.hash_password("boss-password"), "owner")
        self.db.add_user("mod", auth.hash_password("mod-password"), "moderator")
        self.manager = ServerManager(self.config, self.db, alerts=FakeAlerts())
        self.client = TestClient(TestServer(create_app(self.config, self.db, self.manager, start_manager=False)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        kill = shot("10:30:00.000", "GazLagom", GAZ, 1, 0, 0)
        write_log(self.logs, "logs_2026-09-25_10-16-32", REAL_LOG + kill + blast("10:40:00.000", 2, 0, 0) * 3)
        Path(self.logs, "logs_2026-09-25_10-16-32", "script.log").write_text("SCRIPT (E): Virtual Machine Exception\n")
        write_log(self.logs, "logs_2026-09-25_11-00-00", arrive("11:05:00.000", "Buford", BUFORD, "146.70.168.126"))

    async def archive(self):
        state = self.manager.states["server-1"]
        await self.manager.archive_logs(state, LogReader(str(self.logs)))

    async def test_finished_games_are_kept(self):
        await self.archive()
        game = self.db.archived_game("server-1", "logs_2026-09-25_10-16-32")
        self.assertEqual((game["players"], game["kills"], game["flags"]), (2, 4, 1))
        self.assertTrue(Path(game["path"]).is_file())
        self.assertEqual(Path(game["path"]).parent, Path(self.tmp.name, "data", "log-archive", "server-1"))
        self.assertIsNone(self.db.archived_game("server-1", "logs_2026-09-25_11-00-00"))
        # The game's own folder can go; the archive stays.
        shutil.rmtree(Path(self.logs, "logs_2026-09-25_10-16-32"))
        await self.archive()
        self.assertEqual(len(self.db.archived("server-1")), 1)

    async def test_each_game_keeps_per_player_numbers(self):
        await self.archive()
        rows = {r["identity"]: r for r in self.db.all("SELECT * FROM game_players")}
        gaz = rows[GAZ]
        self.assertEqual((gaz["kills"], gaz["rifle"], gaz["heads"], gaz["long"]), (1, 1, 1, 0))
        # A game archived before these numbers existed is read again in the background.
        self.db.write("DELETE FROM game_players")
        self.db.write("DELETE FROM scored_games")
        await self.archive()
        self.assertEqual(self.db.one("SELECT rifle FROM game_players WHERE identity = ?", GAZ)["rifle"], 1)
        self.assertEqual(self.db.unread_games("server-1"), [])

    def test_the_database_lets_the_bot_read_while_the_panel_writes(self):
        self.assertEqual(self.db.one("PRAGMA journal_mode")[0], "wal")
        reader = self.db.reader()
        self.addCleanup(reader.close)
        self.assertEqual(reader.user_by_name("boss")["role"], "owner")
        with self.assertRaises(sqlite3.OperationalError):
            reader.log("boss", "write through a reader")

    async def test_old_saved_logs_go_but_the_game_and_the_audit_log_stay(self):
        await self.archive()
        game = self.db.archived_game("server-1", "logs_2026-09-25_10-16-32")
        old = now() - 200 * 86400
        self.db.write("UPDATE log_archive SET started = ?", old)
        self.db.write("INSERT INTO audit (at, username, action) VALUES (?, 'boss', 'long ago')", old)
        self.db.add_event("server-1", "online", at=old)
        self.db.add_event("server-1", "online")
        self.manager.prune()
        self.assertFalse(Path(game["path"]).exists())
        kept = self.db.archived_game("server-1", "logs_2026-09-25_10-16-32")
        self.assertEqual((kept["path"], kept["kills"]), ("", 4))
        self.assertIsNotNone(self.db.one("SELECT 1 FROM audit WHERE action = 'long ago'"))
        self.assertEqual(len(self.db.events("server-1")), 1)
        self.assertEqual(self.db.unread_games("server-1"), [])
        self.manager.prune()

    async def test_a_game_read_again_only_gets_what_it_lacks(self):
        await self.archive()
        self.assertIsNotNone(self.db.one("SELECT 1 FROM platforms_read"))
        self.db.write("DELETE FROM platforms_read")
        self.db.write("UPDATE game_players SET kills = 99")
        [row] = self.db.unread_games("server-1")
        self.assertEqual((row["no_scores"], row["no_kills"], row["no_platforms"]), (0, 0, 1))
        await self.archive()
        self.assertEqual(self.db.unread_games("server-1"), [])
        self.assertEqual(self.db.one("SELECT MAX(kills) FROM game_players")[0], 99)

    async def test_how_far_a_deleted_log_was_read_is_forgotten(self):
        state, reader = self.manager.states["server-1"], LogReader(str(self.logs))
        await self.manager.read_logs(state, reader)
        self.assertEqual(len(self.db.log_positions("server-1")), 2)
        shutil.rmtree(Path(self.logs, "logs_2026-09-25_10-16-32"))
        self.manager.forget_gone_logs(state, reader)
        self.assertEqual([Path(p).parent.name for p in self.db.log_positions("server-1")], ["logs_2026-09-25_11-00-00"])
        # A log folder that can't be read forgets nothing.
        self.manager.forget_gone_logs(state, LogReader(str(Path(self.tmp.name, "missing"))))
        self.assertEqual(len(self.db.log_positions("server-1")), 1)

    async def test_investigate_reads_in_another_thread(self):
        await self.archive()
        await self.client.post("/login", data={"username": "boss", "password": "boss-password"})
        reply = await self.client.get(f"/player/{GAZ}/investigate?days=all")
        self.assertEqual(reply.status, 200)
        self.assertIn("GazLagom", await reply.text())

    async def test_unusual_players(self):
        for n in range(12):
            heads = 30 if n == 0 else 8
            self.db.add_game_players("server-1", f"logs_2026-09-25_1{n % 10}-00-0{n // 10}", now() - 3600, [{
                "identity": person(n), "name": f"P{n}", "first": 0, "last": 7200, "kills": 30, "deaths": 20,
                "rifle": 30, "heads": heads, "long": 3, "metres": 3000.0, "measured": 30}])
        self.db.add_game_players("server-1", "logs_2026-09-25_09-00-00", now() - 3600, [{
            "identity": person(99), "name": "Few", "first": 0, "last": 600, "kills": 3, "deaths": 1,
            "rifle": 3, "heads": 3, "long": 0, "metres": 0.0, "measured": 0}])
        await self.client.post("/login", data={"username": "mod", "password": "mod-password"})
        html = await (await self.client.get("/players/unusual?show=all")).text()
        self.assertLess(html.index("P0"), html.index("P1<"))
        self.assertEqual(html.count('class="pill down"'), 2)
        self.assertIn('<span class="pill down">100%</span>', html)
        self.assertNotIn("Few", html)
        html = await (await self.client.get("/players/unusual")).text()
        self.assertIn("P0", html)
        self.assertNotIn("P1<", html)
        self.assertIn("11 normal players and staff hidden", html)

    async def test_kill_log_finds_a_revenge_teamkill(self):
        tk = lambda clock, killer, killer_id, victim: shot(clock, killer, killer_id, victim, 0, 0).replace("KILL ENEMY", "KILL TK")
        log = (tk("12:03:10.000", "Victim5", person(5), 72) + tk("12:05:40.000", "Rogue", person(72), 5)
               + shot("12:20:00.000", "Rogue", person(72), 6, 0, 0, metres=120))
        write_log(self.logs, "logs_2026-09-26_12-00-00", log)
        write_log(self.logs, "logs_2026-09-26_13-00-00", "")
        await self.archive()
        await self.client.post("/login", data={"username": "mod", "password": "mod-password"})
        html = await (await self.client.get(f"/player/{person(72)}?log=tk_by&period=last")).text()
        self.assertIn("Teamkills they did · Their last game (1)", html)
        self.assertIn("26 Sep 2026 · 12:05:40", html)
        self.assertIn("2 min 30 s after Victim5 teamkilled Victim72 at 12:03:10", html)
        self.assertIn("/server/server-1/game/logs_2026-09-26_12-00-00", html)
        everything = await (await self.client.get(f"/player/{person(72)}?log=all&day=2026-09-26")).text()
        self.assertIn("All their kills and deaths · 2026-09-26 (3)", everything)
        self.assertIn("bullet, 120 m, hit in the head", everything)
        self.assertEqual((await self.client.get(f"/player/{person(72)}?log=all&day=2026-02-31")).status, 200)
        victim = await (await self.client.get(f"/player/{person(5)}?log=tk_on&period=7")).text()
        self.assertIn("Who teamkilled them", victim)
        self.assertNotIn("Revenge?", victim.split("Kill log")[1].split("Rogue")[0])
        # A game saved before the kill log existed is read in the background.
        self.db.write("DELETE FROM kills")
        self.db.write("DELETE FROM kills_read")
        await self.archive()
        self.assertEqual(self.db.one("SELECT COUNT(*) AS n FROM kills WHERE killer = ?", person(72))["n"], 2)

    async def test_history_and_a_past_game(self):
        await self.archive()
        await self.client.post("/login", data={"username": "boss", "password": "boss-password"})
        shutil.rmtree(Path(self.logs, "logs_2026-09-25_10-16-32"))
        html = await (await self.client.get("/server/server-1?day=2026-09-25")).text()
        self.assertIn("Games on 2026-09-25", html)
        self.assertIn("/server/server-1/game/logs_2026-09-25_10-16-32", html)
        self.assertIn("In progress", html)
        self.assertIn("1 sus", html)
        html = await (await self.client.get("/server/server-1/game/logs_2026-09-25_10-16-32")).text()
        self.assertIn("GazLagom", html)
        self.assertIn("203.0.113.7", html)
        self.assertIn("3 players were blown up in the same second", html)
        live = await (await self.client.get("/server/server-1/game/logs_2026-09-25_11-00-00")).text()
        self.assertIn("Buford", live)
        replay = await (await self.client.get("/server/server-1/game/logs_2026-09-25_10-16-32/replay.json")).json()
        self.assertEqual((replay["saves"], replay["started"] < replay["ended"]), ([], True))
        self.assertTrue(all(k["to"] for k in replay["kills"]))
        response = await self.client.get("/server/server-1/game/logs_2026-09-25_10-16-32/log")
        self.assertEqual(response.headers["Content-Type"], "application/gzip")
        with tarfile.open(fileobj=io.BytesIO(await response.read())) as tar:
            self.assertIn(b"GazLagom", tar.extractfile("logs_2026-09-25_10-16-32/console.log").read())
            self.assertIn("logs_2026-09-25_10-16-32/script.log", tar.getnames())
        live = await self.client.get("/server/server-1/game/logs_2026-09-25_11-00-00/log")
        with tarfile.open(fileobj=io.BytesIO(await live.read())) as tar:
            self.assertIn(b"Buford", tar.extractfile("logs_2026-09-25_11-00-00/console.log").read())
        self.assertEqual(self.db.audit()[0]["action"], "download log")

    async def test_moderators_see_games_but_not_ips_or_logs(self):
        await self.archive()
        await self.client.post("/login", data={"username": "mod", "password": "mod-password"})
        html = await (await self.client.get("/server/server-1/game/logs_2026-09-25_10-16-32")).text()
        self.assertIn("GazLagom", html)
        self.assertNotIn("203.0.113.7", html)
        self.assertEqual((await self.client.get("/server/server-1/game/logs_2026-09-25_10-16-32/log")).status, 403)

    async def test_upload_an_old_game(self):
        await self.client.post("/login", data={"username": "boss", "password": "boss-password"})
        html = await (await self.client.get("/server/server-1#history")).text()
        action = re.search(r'action="(/server/server-1/history/upload\?csrf=[^"]+)"', html)[1]
        text = "Log /x/logs/logs_2026-09-20_08-00-00/console.log started at 2026-09-20 08:00:00\n" + \
            arrive("08:05:00.000", "Buford", BUFORD, "146.70.168.126") + blast("08:10:00.000", 2, 0, 0) * 3
        form = aiohttp.FormData()
        form.add_field("log", text.encode(), filename="logs1-926.txt", content_type="text/plain")
        response = await self.client.post(action, data=form)
        self.assertEqual(response.url.path, "/server/server-1/game/logs_2026-09-20_08-00-00")
        page = await response.text()
        self.assertIn("Buford", page)
        self.assertIn("same second", page)
        self.assertEqual(self.db.archived_game("server-1", "logs_2026-09-20_08-00-00")["players"], 1)
        self.assertEqual(self.db.audit()[0]["action"], "upload log")
        self.assertEqual(list(Path(self.manager.archive_root, "server-1", ".upload").iterdir()), [])
        again = aiohttp.FormData()
        again.add_field("log", text.encode(), filename="x.txt")
        self.assertIn("already in History", await (await self.client.post(action, data=again)).text())
        stale = aiohttp.FormData()
        stale.add_field("log", text.encode(), filename="x.txt")
        self.assertEqual((await self.client.post("/server/server-1/history/upload?csrf=nope", data=stale)).status, 403)

    async def test_upload_link_without_a_login(self):
        await self.client.post("/login", data={"username": "boss", "password": "boss-password"})
        html = await (await self.client.get("/server/server-1")).text()
        token = re.search(r'name="csrf" value="([^"]+)"', html)[1]
        page = await (await self.client.post("/server/server-1/upload-links", data={"csrf": token})).text()
        link = re.search(r"https?://[^/\s]+(/drop/[\w-]+)", page)[1]
        self.assertIn("Link by boss, 0 uploads", page)
        self.assertNotIn(link, await (await self.client.get("/server/server-1")).text())
        await self.client.post("/logout", data={"csrf": token})
        self.assertIn("Upload a log", await (await self.client.get(link)).text())
        text = "Log /x/logs/logs_2026-09-20_08-00-00/console.log started at 2026-09-20 08:00:00\n" + \
            arrive("08:05:00.000", "Buford", BUFORD, "146.70.168.126")
        form = aiohttp.FormData()
        form.add_field("log", text.encode(), filename="console.log", content_type="text/plain")
        self.assertIn("is now in Server 1's History", await (await self.client.post(link, data=form)).text())
        raw = text.replace("2026-09-20_08-00-00", "2026-09-21_08-00-00").encode()
        response = await self.client.post(link, data=raw)
        self.assertEqual(await response.text(), "Added logs_2026-09-21_08-00-00 to Server 1's History.\n")
        self.assertEqual(len(self.db.archived("server-1")), 2)
        self.assertEqual(self.db.audit()[0]["username"], "upload link (boss)")
        bad = await self.client.post(link, data=b"no date in here")
        self.assertEqual(bad.status, 400)
        self.assertEqual((await self.client.get("/drop/made-up-token")).status, 404)
        self.db.write("UPDATE upload_links SET revoked = 1")
        self.assertEqual((await self.client.get(link)).status, 404)

    async def test_a_box_report_through_an_upload_link(self):
        await self.client.post("/login", data={"username": "boss", "password": "boss-password"})
        html = await (await self.client.get("/server/server-1")).text()
        token = re.search(r'name="csrf" value="([^"]+)"', html)[1]
        page = await (await self.client.post("/server/server-1/upload-links", data={"csrf": token})).text()
        link = re.search(r"https?://[^/\s]+(/drop/[\w-]+)", page)[1]
        self.assertIn("No reports yet", await (await self.client.get("/surveys")).text())
        await self.client.post("/logout", data={"csrf": token})
        sent = await self.client.post(link + "?kind=survey", data=b"=== machine ===\nUbuntu 24.04\n",
                                      headers={"Content-Type": "text/plain"})
        self.assertEqual(await sent.text(), "Report sent. All done, nothing else to do.\n")
        self.assertEqual(self.db.archived("server-1"), set())
        self.assertEqual((await self.client.get("/surveys", allow_redirects=False)).status, 302)
        await self.client.post("/login", data={"username": "boss", "password": "boss-password"})
        self.assertIn("Ubuntu 24.04", await (await self.client.get("/surveys")).text())
        self.assertIn("box report", [a["action"] for a in self.db.audit()])
        await self.client.post("/logout", data={"csrf": await self.csrf("/surveys") if False else token})
        script = await self.client.get("/survey.sh")
        self.assertEqual(script.status, 200)
        self.assertIn("OYB box report", await script.text())

    async def test_moderators_cannot_make_upload_links(self):
        await self.client.post("/login", data={"username": "mod", "password": "mod-password"})
        html = await (await self.client.get("/server/server-1")).text()
        self.assertNotIn("upload-links", html)
        token = re.search(r'name="csrf" value="([^"]+)"', html)[1]
        self.assertEqual((await self.client.post("/server/server-1/upload-links", data={"csrf": token})).status, 403)

    async def test_moderators_cannot_upload(self):
        await self.client.post("/login", data={"username": "mod", "password": "mod-password"})
        html = await (await self.client.get("/server/server-1")).text()
        self.assertNotIn("history/upload", html)

    async def test_only_real_game_folders(self):
        await self.client.post("/login", data={"username": "boss", "password": "boss-password"})
        for folder in ("..", "logs_2026-09-25_10-16-3", "nope"):
            self.assertEqual((await self.client.get(f"/server/server-1/game/{folder}")).status, 404)
        self.assertEqual((await self.client.get("/server/server-1/game/logs_2020-01-01_00-00-00")).status, 404)


class RconClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.transport, self.fake = await serve(0, "secret", chunk=20, direct=True)
        self.port = self.transport.get_extra_info("sockname")[1]
        self.addCleanup(self.transport.close)

    async def test_login_and_multipart_reply(self):
        client = RconClient("127.0.0.1", self.port, "secret", timeout=2)
        await client.connect()
        self.addCleanup(client.close)
        self.assertEqual(await client.command("#players"), self.fake.players_text())

    async def test_reforger_sends_output_as_messages(self):
        self.fake.direct = False
        client = RconClient("127.0.0.1", self.port, "secret", timeout=2)
        await client.connect()
        self.addCleanup(client.close)
        self.assertEqual(await client.command("#players"), self.fake.players_text())
        self.assertEqual(await client.command("#kick 1"), "Player 1 kicked")

    async def test_long_output_in_several_messages(self):
        self.fake.direct = False
        self.fake.pieces = 2
        self.fake.players = [(str(n), f"Player{n}", f"{n:08d}-aaaa-bbbb-cccc-dddddddddddd") for n in range(1, 10)]
        client = RconClient("127.0.0.1", self.port, "secret", timeout=2)
        stray = []
        client.on_message = stray.append
        await client.connect()
        self.addCleanup(client.close)
        self.assertEqual(await client.command("#players"), self.fake.players_text())
        await asyncio.sleep(0.5)
        self.assertEqual([t for t in stray if not t.startswith("Logged In!")], [])

    async def test_unknown_command_is_an_error(self):
        self.fake.direct = False
        client = RconClient("127.0.0.1", self.port, "secret", timeout=2)
        await client.connect()
        self.addCleanup(client.close)
        with self.assertRaisesRegex(RconError, "unknown command 'unknown'"):
            await client.command("#unknown")

    async def test_no_output_does_not_hang(self):
        self.fake.direct = False
        self.fake.reply = lambda text: ""
        client = RconClient("127.0.0.1", self.port, "secret", timeout=2, output_wait=0.2)
        await client.connect()
        self.addCleanup(client.close)
        self.assertEqual(await client.command("#restart"), "")

    async def test_wrong_password(self):
        client = RconClient("127.0.0.1", self.port, "nope", timeout=2)
        with self.assertRaisesRegex(RconError, "wrong rcon password"):
            await client.connect()

    async def test_command_replies_are_not_server_messages(self):
        self.fake.direct = False
        client = RconClient("127.0.0.1", self.port, "secret", timeout=2)
        seen = []
        client.on_message = seen.append
        await client.connect()
        self.addCleanup(client.close)
        await client.command("#players")
        self.fake.say("Admin message from the game")
        await asyncio.sleep(0.1)
        self.assertEqual(seen, ["Logged In! Client ID: #1", "Admin message from the game"])

    async def test_server_messages_are_acknowledged(self):
        client = RconClient("127.0.0.1", self.port, "secret", timeout=2)
        seen = []
        client.on_message = seen.append
        await client.connect()
        self.addCleanup(client.close)
        self.fake.say("hello", seq=7)
        await client.command("#players")
        self.assertEqual(seen, ["hello"])

    async def test_nobody_listening(self):
        client = RconClient("127.0.0.1", 1, "secret", timeout=0.3)
        with self.assertRaises((RconError, OSError)):
            await client.connect()


def panel_config(port, **extra):
    server = ServerConfig(id="server-1", name="Server 1", rcon_port=port, rcon_password="secret", **extra)
    spare = ServerConfig(id="server-2", name="Server 2")
    return PanelConfig(database=":memory:", cookie_secure=False, poll_seconds=0.05, servers=[server, spare])


class ManagerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.transport, self.fake = await serve(0, "secret")
        self.addCleanup(self.transport.close)
        port = self.transport.get_extra_info("sockname")[1]
        self.db = PanelDB(":memory:")
        self.manager = ServerManager(panel_config(port), self.db)

    async def asyncTearDown(self):
        await self.manager.stop()
        self.db.close()

    async def wait_for(self, check):
        for _ in range(100):
            if check():
                return
            await asyncio.sleep(0.02)
        self.fail("timed out")

    async def test_players_are_polled_and_remembered(self):
        self.manager.start()
        state = self.manager.state("server-1")
        await self.wait_for(lambda: len(state.players) == 3)
        self.assertTrue(state.online)
        self.assertEqual(self.db.player(HAVOC)["name"], "Sgt Havoc")
        self.assertIn("not set up", self.manager.state("server-2").error)

    async def test_ban_made_while_offline_is_applied_on_connect(self):
        ban = self.db.add_ban(HAVOC, "Havoc", "teamkilling", "owner")
        self.assertEqual(await self.manager.push_ban(self.db.ban(ban)), {"server-1": "queued until the server is back"})
        self.manager.start()
        await self.wait_for(lambda: HAVOC in self.fake.bans)
        self.assertEqual(self.fake.bans[HAVOC], "teamkilling")
        self.assertIn(f"#ban create {HAVOC} 0 teamkilling", self.fake.commands)

    async def test_a_hash_in_the_reason_is_not_sent_to_the_game(self):
        from panel.servers import game_reason
        reason = 'impersonation N word, platoon spam on 42. #12 J4GGN4TH'
        self.assertEqual(game_reason(reason), 'impersonation N word, platoon spam on 42. 12 J4GGN4TH')
        self.assertEqual(game_reason('"#"'), 'Banned')
        ban = self.db.add_ban(HAVOC, "Havoc", reason, "owner")
        self.manager.start()
        await self.wait_for(lambda: HAVOC in self.fake.bans)
        self.assertIn(f"#ban create {HAVOC} 0 impersonation N word, platoon spam on 42. 12 J4GGN4TH", self.fake.commands)
        self.assertEqual(self.db.ban(ban)["reason"], reason)       # the panel keeps what was typed

    async def test_kick_rejects_non_numeric_ids(self):
        self.manager.start()
        await self.wait_for(lambda: self.manager.state("server-1").online)
        with self.assertRaises(RconError):
            await self.manager.kick("server-1", "0; #shutdown")
        await self.manager.kick("server-1", "1")
        self.assertIn("#kick 1", self.fake.commands)

    async def test_stop_survives_a_swallowed_cancel(self):
        async def stubborn():
            while not self.manager._stopping:
                try:
                    await asyncio.sleep(0.01)
                except asyncio.CancelledError:
                    pass
        self.manager._tasks.append(asyncio.create_task(stubborn()))
        await asyncio.wait_for(self.manager.stop(), 5)
        self.assertEqual(self.manager._tasks, [])

    async def test_service_actions_need_a_service(self):
        with self.assertRaisesRegex(RconError, "no systemd service"):
            await self.manager.power("server-1", "stop")


class WebTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.transport, self.fake = await serve(0, "secret")
        self.addCleanup(self.transport.close)
        port = self.transport.get_extra_info("sockname")[1]
        self.config = panel_config(port)
        self.db = PanelDB(":memory:")
        self.db.add_user("boss", auth.hash_password("boss-password"), "owner")
        self.db.add_user("mod", auth.hash_password("mod-password"), "moderator")
        self.manager = ServerManager(self.config, self.db)
        self.manager.start()
        app = create_app(self.config, self.db, self.manager, start_manager=False)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        for _ in range(100):
            if self.manager.state("server-1").players:
                break
            await asyncio.sleep(0.02)

    async def asyncTearDown(self):
        await self.client.close()
        await self.manager.stop()
        self.db.close()

    async def login(self, username, password):
        response = await self.client.post("/login", data={"username": username, "password": password})
        return response

    async def csrf(self, path="/"):
        html = await (await self.client.get(path)).text()
        return re.search(r'name="csrf" value="([^"]+)"', html).group(1)

    async def test_owners_restart_the_bot_from_the_discord_page(self):
        await self.login("boss", "boss-password")
        self.assertIn("Restart the bot", await (await self.client.get("/discord")).text())
        token = await self.csrf("/discord")
        with unittest.mock.patch("panel.web.systemctl", new=unittest.mock.AsyncMock(return_value="")) as run:
            response = await self.client.post("/bot/restart", data={"csrf": token}, allow_redirects=False)
        self.assertEqual(response.status, 302)
        run.assert_awaited_once_with("restart", "reforger-timer.service")
        self.assertEqual(self.db.audit()[0]["action"], "restart bot")
        with unittest.mock.patch("panel.web.systemctl", new=unittest.mock.AsyncMock(side_effect=RconError("sudo: a password is required"))):
            await self.client.post("/bot/restart", data={"csrf": token})
        self.assertFalse(self.db.audit()[0]["ok"])
        await self.client.post("/logout", data={"csrf": token})
        await self.login("mod", "mod-password")
        token = await self.csrf("/")
        with unittest.mock.patch("panel.web.systemctl", new=unittest.mock.AsyncMock()) as run:
            response = await self.client.post("/bot/restart", data={"csrf": token}, allow_redirects=False)
        self.assertEqual(response.status, 403)
        run.assert_not_awaited()

    async def test_restart_bot_can_be_ticked_for_one_person_without_server_power(self):
        self.db.add_user("adm", auth.hash_password("adm-password"), "admin")
        adm = self.db.user_by_name("adm")["id"]
        self.db.set_grants(adm, {"discord"})
        await self.login("adm", "adm-password")
        self.assertNotIn("Restart the bot", await (await self.client.get("/discord")).text())
        token = await self.csrf("/discord")
        with unittest.mock.patch("panel.web.systemctl", new=unittest.mock.AsyncMock()) as run:
            response = await self.client.post("/bot/restart", data={"csrf": token}, allow_redirects=False)
        self.assertEqual(response.status, 403)
        run.assert_not_awaited()
        self.db.set_grants(adm, {"discord", "restart_bot"})
        self.assertIn("Restart the bot", await (await self.client.get("/discord")).text())
        with unittest.mock.patch("panel.web.systemctl", new=unittest.mock.AsyncMock(return_value="")) as run:
            response = await self.client.post("/bot/restart", data={"csrf": token}, allow_redirects=False)
        self.assertEqual(response.status, 302)
        run.assert_awaited_once_with("restart", "reforger-timer.service")
        self.assertIn(("restart_bot", "Restart the Discord bot"), auth.GRANTS)

    async def test_notes_are_edited_and_deleted_by_their_author_and_the_right_roles_and_logged(self):
        self.db.add_user("mod2", auth.hash_password("mod2-password"), "moderator")
        self.db.add_user("chief", auth.hash_password("chief-password"), "manager")
        identity = "11111111-2222-4333-8444-555555555555"
        mine = self.db.add_note(identity, "mod", "my note")
        theirs = self.db.add_note(identity, "mod2", "their note")
        base = f"/player/{identity}/notes"
        # A moderator changes and removes their own notes, and no one else's.
        await self.login("mod", "mod-password")
        page = await (await self.client.get(f"/player/{identity}")).text()
        self.assertIn(f"{base}/{mine}/edit", page)
        self.assertIn(f"{base}/{mine}/delete", page)
        self.assertNotIn(f"{base}/{theirs}/edit", page)
        self.assertNotIn(f"{base}/{theirs}/delete", page)
        token = await self.csrf(f"/player/{identity}")
        for action in ("edit", "delete"):
            refused = await self.client.post(f"{base}/{theirs}/{action}", data={"csrf": token, "body": "hijacked"})
            self.assertEqual(refused.status, 403)
            self.assertFalse(self.db.audit()[0]["ok"])
        self.assertEqual(self.db.note(theirs)["body"], "their note")
        await self.client.post(f"{base}/{mine}/edit", data={"csrf": token, "body": "my note, changed"})
        self.assertEqual(self.db.note(mine)["body"], "my note, changed")
        self.assertEqual(self.db.note(mine)["edited_by"], "mod")
        entry = self.db.audit()[0]
        self.assertEqual((entry["username"], entry["action"], entry["target"]), ("mod", "edited note", identity))
        self.assertIn("Was: my note | Now: my note, changed", entry["detail"])
        await self.client.post(f"{base}/{mine}/delete", data={"csrf": token})
        self.assertIsNone(self.db.note(mine))
        entry = self.db.audit()[0]
        self.assertEqual((entry["username"], entry["action"]), ("mod", "deleted note"))
        self.assertIn("my note, changed", entry["detail"])
        await self.client.post("/logout", data={"csrf": token})
        # A senior admin edits anyone's note but can't delete another person's.
        await self.login("boss", "boss-password")
        page = await (await self.client.get(f"/player/{identity}")).text()
        self.assertIn(f"{base}/{theirs}/edit", page)
        self.assertNotIn(f"{base}/{theirs}/delete", page)
        token = await self.csrf(f"/player/{identity}")
        await self.client.post(f"{base}/{theirs}/edit", data={"csrf": token, "body": "their note, fixed"})
        entry = self.db.audit()[0]
        self.assertEqual((entry["username"], entry["action"]), ("boss", "edited note"))
        self.assertIn("written by mod2", entry["detail"])
        self.assertIn("Was: their note | Now: their note, fixed", entry["detail"])
        refused = await self.client.post(f"{base}/{theirs}/delete", data={"csrf": token})
        self.assertEqual(refused.status, 403)
        self.assertIsNotNone(self.db.note(theirs))
        await self.client.post("/logout", data={"csrf": token})
        # A manager can delete anyone's.
        await self.login("chief", "chief-password")
        page = await (await self.client.get(f"/player/{identity}")).text()
        self.assertIn(f"{base}/{theirs}/delete", page)
        token = await self.csrf(f"/player/{identity}")
        await self.client.post(f"{base}/{theirs}/delete", data={"csrf": token})
        self.assertIsNone(self.db.note(theirs))
        entry = self.db.audit()[0]
        self.assertEqual((entry["username"], entry["action"]), ("chief", "deleted note"))
        self.assertIn("their note, fixed", entry["detail"])

    async def test_an_edited_note_says_so_and_an_empty_one_is_refused(self):
        identity = "11111111-2222-4333-8444-555555555555"
        note = self.db.add_note(identity, "mod", "first")
        await self.login("mod", "mod-password")
        token = await self.csrf(f"/player/{identity}")
        await self.client.post(f"/player/{identity}/notes/{note}/edit", data={"csrf": token, "body": "   "})
        self.assertEqual(self.db.note(note)["body"], "first")
        await self.client.post(f"/player/{identity}/notes/{note}/edit", data={"csrf": token, "body": "second"})
        page = await (await self.client.get(f"/player/{identity}")).text()
        self.assertIn("edited by mod", page)

    async def test_admins_give_and_withdraw_warnings_and_moderators_cannot(self):
        identity = "11111111-2222-4333-8444-555555555555"
        await self.login("mod", "mod-password")
        token = await self.csrf(f"/player/{identity}")
        refused = await self.client.post(f"/player/{identity}/warn", data={"csrf": token, "reason": "x"})
        self.assertEqual(refused.status, 403)
        self.assertIsNone(self.db.open_warning(identity))
        await self.client.post("/logout", data={"csrf": token})
        await self.login("boss", "boss-password")
        token = await self.csrf(f"/player/{identity}")
        await self.client.post(f"/player/{identity}/warn", data={"csrf": token, "reason": "friendly fire"})
        await self.client.post(f"/player/{identity}/warn", data={"csrf": token, "reason": "again"})
        self.assertEqual(len(self.db.warnings(identity)), 2)
        self.assertEqual(self.db.audit()[0]["action"], "warned")
        page = await (await self.client.get(f"/player/{identity}")).text()
        self.assertIn("friendly fire", page)
        for _ in range(2):
            warning = self.db.open_warning(identity)["id"]
            await self.client.post(f"/player/{identity}/warn/{warning}/withdraw", data={"csrf": token})
        self.assertIsNone(self.db.open_warning(identity))
        self.assertEqual(self.db.audit()[0]["action"], "withdrew warning")

    async def test_warnings_are_changed_by_their_giver_and_only_higher_roles(self):
        self.db.add_user("adm1", auth.hash_password("adm1-password"), "admin")
        self.db.add_user("adm2", auth.hash_password("adm2-password"), "admin")
        self.db.add_user("chief", auth.hash_password("chief-password"), "manager")
        identity = "11111111-2222-4333-8444-555555555555"
        base = f"/player/{identity}/warn"
        by_admin = self.db.add_warning(identity, "P", "adm1", "first")
        by_senior = self.db.add_warning(identity, "P", "boss", "second")
        by_manager = self.db.add_warning(identity, "P", "chief", "third")

        async def act(user, warning, action, **data):
            await self.login(user, f"{user}-password" if user != "boss" else "boss-password")
            token = await self.csrf(f"/player/{identity}")
            response = await self.client.post(f"{base}/{warning}/{action}", data={"csrf": token, **data})
            await self.client.post("/logout", data={"csrf": token})
            return response.status
        # An admin changes their own, not another admin's, and never a senior admin's.
        self.assertEqual(await act("adm2", by_admin, "edit", reason="hijack"), 403)
        self.assertEqual(await act("adm2", by_admin, "delete"), 403)
        self.assertEqual(self.db.warning(by_admin)["reason"], "first")
        self.assertEqual(await act("adm1", by_senior, "delete"), 403)
        await act("adm1", by_admin, "edit", reason="mine, changed")
        self.assertEqual(self.db.warning(by_admin)["reason"], "mine, changed")
        self.assertEqual(self.db.warning(by_admin)["edited_by"], "adm1")
        # A senior admin changes an admin's and their own, not a manager's.
        await act("boss", by_admin, "edit", reason="senior edit")
        self.assertEqual(self.db.warning(by_admin)["edited_by"], "boss")
        self.assertEqual(await act("boss", by_manager, "delete"), 403)
        await act("boss", by_senior, "delete")
        self.assertIsNone(self.db.warning(by_senior))
        # A manager changes everyone's below them and their own.
        await act("chief", by_admin, "delete")
        self.assertIsNone(self.db.warning(by_admin))
        self.assertIsNotNone(self.db.warning(by_manager))
        self.assertEqual(self.db.audit()[0]["action"], "deleted warning")

    async def test_a_note_can_only_be_deleted_from_its_own_players_page(self):
        note = self.db.add_note("11111111-2222-4333-8444-555555555555", "mod", "hello")
        await self.login("mod", "mod-password")
        token = await self.csrf("/")
        response = await self.client.post(f"/player/99999999-2222-4333-8444-555555555555/notes/{note}/delete",
                                          data={"csrf": token})
        self.assertEqual(response.status, 404)
        self.assertIsNotNone(self.db.note(note))

    async def test_owners_can_give_one_person_one_discord_page(self):
        self.db.add_user("mo", auth.hash_password("mo-password-1"), "moderator")
        mo = self.db.user_by_name("mo")["id"]
        await self.login("boss", "boss-password")
        token = await self.csrf("/users")
        self.assertIn(f'href="/users/{mo}/access"', await (await self.client.get("/users")).text())
        page = await (await self.client.get(f"/users/{mo}/access")).text()
        self.assertIn('value="discord:welcome"', page)
        self.assertIn('value="kick" checked', page)
        await self.client.post(f"/users/{mo}", data={"csrf": token, "action": "grants",
                                                     "grant": ["discord:welcome", "kick", "notes", "made-up"]})
        self.assertEqual(self.db.grants(mo), {"discord:welcome"})
        self.assertEqual(self.db.audit()[0]["action"], "changed access")
        await self.client.post("/logout", data={"csrf": token})
        await self.login("mo", "mo-password-1")
        home = await (await self.client.get("/")).text()
        self.assertIn('href="/discord"', home)
        self.assertNotIn('href="/website"', home)
        home = await (await self.client.get("/discord")).text()
        self.assertIn('href="/discord/welcome"', home)
        self.assertNotIn('href="/discord/posts"', home)
        self.assertNotIn("Setup", home)
        welcome = await (await self.client.get("/discord/welcome")).text()
        self.assertIn('href="/discord"', welcome)
        self.assertEqual((await self.client.get("/discord/posts")).status, 403)
        self.assertEqual((await self.client.get("/discord/channels")).status, 403)
        self.assertEqual((await self.client.get("/website")).status, 403)
        guide = await (await self.client.get("/guide")).text()
        self.assertIn("/guide/discord-messages", guide)
        self.assertNotIn("/guide/admins", guide)
        self.assertEqual((await self.client.get("/users")).status, 403)

    async def test_extra_access_on_top_of_a_role(self):
        self.db.add_user("adm", auth.hash_password("adm-password"), "admin")
        adm = self.db.user_by_name("adm")["id"]
        self.db.set_grants(adm, {"ips", "discord"})
        await self.login("adm", "adm-password")
        player = await (await self.client.get(f"/player/{BUFORD}")).text()
        self.assertIn("Connections", player)
        self.assertEqual((await self.client.get("/discord/posts")).status, 200)
        guide = await (await self.client.get("/guide/players")).text()
        self.assertIn("IP address", guide)
        await self.client.post("/logout", data={"csrf": await self.csrf("/")})
        await self.login("boss", "boss-password")
        token = await self.csrf("/users")
        await self.client.post(f"/users/{adm}", data={"csrf": token, "action": "grants",
                                                      "grant": ["discord", "discord:welcome", "kick", "notes", "ban", "warn"]})
        self.assertEqual(self.db.grants(adm), {"discord"})

    async def test_owners_can_take_one_thing_off_one_person(self):
        self.db.add_user("adm", auth.hash_password("adm-password"), "admin")
        adm = self.db.user_by_name("adm")["id"]
        await self.login("boss", "boss-password")
        token = await self.csrf("/users")
        await self.client.post(f"/users/{adm}", data={"csrf": token, "action": "grants",
                                                      "grant": ["kick", "notes", "box", "warn"]})
        self.assertEqual(self.db.grants(adm), {"-ban", "box"})
        self.assertIn("1 extra, 1 taken off", await (await self.client.get("/users")).text())
        await self.client.post("/logout", data={"csrf": token})
        await self.login("adm", "adm-password")
        token = await self.csrf("/bans")
        response = await self.client.post("/bans", data={"csrf": token, "identity": BUFORD, "reason": "x"},
                                          allow_redirects=False)
        self.assertEqual(response.status, 403)
        self.assertEqual((await self.client.get("/network")).status, 200)
        self.assertIn('href="/data"', await (await self.client.get("/players")).text())
        self.assertEqual((await self.client.get("/settings/pictures")).status, 403)

    async def test_admins_ban_but_cannot_unban_or_see_ips(self):
        self.db.add_user("adm", auth.hash_password("adm-password"), "admin")
        ban = self.db.add_ban(BUFORD, "Buford", "cheating", "boss", None)
        await self.login("adm", "adm-password")
        bans = await (await self.client.get("/bans")).text()
        self.assertIn('action="/bans"', bans)
        self.assertNotIn("/remove", bans)
        token = await self.csrf("/bans")
        response = await self.client.post(f"/bans/{ban}/remove", data={"csrf": token}, allow_redirects=False)
        self.assertEqual(response.status, 403)
        self.assertIsNone(self.db.ban(ban)["removed_at"])
        server = await (await self.client.get("/server/server-1")).text()
        self.assertNotIn("/power", server)
        self.assertNotIn("upload-links", server)
        player = await (await self.client.get(f"/player/{BUFORD}")).text()
        self.assertNotIn("Connections", player)
        self.assertIn("Kill log", player)

    async def test_bans_come_in_pages_and_can_be_searched(self):
        for n in range(60):
            self.db.add_ban(f"{n:08d}-aaaa-4bbb-8ccc-dddddddddddd", f"Player{n:02d}", "Teamkilling" if n % 2 else "Cheating", "boss")
        await self.login("boss", "boss-password")
        first = await (await self.client.get("/bans")).text()
        self.assertIn("Page 1 of 3", first)
        self.assertIn("Player59", first)
        self.assertNotIn("Player10<", first)
        last = await (await self.client.get("/bans?page=3")).text()
        self.assertIn("Player00", last)
        found = await (await self.client.get("/bans?q=player1")).text()
        self.assertIn("Player19", found)
        self.assertNotIn("Player20", found)
        self.assertNotIn("Page 1 of", found)
        cheats = await (await self.client.get("/bans?q=cheat&page=2")).text()
        self.assertIn("Page 2 of 2", cheats)
        self.assertIn("q=cheat", cheats)

    async def test_only_whoever_banned_can_reword_it(self):
        self.db.add_user("adm", auth.hash_password("adm-password"), "admin")
        mine = self.db.add_ban(BUFORD, "Buford", "tk", "adm", None)
        theirs = self.db.add_ban("11111111-2222-4333-8444-555555555555", "Other", "cheating", "boss", None)
        await self.login("adm", "adm-password")
        bans = await (await self.client.get("/bans")).text()
        self.assertIn(f"/bans/{mine}/edit", bans)
        self.assertNotIn(f"/bans/{theirs}/edit", bans)
        token = await self.csrf("/bans")
        await self.client.post(f"/bans/{mine}/edit", data={"csrf": token, "reason": "Teamkilled three times after a warning"})
        self.assertEqual(self.db.ban(mine)["reason"], "Teamkilled three times after a warning. Appeal: discord.gg/oyb")
        self.assertEqual(self.db.audit()[0]["action"], "edit ban")
        response = await self.client.post(f"/bans/{theirs}/edit", data={"csrf": token, "reason": "x"},
                                          allow_redirects=False)
        self.assertEqual(response.status, 403)
        self.assertEqual(self.db.ban(theirs)["reason"], "cheating")
        await self.client.post(f"/bans/{mine}/edit", data={"csrf": token, "reason": "  "})
        self.assertEqual(self.db.ban(mine)["reason"], "Teamkilled three times after a warning. Appeal: discord.gg/oyb")

    async def test_owners_change_any_ban_without_unbanning(self):
        ban = self.db.add_ban(BUFORD, "Buford", "tk", "someone-else", now() + 3600)
        self.fake.commands.clear()
        await self.login("boss", "boss-password")
        page = await (await self.client.get("/bans")).text()
        self.assertIn(f"/bans/{ban}/edit", page)
        self.assertIn('value="keep" selected', page)
        token = await self.csrf("/bans")
        await self.client.post(f"/bans/{ban}/edit", data={"csrf": token, "reason": "Mass TK", "duration": "0"})
        row = self.db.ban(ban)
        self.assertEqual((row["reason"], row["expires_at"], row["removed_at"]), ("Mass TK. Appeal: discord.gg/oyb", None, None))
        self.assertTrue(any(c.startswith("#ban remove") for c in self.fake.commands))
        self.assertTrue(any(c.startswith(f"#ban create {BUFORD} 0 ") for c in self.fake.commands))
        await self.client.post(f"/bans/{ban}/edit", data={"csrf": token, "reason": "Mass TK", "duration": "custom",
                                                         "amount": "2", "unit": "86400"})
        self.assertAlmostEqual(self.db.ban(ban)["expires_at"], now() + 2 * 86400, delta=5)
        await self.client.post(f"/bans/{ban}/edit", data={"csrf": token, "reason": "Mass TK again", "duration": "keep"})
        self.assertAlmostEqual(self.db.ban(ban)["expires_at"], now() + 2 * 86400, delta=5)
        self.assertEqual(self.db.ban(ban)["reason"], "Mass TK again. Appeal: discord.gg/oyb")
        await self.client.post(f"/bans/{ban}/edit", data={"csrf": token, "reason": "Not saved", "duration": "custom", "amount": "x"})
        self.assertEqual(self.db.ban(ban)["reason"], "Mass TK again. Appeal: discord.gg/oyb")

    async def test_admins_only_reword_their_own_bans(self):
        self.db.add_user("adm", auth.hash_password("adm-password"), "admin")
        mine = self.db.add_ban(BUFORD, "Buford", "tk", "adm", now() + 3600)
        await self.login("adm", "adm-password")
        token = await self.csrf("/bans")
        await self.client.post(f"/bans/{mine}/edit", data={"csrf": token, "reason": "tk x3", "duration": "0"})
        self.assertEqual((self.db.ban(mine)["reason"], bool(self.db.ban(mine)["expires_at"])), ("tk x3. Appeal: discord.gg/oyb", True))
        self.assertNotIn('value="keep"', await (await self.client.get("/bans")).text())

    async def test_public_site_on_its_own_domain(self):
        self.config.site_hosts = ["oybgaming.com"]
        home = await self.client.get("/", headers={"Host": "www.oybgaming.com"})
        html = await home.text()
        self.assertEqual(home.status, 200)
        self.assertIn("Old Young Bastards.", html)
        self.assertIn("3 playing across 1 online server", html)
        self.assertIn("Old Young <em>Bastards</em>", html)
        self.assertIn("Old and young, just playing and having a good time", html)
        self.assertNotIn("Countless battles", html)
        self.assertIn('class="button primary small bar-discord"', html)
        self.assertNotIn('aria-label="OYB Gaming home"><img', html)
        self.assertIn('href="/players"', html)
        self.assertIn('href="/servers"', html)
        self.assertIn("data-stale hidden", html)
        self.assertNotIn("No servers are listed", html)
        self.assertIn("then search <b>OYB</b>", html)
        self.assertIn('href="https://discord.gg/oyb"', html)
        self.assertNotIn("have not been supplied", html)
        font = await self.client.get("/brand/fonts/Display.ttf", headers={"Host": "oybgaming.com"})
        self.assertEqual(font.status, 200)
        self.assertNotIn("Log in", html)
        live = await (await self.client.get("/status.json", headers={"Host": "oybgaming.com"})).json()
        self.assertEqual((live["online"], live["playing"]), (1, 3))
        self.assertNotIn("name", json.dumps(live["servers"]))
        for path in ("/login", "/bans", "/website", "/drop/x", "/static/app.js", "/api/status"):
            self.assertEqual((await self.client.get(path, headers={"Host": "oybgaming.com"})).status, 404, path)
        panel = await self.client.get("/login")
        self.assertEqual(panel.headers["X-Robots-Tag"], "noindex, nofollow")
        self.assertIn("Disallow: /", await (await self.client.get("/robots.txt")).text())

    async def test_the_website_repo_copy_replaces_the_built_in_pages(self):
        self.config.site_hosts = ["oybgaming.com"]
        host = {"Host": "oybgaming.com"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "site"
            (root / "css").mkdir(parents=True)
            for name in ("index", "servers", "server", "mortar"):
                (root / f"{name}.html").write_text(f"repo {name}")
            (root / "css" / "site.css").write_text("body{}")
            (Path(tmp) / "private.txt").write_text("private")
            with unittest.mock.patch("panel.website_files.SITE", root):
                with unittest.mock.patch("panel.web.mortar_map", return_value=None):
                    self.assertEqual((await self.client.get("/mortar", headers=host)).status, 503)
                for path, body in (("/", "repo index"), ("/servers", "repo servers"), ("/servers/classic", "repo server"),
                                   ("/mortar", "repo mortar"), ("/css/site.css", "body{}")):
                    with unittest.mock.patch("panel.web.mortar_map", return_value=object()):
                        reply = await self.client.get(path, headers=host)
                    self.assertEqual((reply.status, await reply.text()), (200, body), path)
                self.assertIn("style-src 'self' 'unsafe-inline'", reply.headers["Content-Security-Policy"])
                self.assertEqual((await self.client.get("/api/v1/site", headers=host)).status, 200)
                self.assertIn("Old Young", await (await self.client.get("/players", headers=host)).text())
                for path in ("/login", "/bans", "/%2e%2e/private.txt", "/..%2fprivate.txt", "/nothing"):
                    self.assertEqual((await self.client.get(path, headers=host)).status, 404, path)
                self.assertNotIn("repo", await (await self.client.get("/login")).text())
        self.assertIn("Old Young", await (await self.client.get("/", headers=host)).text())

    async def test_editing_the_website(self):
        await self.login("mod", "mod-password")
        self.assertEqual((await self.client.get("/website")).status, 403)
        await self.client.post("/logout", data={"csrf": await self.csrf()})
        await self.login("boss", "boss-password")
        token = await self.csrf("/website")
        bad = await (await self.client.post("/website", data={"csrf": token, "name": "OYB", "discord": "discord.gg"})).text()
        self.assertIn("should look like https://discord.gg/", bad)
        await self.client.post("/website", data={
            "csrf": token, "name": "OYB Gaming", "tagline": "Come play", "about": "Hi\nThere",
            "discord": "https://discord.gg/oyb123", "game_server-1": "Arma Reforger", "join_server-1": "Join via IP",
            "show_server-1": "on", "name_server-1": "OYB Main", "name_server-2": ""})
        self.config.site_hosts = ["oybgaming.com"]
        html = await (await self.client.get("/", headers={"Host": "oybgaming.com"})).text()
        self.assertIn("OYB Gaming", html)
        self.assertIn('href="https://discord.gg/oyb123"', html)
        self.assertIn("OYB Main", html)
        self.assertNotIn("Server 2", html)
        servers = await (await self.client.get("/servers", headers={"Host": "oybgaming.com"})).text()
        self.assertIn("Join via IP", servers)
        await self.client.post("/website", data={
            "csrf": token, "name": "OYB Gaming", "about": "Hi", "name_server-1": "OYB Main"})
        empty = await (await self.client.get("/", headers={"Host": "oybgaming.com"})).text()
        self.assertIn("No servers are listed right now", empty)
        self.assertNotIn('href="#servers"', empty)
        self.assertIn("No servers are listed right now", await (await self.client.get(
            "/servers", headers={"Host": "oybgaming.com"})).text())
        preview = await (await self.client.get("/website/preview")).text()
        self.assertIn("Preview of the public site", preview)

    async def test_the_website_follows_amp_instances(self):
        self.config.site_hosts = ["oybgaming.com"]
        host = {"Host": "oybgaming.com"}
        self.config.oyb_data = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.config.oyb_data)

        def bot_sees(*servers):
            Path(self.config.oyb_data, "panel_bridge.json").write_text(json.dumps({"servers": [
                {"id": i, "label": label, "log_dir": f"/amp/instances/{inst}/a/b/c/logs"} for i, label, inst in servers]}))

        def amp_has(*names):
            self.manager.states.clear()
            for name in names:
                self.manager.states[name.lower()] = ServerState(ServerConfig(
                    id=name.lower(), name=f"AMP {name}", amp_instance=name))

        async def on_site():
            servers = (await (await self.client.get("/api/v1/servers", headers=host)).json())["servers"]
            return {s["id"]: s["name"] for s in servers}

        await self.login("boss", "boss-password")
        token = await self.csrf("/website")
        was = dict(self.manager.states)
        try:
            # settings saved for the old fixed list don't get in the way of what AMP has now
            self.db.publish_discord_doc("site", json.dumps({"servers": {"server-1": {"show": True, "name": "Old one"}}}), "boss")
            amp_has("Classic01", "Ever01")
            bot_sees(("server-1", "Classic", "Classic01"), ("server-3", "3x", "Ever01"))
            self.assertEqual(await on_site(), {"server-1": "Classic", "server-3": "3x"})
            page = await (await self.client.get("/website")).text()
            self.assertIn("isn't in AMP any more", page)
            self.assertIn("AMP Ever01 (Ever01)", page)

            form = {"csrf": token, "name": "OYB", "show_server-1": "on", "name_server-1": "Old one",
                    "follows_server-1": "Ever01", "show_classic01": "on", "name_classic01": "",
                    "follows_classic01": "Classic01", "show_ever01": "on", "name_ever01": "", "follows_ever01": "Ever01"}
            await self.client.post("/website", data=form)
            self.assertEqual(await on_site(), {"server-1": "Classic", "server-3": "Old one"})

            amp_has("Classic01", "Ever02")          # remade under a new name: the old link goes, the new one shows
            self.assertEqual(await on_site(), {"server-1": "Classic", "ever02": "AMP Ever02"})
            amp_has("Classic01", "Ever01")          # remade under the same name: linked again by itself
            self.assertEqual(await on_site(), {"server-1": "Classic", "server-3": "Old one"})
            self.assertEqual((await self.client.get("/api/v1/servers/server-3/history", headers=host)).status, 200)

            same = await (await self.client.post("/website", data={
                "csrf": token, "name": "OYB", "name_server-1": "a", "follows_server-1": "Classic01",
                "name_classic01": "b", "follows_classic01": "Ever01"})).text()
            self.assertNotIn("same AMP instance", same)
            amp_has("Classic01")
            await self.client.post("/website", data={"csrf": token, "name": "OYB", "show_classic01": "on"})
            self.assertNotIn("Ever01", json.dumps(await on_site()))
        finally:
            self.manager.states.clear()
            self.manager.states.update(was)

    async def test_pages_need_a_login(self):
        response = await self.client.get("/bans", allow_redirects=False)
        self.assertEqual(response.status, 302)
        self.assertEqual(response.headers["Location"], "/login")
        self.assertEqual((await self.client.get("/cards.part")).status, 401)

    async def test_wrong_password_is_logged(self):
        response = await self.login("boss", "nope")
        self.assertIn("Wrong username or password", await response.text())
        self.assertEqual(self.db.audit()[0]["action"], "login failed")

    async def test_dashboard_cards_show_numbers_and_open_the_servers_own_page(self):
        await self.login("boss", "boss-password")
        html = await (await self.client.get("/")).text()
        self.assertNotIn("ctl-power", html)
        self.assertNotIn("dash-panel", html)
        self.assertIn('href="/server/server-1"', html)
        for label in ("Players", "Map", "FPS"):
            self.assertIn(f"<small>{label}</small>", html)
        old = await self.client.get("/?server=server-1", allow_redirects=False)
        self.assertEqual((old.status, old.headers["Location"]), (302, "/server/server-1"))
        self.assertIn('class="ctl-power"', await (await self.client.get("/server/server-1")).text())

    async def test_dashboard_shows_live_server(self):
        await self.login("boss", "boss-password")
        html = await (await self.client.get("/")).text()
        self.assertIn("Online", html)
        self.assertIn("Not set up", html)
        html = await (await self.client.get("/server/server-1")).text()
        self.assertIn("Sgt Havoc", html)
        self.assertEqual((await self.client.get("/")).headers["X-Frame-Options"], "DENY")

    async def test_post_without_csrf_is_refused(self):
        await self.login("boss", "boss-password")
        response = await self.client.post("/server/server-1/kick", data={"player": "0"})
        self.assertEqual(response.status, 403)
        self.assertNotIn("#kick 0", self.fake.commands)

    async def test_mortar_page_is_for_owners_and_uses_the_command_engine(self):
        from bot.mortar.solution import profiles, solution
        await self.login("mod", "mod-password")
        self.assertEqual((await self.client.get("/mortar")).status, 403)
        self.assertNotIn('href="/settings"', await (await self.client.get("/")).text())
        self.assertEqual((await self.client.get("/settings")).status, 403)
        await self.client.post("/logout", data={"csrf": await self.csrf()})
        await self.login("boss", "boss-password")
        self.assertIn('href="/settings"', await (await self.client.get("/")).text())
        self.assertIn('href="/mortar"', await (await self.client.get("/settings")).text())
        tube = next(k for k in profiles() if k.startswith("m252:"))
        page = await (await self.client.get("/mortar", params={"tube": tube, "gun": "0428 1183", "target": "0548 1183"})).text()
        best, _ = solution(profiles()[tube], 1200)
        self.assertIn("<b>1600</b><span>Azimuth, mils", page)
        self.assertIn(f"<b>{round(best.elevation)}</b><span>Elevation, mils", page)
        far = await (await self.client.get("/mortar", params={"tube": tube, "gun": "0000 0000", "target": "0990 0990"})).text()
        self.assertIn("OUT OF RANGE", far)
        bad = await (await self.client.get("/mortar", params={"tube": tube, "gun": "12", "target": "0440 1183"})).text()
        self.assertIn("A grid is 4, 6, 8 or 10 digits", bad)

    async def test_kick_is_audited(self):
        await self.login("mod", "mod-password")
        token = await self.csrf()
        await self.client.post("/server/server-1/kick", data={"csrf": token, "player": "0", "name": "Sgt Havoc"})
        self.assertIn("#kick 0", self.fake.commands)
        entry = self.db.audit()[0]
        self.assertEqual((entry["username"], entry["action"], entry["target"]), ("mod", "kick", "Sgt Havoc"))
        await self.client.post("/server/server-1/kick", data={"csrf": token, "player": "0", "name": "Sgt Havoc",
                                                              "reason": "Teamkilling: warning"})
        self.assertEqual(self.db.audit()[0]["detail"], "Teamkilling: warning. Appeal: discord.gg/oyb")
        page = await (await self.client.get("/server/server-1")).text()
        self.assertIn("<option>Toxic chat or VON: warning. Appeal: discord.gg/oyb</option>", page)

    async def test_moderator_cannot_ban(self):
        await self.login("mod", "mod-password")
        token = await self.csrf()
        response = await self.client.post("/bans", data={"csrf": token, "identity": HAVOC, "reason": "x", "duration": "0"})
        self.assertEqual(response.status, 403)
        self.assertNotIn("Bot data", await (await self.client.get("/")).text())

    async def test_ban_and_unban_hit_the_server(self):
        await self.login("boss", "boss-password")
        token = await self.csrf("/bans")
        html = await (await self.client.post("/bans", data={
            "csrf": token, "identity": HAVOC.upper(), "name": "Sgt Havoc", "reason": "team killing", "duration": "86400"})).text()
        self.assertIn("Banned 1 account: Sgt Havoc (server-1: done", html)
        self.assertEqual(self.fake.bans[HAVOC], "team killing. Appeal: discord.gg/oyb")
        self.assertEqual(sum(c.startswith("#ban create") for c in self.fake.commands), 1)
        ban = self.db.active_ban(HAVOC)
        await self.client.post(f"/bans/{ban['id']}/remove", data={"csrf": token})
        self.assertNotIn(HAVOC, self.fake.bans)
        self.assertEqual([r["action"] for r in self.db.audit(limit=2)], ["unban", "ban"])

    async def test_first_login_tour_for_everyone_shaped_by_role(self):
        await self.login("mod", "mod-password")
        home = await (await self.client.get("/")).text()
        self.assertIn('id="tour"', home)
        self.assertIn("/static/tour.js", home)
        self.assertIn('data-chapters="Home,Live,Players,Watch"', home)
        self.assertIn("Bans go to an admin", home)
        self.assertIn('data-next="/live/server-1?tour=1"', home)
        token = await self.csrf("/")
        refused = await self.client.post("/tour/done")
        self.assertEqual(refused.status, 403)
        done = await self.client.post("/tour/done", headers={"X-CSRF": token})
        self.assertEqual(done.status, 204)
        self.assertNotIn('id="tour"', await (await self.client.get("/")).text())
        self.assertIn('id="tour"', await (await self.client.get("/?tour=1")).text())
        live = await (await self.client.get("/live/server-1?tour=1")).text()
        self.assertIn('data-next="/players?tour=1"', live)
        self.assertIn('data-next="/bans?tour=1"', await (await self.client.get("/players?tour=1")).text())
        bans = await (await self.client.get("/bans?tour=1")).text()
        self.assertIn('data-next="/alerts?tour=1"', bans)
        self.assertIn("Banning is for admins", bans)
        self.assertIn("data-final", await (await self.client.get("/alerts?tour=1")).text())
        self.assertNotIn('id="tour"', await (await self.client.get("/players")).text())
        await self.client.post("/logout", data={"csrf": token})

        self.db.write("UPDATE users SET toured = 3 WHERE username = 'boss'")      # took the old tour
        await self.login("boss", "boss-password")
        home = await (await self.client.get("/")).text()
        self.assertIn('data-chapters="Home,Live,Players,Bans,Watch,', home)
        self.assertIn(',Admin"', home)
        self.assertIn("You run the place", home)
        bans = await (await self.client.get("/bans?tour=1")).text()
        self.assertIn("1. Who", bans)
        self.assertIn("<b>Unban</b> lifts it", bans)
        self.assertNotIn("data-final", await (await self.client.get("/alerts?tour=1")).text())
        settings = await (await self.client.get("/settings?tour=1")).text()
        self.assertIn('data-next="/users?tour=1"', settings)
        self.assertIn("audit log", settings)
        users = await (await self.client.get("/users?tour=1")).text()
        self.assertIn("data-final", users)
        self.assertIn("Edit access", users)

    async def test_welcome_and_guide(self):
        await self.login("mod", "mod-password")
        html = await (await self.client.get("/")).text()
        self.assertIn('<span class="name">mod</span>', html)
        self.assertIn('<span class="role">moderator</span>', html)
        self.assertIn('href="/guide"', html)
        guide = await (await self.client.get("/guide")).text()
        self.assertIn("Welcome to OYB Control", guide)
        self.assertIn('href="/guide/cheaters"', guide)
        self.assertNotIn('href="/guide/admins"', guide)
        for slug in ("getting-started", "dashboard", "servers", "live-feed", "cheaters", "players", "kicking", "banning",
                     "history", "health", "discord"):
            response = await self.client.get(f"/guide/{slug}")
            self.assertEqual(response.status, 200, slug)
            page = await response.text()
            for image in re.findall(r'src="/static/guide/([\w-]+)\.jpg', page):
                self.assertTrue(Path("panel/static/guide", image + ".jpg").is_file(), image)
            for image in re.findall(r'srcset="/static/guide/phone/([\w-]+)\.jpg', page):
                self.assertTrue(Path("panel/static/guide/phone", image + ".jpg").is_file(), image)
        self.assertIn('srcset="/static/guide/phone/dashboard.jpg', await (await self.client.get("/guide/dashboard")).text())
        self.assertEqual((await self.client.get("/guide/data")).status, 404)
        self.assertEqual((await self.client.get("/guide/settings")).status, 404)
        self.assertIn("Banning needs an admin", await (await self.client.get("/guide/banning")).text())
        self.assertEqual((await self.client.get("/guide/admins")).status, 404)
        self.assertEqual((await self.client.get("/guide/nope")).status, 404)

    async def test_owner_guide_pages(self):
        await self.login("boss", "boss-password")
        self.assertIn('<span class="role">senior admin</span>', await (await self.client.get("/")).text())
        for slug in ("data", "settings", "discord-messages", "admins"):
            self.assertEqual((await self.client.get(f"/guide/{slug}")).status, 200)
        banning = await (await self.client.get("/guide/banning")).text()
        self.assertNotIn("Banning needs an admin", banning)
        self.assertIn("Next →", banning)

    async def test_discord_pages_are_owner_only(self):
        await self.login("mod", "mod-password")
        self.assertNotIn('href="/discord"', await (await self.client.get("/")).text())
        self.assertEqual((await self.client.get("/discord/welcome")).status, 403)

    async def test_welcome_draft_then_publish(self):
        await self.login("boss", "boss-password")
        page = await (await self.client.get("/discord/welcome")).text()
        self.assertIn("Not published", page)
        self.assertIn("Link your Reforger account", page)
        token = await self.csrf("/discord/welcome")
        doc = welcome_doc.default_welcome()
        doc["title"] = "Welcome to OYB"
        doc["buttons"].append({"type": "role", "label": "Events", "role_name": "Event pings", "line": 3})
        saved = await (await self.client.post("/discord/welcome", data={
            "csrf": token, "action": "save", "doc": json.dumps(doc)})).text()
        self.assertIn("Draft saved", saved)
        self.assertIn("Unpublished changes", saved)
        self.assertIsNone(self.db.discord_doc("welcome")["published"])
        await self.client.post("/discord/welcome", data={"csrf": token, "action": "publish", "doc": json.dumps(doc)})
        row = self.db.discord_doc("welcome")
        self.assertEqual((json.loads(row["published"])["title"], row["version"], row["draft"]), ("Welcome to OYB", 1, None))
        self.assertEqual(self.db.audit()[0]["action"], "publish welcome")
        self.assertIn("The bot hasn't reported in", await (await self.client.get("/discord/welcome")).text())

    async def test_welcome_problems_keep_a_draft_but_do_not_publish(self):
        await self.login("boss", "boss-password")
        token = await self.csrf("/discord/welcome")
        doc = welcome_doc.default_welcome()
        doc["buttons"].append({"type": "url", "label": "Rules", "url": "nope"})
        page = await (await self.client.post("/discord/welcome", data={
            "csrf": token, "action": "publish", "doc": json.dumps(doc)})).text()
        self.assertIn("needs a web address starting with https://", page)
        row = self.db.discord_doc("welcome")
        self.assertIsNone(row["published"])
        self.assertIsNotNone(row["draft"])
        await self.client.post("/discord/welcome", data={"csrf": token, "action": "discard"})
        self.assertIsNone(self.db.discord_doc("welcome")["draft"])

    async def test_bot_data_page_says_what_the_files_hold(self):
        from panel.oyb_stats import OybStats
        with tempfile.TemporaryDirectory() as data:
            db = sqlite3.connect(Path(data, "playtime.sqlite3"))
            db.execute("CREATE TABLE totals (identity TEXT, server TEXT, seconds INTEGER, name TEXT)")
            db.execute("INSERT INTO totals VALUES ('abc', 's1', 3600, 'Bob')")
            db.commit()
            db.close()
            Path(data, "account_links.sqlite3").write_bytes(b"not a database at all" * 100)
            report = OybStats(data).health("abc")
        playtime, links = report["files"]
        self.assertEqual((playtime["check"], playtime["tables"]), ("ok", [("totals", 1)]))
        self.assertIn("not a database", links["error"])
        self.assertIn("'Bob'", report["player"]["SELECT server, seconds, name FROM totals WHERE identity = ?"])
        await self.login("boss", "boss-password")
        page = await (await self.client.get("/bot/data")).text()
        self.assertIn("playtime.sqlite3", page)
        await self.client.post("/logout", data={"csrf": await self.csrf("/")})
        await self.login("mod", "mod-password")
        self.assertEqual((await self.client.get("/bot/data", allow_redirects=False)).status, 403)

    async def test_ip_lookup_page(self):
        from tests.test_whois import ARIN
        from panel import whois
        self.db.add_connections("server-1", [{"identity": HAVOC, "ip": "99.102.29.3", "guid": "", "name": "Havoc", "at": now()}], {})
        await self.login("boss", "boss-password")
        home = await (await self.client.get("/")).text()
        self.assertIn('</svg>Admin</a>', home)
        self.assertNotIn('href="/ip-lookup"', home)
        data = await (await self.client.get("/data")).text()
        self.assertIn('<a href="/data" class="on" aria-current="page">Data</a>', data)
        self.assertIn('href="/ip-lookup"', data)
        self.assertIn('href="/bot/data"', data)
        with unittest.mock.patch("panel.whois.lookup", new=unittest.mock.AsyncMock(return_value={**whois.read(ARIN), "reverse": "x.att.net"})):
            page = await (await self.client.get("/ip-lookup?ip=99.102.29.3")).text()
        self.assertIn("AT&amp;T Corp.", page)
        self.assertIn("99.96.0.0/11", page)
        self.assertIn("x.att.net", page)
        self.assertIn(f'href="/player/{HAVOC}"', page)
        self.assertEqual(self.db.audit()[0]["action"], "ip lookup")
        self.assertIn("isn't an IP address", await (await self.client.get("/ip-lookup?ip=nope")).text())
        await self.client.post("/logout", data={"csrf": await self.csrf("/")})
        await self.login("mod", "mod-password")
        self.assertEqual((await self.client.get("/ip-lookup?ip=99.102.29.3", allow_redirects=False)).status, 403)
        self.assertNotIn('href="/data"', await (await self.client.get("/")).text())
        self.assertEqual((await self.client.get("/data", allow_redirects=False)).status, 403)

    async def test_bot_report_shows_on_the_page(self):
        await self.login("boss", "boss-password")
        token = await self.csrf("/discord/welcome")
        await self.client.post("/discord/welcome", data={
            "csrf": token, "action": "publish", "doc": json.dumps(welcome_doc.default_welcome())})
        with tempfile.TemporaryDirectory() as data:
            self.config.oyb_data = data
            Path(data, "panel_bridge.json").write_text(json.dumps({
                "updated": now(), "roles": [{"id": "5", "name": "Events", "colour": "#fff", "problem": None}],
                "channels": [], "welcome": {"version": 1, "at": now(), "problems": ["The Events button: nope"]}}))
            page = await (await self.client.get("/discord/welcome")).text()
        self.assertIn("The bot put it up", page)
        self.assertIn("The Events button: nope", page)
        self.assertIn('"name": "Events"', page)

    async def test_server_names(self):
        await self.login("boss", "boss-password")
        with tempfile.TemporaryDirectory() as data:
            self.config.oyb_data = data
            Path(data, "panel_bridge.json").write_text(json.dumps({"updated": now(), "roles": [], "channels": [],
                "servers": [{"id": "server-1", "default": "Classic", "label": "Classic", "enabled": True},
                            {"id": "server-3", "default": "Arland", "label": "Arland", "enabled": True}]}))
            page = await (await self.client.get("/discord/names")).text()
            self.assertIn('placeholder="Arland"', page)
            token = await self.csrf("/discord/names")
            clash = await (await self.client.post("/discord/names", data={"csrf": token, "action": "publish",
                "doc": json.dumps({"names": {"server-3": "Classic"}})})).text()
            self.assertIn("server-1 and server-3 would both be called Classic", clash)
            await self.client.post("/discord/names", data={"csrf": token, "action": "publish",
                "doc": json.dumps({"names": {"server-3": "Classic #2"}})})
        self.assertEqual(json.loads(self.db.discord_doc("names")["published"]), {"names": {"server-3": "Classic #2"}, "hidden": [], "logs": {}})

    async def test_server_info(self):
        await self.login("boss", "boss-password")
        with tempfile.TemporaryDirectory() as data:
            self.config.oyb_data = data
            Path(data, "panel_bridge.json").write_text(json.dumps({"updated": now(), "roles": [], "channels": [],
                "servers": [{"id": "server-1", "default": "Classic", "label": "Classic", "enabled": True,
                             "settings": "Everon, vanilla"}],
                "card": {"title": "OYB Servers", "intro": "Live status", "rules_title": "Rules", "rules": "• Be nice"}}))
            page = await (await self.client.get("/discord/serverinfo")).text()
        self.assertIn("Everon, vanilla</textarea>", page)
        self.assertIn("• Be nice</textarea>", page)
        token = await self.csrf("/discord/serverinfo")
        await self.client.post("/discord/serverinfo", data={"csrf": token, "action": "publish",
            "doc": json.dumps({"rules": "• No teamkilling", "settings": {"server-1": "Everon, 128 players"}})})
        doc = json.loads(self.db.discord_doc("serverinfo")["published"])
        self.assertEqual((doc["rules"], doc["settings"], doc["intro"]), ("• No teamkilling", {"server-1": "Everon, 128 players"}, ""))

    async def test_ban_messages_start_from_the_bots_settings(self):
        await self.login("boss", "boss-password")
        with tempfile.TemporaryDirectory() as data:
            self.config.oyb_data = data
            Path(data, "panel_bridge.json").write_text(json.dumps({"updated": now(), "roles": [],
                "channels": [{"id": "55", "name": "open-support-ticket", "category": "SUPPORT"}],
                "categories": [{"id": "66", "name": "SUPPORT"}, {"id": "67", "name": "OTHER"}],
                "ban_settings": {**welcome_doc.default_bans(), "appeal": "Open a ticket in <#55>",
                                 "ticket_channel": "55", "ticket_categories": ["66"]}}))
            page = await (await self.client.get("/discord/bans")).text()
        self.assertIn("Open a ticket in &lt;#55&gt;</textarea>", page)
        self.assertIn('<option value="55" selected>', page)
        self.assertIn('value="66" checked', page)
        self.assertNotIn('value="67" checked', page)
        token = await self.csrf("/discord/bans")
        page = await (await self.client.post("/discord/bans", data={"csrf": token, "action": "publish", "doc": json.dumps(
            {"dm_enabled": True, "tickets_enabled": True, "ticket_channel": None, "ticket_categories": []})})).text()
        self.assertIn("Pick the ticket panel channel or a ticket category", page)
        await self.client.post("/discord/bans", data={"csrf": token, "action": "publish", "doc": json.dumps(
            {"dm_enabled": True, "dm_text": "{account} is out {length}.", "tickets_enabled": True,
             "ticket_channel": "55", "ticket_categories": ["66"], "appeal": "Ticket in <#55>"})})
        doc = json.loads(self.db.discord_doc("bans")["published"])
        self.assertEqual((doc["ticket_channel"], doc["ticket_categories"], doc["dm_text"]), (55, [66], "{account} is out {length}."))

    async def test_posts(self):
        await self.login("boss", "boss-password")
        self.assertIn("No posts yet", await (await self.client.get("/discord/posts")).text())
        token = await self.csrf("/discord/posts")
        response = await self.client.post("/discord/posts/new", data={"csrf": token}, allow_redirects=False)
        link = response.headers["Location"]
        self.assertRegex(link, r"^/discord/posts/[0-9a-f]{8}$")
        page = await (await self.client.get(link)).text()
        self.assertIn('data-kind="post"', page)
        self.assertIn("Give or take a role", page)
        self.assertIn("Link Reforger account", page)
        self.assertNotIn("Pick a faction", page)
        doc = welcome_doc.default_post()
        doc.update(title="Event night", sections=[{"heading": "", "text": "Friday 8pm"}])
        missing = await (await self.client.post(link, data={"csrf": token, "action": "publish", "doc": json.dumps(doc)})).text()
        self.assertIn("Pick which channel to post it in.", missing)
        doc["channel_id"] = "300"
        await self.client.post(link, data={"csrf": token, "action": "publish", "doc": json.dumps(doc)})
        key = "post:" + link.rsplit("/", 1)[1]
        self.assertEqual(json.loads(self.db.discord_doc(key)["published"])["title"], "Event night")
        listing = await (await self.client.get("/discord/posts")).text()
        self.assertIn("Event night", listing)
        self.assertIn("Live", listing)
        await self.client.post(link, data={"csrf": token, "action": "delete"})
        self.assertEqual(json.loads(self.db.discord_doc(key)["published"]), {"deleted": True})
        self.assertNotIn("Event night", await (await self.client.get("/discord/posts")).text())
        big = dict(doc, channel_id="1548058675233423601",
                   buttons=[{"type": "role", "label": "Ping", "role_id": "1548058675233423699"}])
        response = await self.client.post("/discord/posts/new", data={"csrf": token}, allow_redirects=False)
        await self.client.post(response.headers["Location"], data={"csrf": token, "action": "save", "doc": json.dumps(big)})
        page = await (await self.client.get(response.headers["Location"])).text()
        # Kept as text, or the browser would round them to a different channel and role.
        self.assertIn('"channel_id": "1548058675233423601"', page)
        self.assertIn('"role_id": "1548058675233423699"', page)
        await self.client.post(response.headers["Location"], data={"csrf": token, "action": "delete"})
        self.assertIsNone(self.db.discord_doc("post:" + response.headers["Location"].rsplit("/", 1)[1]))
        self.assertEqual((await self.client.get("/discord/posts/nothere1")).status, 404)
        self.assertEqual((await self.client.get("/discord/post")).status, 404)

    async def test_only_the_panel_owners_make_or_change_managers(self):
        self.assertTrue(auth.allows("manager", set(), "unban"))
        self.assertFalse(auth.allows("manager", {"-unban"}, "unban"))      # a manager's access can be trimmed
        self.assertTrue(auth.allows("owner", {"-unban"}, "unban"))         # a senior admin's can't
        for role in auth.ROLES:
            self.assertFalse(auth.allows(role, set(), "console"))         # only ever ticked per person
            self.assertFalse(auth.allows(role, set(), "delete_servers"))
        self.assertTrue(auth.allows("manager", {"console"}, "console"))
        boss = self.db.user_by_name("boss")["id"]
        chief = self.db.add_user("chief", auth.hash_password("chief-password"), "manager")
        await self.login("boss", "boss-password")
        token = await self.csrf("/users")
        self.assertNotIn('<option value="manager"', await (await self.client.get("/users")).text())
        response = await self.client.post(f"/users/{boss}", data={"csrf": token, "action": "role", "role": "manager"})
        self.assertEqual(response.status, 400)
        response = await self.client.post(f"/users/{chief}", data={"csrf": token, "action": "disable"})
        self.assertEqual(response.status, 403)
        self.assertEqual((await self.client.get(f"/users/{chief}/access")).status, 403)
        self.assertEqual(self.db.user(chief)["role"], "manager")
        self.assertEqual(self.db.owner_count(), 2)

        # A panel owner ticks the box console on for that manager.
        self.db.add_user("Gazlagom", auth.hash_password("gaz-password-1"), "owner")
        await self.login("Gazlagom", "gaz-password-1")
        token = await self.csrf("/users")
        page = await (await self.client.get(f"/users/{chief}/access")).text()
        self.assertIn("Box console", page)
        ticked = [g for g, _ in auth.GRANTS if auth.can("manager", g)] + ["console"]
        await self.client.post(f"/users/{chief}", data=[("csrf", token), ("action", "grants")]
                               + [("grant", g) for g in ticked])
        self.assertEqual(self.db.grants(chief), {"console"})
        await self.login("chief", "chief-password")
        self.assertEqual((await self.client.get("/console")).status, 200)

    async def test_console_is_only_for_the_named_accounts(self):
        await self.login("boss", "boss-password")
        self.assertEqual((await self.client.get("/console")).status, 403)
        self.assertNotIn('href="/console"', await (await self.client.get("/data")).text())
        self.db.add_user("chief", auth.hash_password("chief-password"), "manager")
        await self.login("chief", "chief-password")
        self.assertEqual((await self.client.get("/console")).status, 403)        # a manager, but not named
        self.db.add_user("Gazlagom", auth.hash_password("gaz-password-1"), "moderator")
        await self.login("Gazlagom", "gaz-password-1")
        token = await self.csrf("/console")
        await self.client.post("/console", data={"csrf": token, "command": "echo hello-from-the-box; exit 3"})
        page = await (await self.client.get("/console")).text()
        self.assertIn("hello-from-the-box", page)
        self.assertIn("exit 3", page)
        self.assertEqual(self.db.one("SELECT detail FROM audit WHERE action = 'console'")[0],
                         "echo hello-from-the-box; exit 3")
        result = await console.run("sleep 5", timeout=0.3)
        self.assertTrue(result["cut"])

    async def test_bullet_drop_guide(self):
        await self.login("boss", "boss-password")
        token = await self.csrf("/discord/posts")
        self.assertIn("Post the guide", await (await self.client.get("/discord/posts")).text())
        await self.client.post("/discord/posts/guide", data={"csrf": token, "channel": ""})
        self.assertIsNone(self.db.discord_doc("post:ba11e700"))
        await self.client.post("/discord/posts/guide", data={"csrf": token, "channel": "300"})
        docs = [json.loads(self.db.discord_doc(f"post:{p}")["published"]) for p in ballistics.POST_IDS]
        self.assertEqual([d["title"] for d in docs], ["📏 Bullet drop guide", "🔫 Rifles", "🎯 Machine guns & marksman rifles",
                                                      "💥 Heavy machine guns", "🔫 Pistols", "🚀 Launchers"])
        self.assertTrue(all(d["channel_id"] == 300 for d in docs))
        self.assertIn("**5.56 M855**  ·  M16A2, M249", welcome_doc.description(docs[1]))
        self.assertTrue(all(len(welcome_doc.description(d)) <= welcome_doc.TEXT_MAX for d in docs))
        listing = await (await self.client.get("/discord/posts")).text()
        self.assertIn("Update the guide", listing)
        # Posting again edits the same messages rather than adding more.
        await self.client.post("/discord/posts/guide", data={"csrf": token, "channel": "300"})
        self.assertEqual(self.db.discord_doc("post:ba11e700")["version"], 2)

    async def test_match_alerts(self):
        await self.login("boss", "boss-password")
        with tempfile.TemporaryDirectory() as data:
            self.config.oyb_data = data
            Path(data, "panel_bridge.json").write_text(json.dumps({"updated": now(), "roles": [], "channels": [],
                "servers": [{"id": "server-1", "default": "Classic", "label": "Classic", "enabled": True},
                            {"id": "server-2", "default": "3x Everon", "label": "3x Everon", "enabled": True}]}))
            page = await (await self.client.get("/discord/matchping")).text()
        self.assertIn('data-server="server-2" data-label="3x Everon" checked', page)
        token = await self.csrf("/discord/matchping")
        await self.client.post("/discord/matchping", data={"csrf": token, "action": "publish",
            "doc": json.dumps({"title": "", "text": "Get on!", "ping": True, "off": ["server-2"]})})
        doc = json.loads(self.db.discord_doc("matchping")["published"])
        self.assertEqual((doc["off"], doc["text"], doc["ping"]), (["server-2"], "Get on!", True))

    async def test_discord_home_groups_every_page(self):
        await self.login("boss", "boss-password")
        home = await (await self.client.get("/discord")).text()
        for key in ("welcome", "greeting", "serverinfo", "factions", "matchping", "weekly", "bans",
                    "posts", "links", "channels", "names", "feedback"):
            self.assertIn(f'href="/discord/{key}"', home)
        # Staff alerts moved to Players → Rules, beside the Sus checks.
        self.assertNotIn('href="/discord/staffalerts"', home)
        rules = await (await self.client.get("/discord/staffalerts")).text()
        self.assertIn('<a href="/discord/staffalerts" class="on" aria-current="page">Rules</a>', rules)
        self.assertIn('href="/sus-settings"', rules)
        self.assertIn("What new members see", home)
        self.assertIn("Bot&#39;s default", home)

    async def test_automatic_bans_to_check_on_the_bans_page(self):
        await self.login("boss", "boss-password")
        ban = self.db.add_ban(HAVOC, "Sgt Havoc", "Teamkilling (automatic ban)", "Automatic")
        token = await self.csrf("/bans")
        page = await (await self.client.get("/bans")).text()
        self.assertIn("Automatic bans to check", page)
        self.assertIn(f'action="/bans/{ban}/keep"', page)
        await self.client.post(f"/bans/{ban}/keep", data={"csrf": token})
        self.assertNotIn("Automatic bans to check", await (await self.client.get("/bans")).text())
        self.assertEqual(self.db.audit()[0]["action"], "kept automatic ban")

    async def test_menu_and_alerts_page(self):
        await self.login("boss", "boss-password")
        self.db.add_staff_alert("server-1", now(), "Base griefing on Server 1", "**Rook** nearby.")
        self.db.add_staff_alert("server-1", now(), "Mass teamkill on Server 1", "**Buford** teamkilled 3.")
        home = await (await self.client.get("/")).text()
        side = home.split('<nav class="bar-nav" aria-label="Menu">')[1].split("</nav>")[0]
        self.assertEqual([label for label in ("Home", "Live", "Players", "Watch", "Servers", "Discord", "Admin", "Bans", "Settings")
                          if f"</svg>{label}</a>" in side], ["Home", "Live", "Players", "Watch", "Discord", "Admin"])
        live = await self.client.get("/live", allow_redirects=False)
        self.assertEqual(live.status, 302)
        self.assertTrue(live.headers["Location"].startswith("/live/"))
        page = await (await self.client.get("/alerts")).text()
        self.assertIn('<a href="/alerts" class="on" aria-current="page">Alerts</a>', page)
        self.assertIn("Rook nearby.", page)
        self.assertIn("Buford teamkilled 3.", page)
        exploits = await (await self.client.get("/alerts?show=exploits")).text()
        self.assertIn("Rook nearby.", exploits)
        self.assertNotIn("Buford teamkilled 3.", exploits)
        server = await (await self.client.get("/server/server-1")).text()
        self.assertIn('data-tab="game"', server)

    async def test_sus_settings_page(self):
        await self.login("boss", "boss-password")
        page = await (await self.client.get("/sus-settings")).text()
        self.assertIn('name="teamkills" type="number" inputmode="numeric" value="5"', page)
        self.assertIn('name="headshot_share" type="number" inputmode="numeric" value="75"', page)
        token = await self.csrf("/sus-settings")
        form = {k: str(round(v * 100) if k == "headshot_share" else v) for k, v in self.manager.sus_settings().items()
                if k in SUS_LIMITS}
        await self.client.post("/sus-settings", data={**form, "csrf": token, "teamkills": "8", "headshot_share": "80"})
        self.assertEqual(json.loads(self.db.discord_doc("sus")["published"]), {"teamkills": 8, "headshot_share": 0.8})
        self.assertEqual(self.manager.sus_settings()["teamkills"], 8)
        page = await (await self.client.get("/sus-settings")).text()
        self.assertIn("Default 5", page)
        bad = await (await self.client.post("/sus-settings", data={**form, "csrf": token, "teamkills": "1"})).text()
        self.assertIn("teamkills has to be between 2 and 50.", bad)
        self.assertEqual(self.manager.sus_settings()["teamkills"], 8)
        await self.client.post("/sus-settings", data={"csrf": token, "action": "reset"})
        self.assertEqual(self.manager.sus_settings()["teamkills"], 5)
        self.assertEqual(self.db.audit()[0]["action"], "changed Sus settings")
        state = self.manager.states["server-1"]
        self.db.publish_discord_doc("sus", json.dumps({"rapid_kills": 9}), "boss")
        self.manager.check(state, [])
        self.assertEqual(state.detector.s["rapid_kills"], 9)
        await self.client.post("/logout", data={"csrf": token})
        await self.login("mod", "mod-password")
        self.assertEqual((await self.client.get("/sus-settings")).status, 403)

    async def test_staff_alert_settings_page(self):
        self.db.add_staff_alert("server-1", now(), "Mass teamkill on Server 1", "**Rook** teamkilled 3 players")
        await self.login("boss", "boss-password")
        page = await (await self.client.get("/discord/staffalerts")).text()
        self.assertIn('data-kind="staffalerts"', page)
        self.assertIn("Rook teamkilled 3 players", page)
        self.assertIn('<button name="action" value="publish">Save</button>', page)
        self.assertNotIn("Save draft", page)
        self.assertNotIn(">Publish<", page)
        token = await self.csrf("/discord/staffalerts")
        await self.client.post("/discord/staffalerts", data={"csrf": token, "action": "publish",
            "doc": json.dumps({"on": True, "count": "4", "seconds": "90", "ping_role": "Admin", "mines_on": False, "mines": "8",
                               "mines_ping_role": "Ticket Manager", "tk_kick": "5", "tk_ban": "8", "tk_ban_length": "0",
                               "mines_kick": "", "mines_ban": "10", "mines_ban_length": "604800"})})
        doc = json.loads(self.db.discord_doc("staffalerts")["published"])
        self.assertEqual(doc, {"on": True, "count": 4, "seconds": 90, "ping_role": "Admin", "mines_on": False,
                               "mines": 8, "mines_ping_role": "Ticket Manager", "tk_kick": 5, "tk_ban": 8,
                               "tk_ban_length": 0, "mines_kick": 0, "mines_ban": 10, "mines_ban_length": 604800,
                               "warn_kick": 0, "warn_ban": 0, "warn_ban_length": 86400,
                               # Not sent by this form, so the stacked loadout and exploit parts keep their defaults.
                               "loadout_on": True, "loadout_scopes": 5, "loadout_morphine": 20,
                               "loadout_ping_role": "", "loadout_kick": False, "loadout_ban": False,
                               "loadout_ban_length": 86400, **welcome_doc.EXPLOIT_DEFAULTS})
        page = await (await self.client.get("/discord/staffalerts")).text()
        self.assertIn("In use now", page)
        self.assertNotIn("hasn't reported in", page.split("In use now")[0].split("dc-status")[-1])
        self.assertIn('name="tk_kick" type="number" min="2" max="100" value="5"', page)
        self.assertIn('name="tk_kick_on" checked', page)
        self.assertIn('name="tk_ban_on" checked', page)
        self.assertNotIn('name="mines_kick_on" checked', page)
        self.assertIn('name="xp_gain" type="number" min="100" max="100000" value="2500"', page)
        self.assertIn('name="evasion_on" checked', page)
        self.assertIn('name="mines_ban_on" checked', page)
        self.assertIn('<option value="0" selected>Permanent</option>', page)
        await self.client.post("/discord/staffalerts", data={"csrf": token, "action": "publish",
            "doc": json.dumps({"on": True, "count": "3", "seconds": "60", "mines": "5", "tk_kick": "6", "tk_ban": "4",
                               "mines_kick": "3"})})
        page = await (await self.client.get("/discord/staffalerts")).text()
        self.assertEqual(json.loads(self.db.discord_doc("staffalerts")["published"])["tk_ban"], 8)

    async def test_feedback_settings_page(self):
        await self.login("boss", "boss-password")
        page = await (await self.client.get("/discord/feedback")).text()
        self.assertIn('data-kind="feedback"', page)
        self.assertIn('action="/discord/feedback/channel"', page)
        token = await self.csrf("/discord/feedback")
        await self.client.post("/discord/feedback", data={"csrf": token, "action": "publish",
            "doc": json.dumps({"on": True, "thanks": "Cheers!", "done_dm": "Sorted {topic}", "ping_role": "",
                               "topics": ["Servers", "Bug"]})})
        doc = json.loads(self.db.discord_doc("feedback")["published"])
        self.assertEqual(doc, {"on": True, "thanks": "Cheers!", "done_dm": "Sorted {topic}", "ping_role": "",
                               "topics": ["Servers", "Bug"]})
        page = await (await self.client.get("/discord/feedback")).text()
        self.assertIn("Servers\nBug</textarea>", page)

    async def test_weekly_top_three_wording(self):
        await self.login("boss", "boss-password")
        page = await (await self.client.get("/discord/weekly")).text()
        self.assertIn('data-kind="weekly"', page)
        self.assertIn("WEEKLY LEADERBOARD — RESET", page)
        token = await self.csrf("/discord/weekly")
        await self.client.post("/discord/weekly", data={"csrf": token, "action": "publish",
            "doc": json.dumps({"on": True, "title": "Kings of {week}", "intro": "", "outro": "GG all"})})
        doc = json.loads(self.db.discord_doc("weekly")["published"])
        self.assertEqual(doc, {"on": True, "title": "Kings of {week}", "intro": "", "outro": "GG all"})

    async def test_channels_and_roles(self):
        await self.login("boss", "boss-password")
        with tempfile.TemporaryDirectory() as data:
            self.config.oyb_data = data
            Path(data, "panel_bridge.json").write_text(json.dumps({"updated": now(),
                "roles": [{"id": "9", "name": "OYB Member", "colour": "#fff", "problem": None}],
                "channels": [{"id": "300", "name": "start-here", "category": "WELCOME"}],
                "settings_now": {"LIVE_BOARD_CHANNEL_ID": "300", "MEMBER_ROLE_NAME": "OYB Member"}}))
            page = await (await self.client.get("/discord/channels")).text()
            self.assertIn("Now: #start-here", page)
            token = await self.csrf("/discord/channels")
            await self.client.post("/discord/channels", data={"csrf": token, "action": "publish",
                "doc": json.dumps({"channels": {"LIVE_BOARD_CHANNEL_ID": "300"}, "roles": {}})})
        self.assertEqual(json.loads(self.db.discord_doc("channels")["published"])["channels"], {"LIVE_BOARD_CHANNEL_ID": "300"})

    async def test_an_older_bots_bridge_does_not_break_the_discord_pages(self):
        await self.login("boss", "boss-password")
        self.db.publish_discord_doc("channels", json.dumps({"channels": {"STAFF_ALERT_CHANNEL_ID": "300"}}), "gaz")
        with tempfile.TemporaryDirectory() as data:
            self.config.oyb_data = data
            Path(data, "panel_bridge.json").write_text(json.dumps({"updated": now(),
                "channels": {"version": 1, "at": now(), "problems": []}}))
            for page in ("/discord", "/discord/staffalerts", "/discord/channels"):
                self.assertEqual((await self.client.get(page)).status, 200, page)

    async def test_each_page_picks_its_own_channel(self):
        await self.login("boss", "boss-password")
        with tempfile.TemporaryDirectory() as data:
            self.config.oyb_data = data
            Path(data, "panel_bridge.json").write_text(json.dumps({"updated": now(),
                "channels": [{"id": "300", "name": "servers", "category": "INFO"},
                             {"id": "301", "name": "staff", "category": "STAFF"}],
                "settings_now": {"SERVERS_CHANNEL_ID": "300"}}))
            page = await (await self.client.get("/discord/serverinfo")).text()
            self.assertIn('action="/discord/serverinfo/channel"', page)
            self.assertIn("In #servers now.", page)
            token = await self.csrf("/discord/serverinfo")
            self.db.save_discord_draft("channels", json.dumps({"channels": {}, "roles": {"MEMBER_ROLE_NAME": "X"}}), "gaz")
            await self.client.post("/discord/serverinfo/channel", data={"csrf": token, "channel": "301"})
            await self.client.post("/discord/staffalerts/channel", data={"csrf": token, "channel": "301"})
            row = self.db.discord_doc("channels")
            self.assertEqual(json.loads(row["published"])["channels"],
                             {"SERVERS_CHANNEL_ID": "301", "STAFF_ALERT_CHANNEL_ID": "301"})
            self.assertIsNotNone(row["draft"])
            # Publishing the Channels & roles page keeps what the other pages picked.
            await self.client.post("/discord/channels", data={"csrf": token, "action": "publish",
                "doc": json.dumps({"channels": {"LIVE_BOARD_CHANNEL_ID": "300"}, "roles": {}})})
            self.assertEqual(json.loads(self.db.discord_doc("channels")["published"])["channels"],
                             {"SERVERS_CHANNEL_ID": "301", "STAFF_ALERT_CHANNEL_ID": "301", "LIVE_BOARD_CHANNEL_ID": "300"})
            await self.client.post("/discord/serverinfo/channel", data={"csrf": token, "channel": ""})
            self.assertNotIn("SERVERS_CHANNEL_ID", json.loads(self.db.discord_doc("channels")["published"])["channels"])
            response = await self.client.post("/discord/names/channel", data={"csrf": token, "channel": "301"})
            self.assertEqual(response.status, 404)

    async def test_link_requests(self):
        await self.login("boss", "boss-password")
        token_a, token_b = "a" * 32, "b" * 32
        rook = "a0b1c2d3-e4f5-4a6b-8c7d-9e0f1a2b3c4d"
        with tempfile.TemporaryDirectory() as data:
            self.config.oyb_data = data
            Path(data, "panel_bridge.json").write_text(json.dumps({"updated": now(), "link_requests": {
                "pending": [{"token": token_a, "discord_id": "555000000000000001", "member": "Rookie", "identity": rook,
                             "name": "Rook", "created": now()},
                            {"token": token_b, "discord_id": "556000000000000001", "member": "Newbie", "identity": None,
                             "name": "Nobody", "created": now()}],
                "linked": [{"discord_id": "557000000000000001", "member": "Vet", "identity": rook, "name": "Vet",
                            "at": now(), "how": "auto:tracker"}]}}))
            page = await (await self.client.get("/discord/links")).text()
            self.assertIn("Rookie", page)
            self.assertIn("No game account matched that name.", page)
            self.assertIn("By itself", page)
            token = await self.csrf("/discord/links")
            await self.client.post("/discord/links", data={"csrf": token, "kind": "approve", "target": token_a})
            html = await (await self.client.post("/discord/links", data={
                "csrf": token, "kind": "link", "target": token_b, "player": "Nobody"})).text()
            self.assertIn("Pick their game account from the list first.", html)
            await self.client.post("/discord/links", data={"csrf": token, "kind": "unlink", "target": "557000000000000001",
                                                           "identity": rook})
            await self.client.post("/discord/links", data={"csrf": token, "kind": "drop", "target": "557000000000000001"})
            page = await (await self.client.get("/discord/links")).text()
        rows = [(r["kind"], r["target"], r["identity"]) for r in self.db.link_actions()]
        self.assertEqual(rows, [("unlink", "557000000000000001", rook), ("approve", token_a, None)])
        self.assertIn("Sent to the bot", page)
        self.assertIn("Waiting for the bot", page)

    async def test_link_requests_are_owner_only(self):
        await self.login("mod", "mod-password")
        response = await self.client.get("/discord/links", allow_redirects=False)
        self.assertIn(response.status, (302, 403))

    async def test_factions(self):
        await self.login("boss", "boss-password")
        page = await (await self.client.get("/discord/factions")).text()
        self.assertIn('value="#3B5B8C"', page)
        token = await self.csrf("/discord/factions")
        looks = {"US": {"name": "NATO", "colour": "#112233", "emoji": "🦅"},
                 "USSR": {"name": "nato", "colour": "#B23A32", "emoji": ""}}
        page = await (await self.client.post("/discord/factions", data={"csrf": token, "action": "publish",
            "doc": json.dumps({"factions": looks})})).text()
        self.assertIn("US and USSR are both called nato", page)
        looks["USSR"]["name"] = "Red Army"
        await self.client.post("/discord/factions", data={"csrf": token, "action": "publish",
                                                          "doc": json.dumps({"factions": looks})})
        doc = json.loads(self.db.discord_doc("factions")["published"])["factions"]
        self.assertEqual((doc["US"]["name"], doc["USSR"]["name"], doc["FIA"]["name"]), ("NATO", "Red Army", "FIA"))

    async def test_greeting(self):
        await self.login("boss", "boss-password")
        token = await self.csrf("/discord/greeting")
        page = await (await self.client.post("/discord/greeting", data={"csrf": token, "action": "publish",
            "doc": json.dumps({"enabled": True, "where": "channel", "channel_id": None, "text": "Hi {user}"})})).text()
        self.assertIn("Pick which channel the greeting goes in.", page)
        await self.client.post("/discord/greeting", data={"csrf": token, "action": "publish",
            "doc": json.dumps({"enabled": True, "where": "dm", "channel_id": None, "text": "Hi {user}"})})
        self.assertEqual(json.loads(self.db.discord_doc("greeting")["published"])["where"], "dm")

    async def test_a_ban_of_any_length(self):
        await self.login("boss", "boss-password")
        token = await self.csrf("/bans")
        await self.client.post("/bans", data={"csrf": token, "player": BUFORD, "reason": "cooling off",
                                              "duration": "custom", "amount": "45", "unit": "60"})
        ban = self.db.active_ban(BUFORD)
        self.assertAlmostEqual(ban["expires_at"] - ban["created_at"], 2700, delta=2)
        self.assertIn("45 minutes", self.db.audit()[0]["detail"])
        html = await (await self.client.post("/bans", data={"csrf": token, "player": person(9), "reason": "x",
                                                            "duration": "custom", "amount": "0", "unit": "60"})).text()
        self.assertIn("a custom one needs a number", html)
        self.assertIsNone(self.db.active_ban(person(9)))

    async def test_ban_needs_a_known_player(self):
        await self.login("boss", "boss-password")
        token = await self.csrf("/bans")
        html = await (await self.client.post("/bans", data={
            "csrf": token, "player": "Nobody", "reason": "x", "duration": "0"})).text()
        self.assertIn("Pick the player from the list", html)
        self.assertEqual(self.db.bans(), [])

    async def test_ban_by_typed_name_or_pasted_id(self):
        await self.login("boss", "boss-password")
        self.db.saw_player(GAZ, "GazLagom", "server-1")
        self.db.saw_player(BURD, "Sgt_Burd", "server-1")
        token = await self.csrf("/bans")
        await self.client.post("/bans", data={"csrf": token, "player": "gazlagom", "reason": "x", "duration": "0"})
        self.assertEqual([(b["identity"], b["name"]) for b in self.db.bans()], [(GAZ, "GazLagom")])
        await self.client.post("/bans", data={"csrf": token, "player": BURD.upper(), "reason": "x", "duration": "0"})
        self.assertEqual(self.db.active_ban(BURD)["name"], "Sgt_Burd")

    async def test_two_players_with_one_name_must_be_picked(self):
        await self.login("boss", "boss-password")
        self.db.saw_player(GAZ, "Twin", "server-1")
        self.db.saw_player(BURD, "Twin", "server-1")
        token = await self.csrf("/bans")
        html = await (await self.client.post("/bans", data={
            "csrf": token, "player": "Twin", "reason": "x", "duration": "0"})).text()
        self.assertIn("2 players have gone by Twin", html)
        await self.client.post("/bans", data={"csrf": token, "player": "Twin", "identity": BURD,
                                              "reason": "x", "duration": "0"})
        self.assertEqual([b["identity"] for b in self.db.bans()], [BURD])

    async def test_player_suggestions(self):
        await self.login("mod", "mod-password")
        self.db.saw_player(GAZ, "GazLagom", "server-1")
        self.db.saw_player(GAZ, "Gaz", "server-1")
        self.db.saw_player(BURD, "Sgt_Burd", "server-1")
        matches = await (await self.client.get("/players/search.json?q=gaz")).json()
        self.assertEqual([(m["identity"], m["name"]) for m in matches], [(GAZ, "Gaz")])
        self.assertEqual(matches[0]["aka"], ["GazLagom"])
        self.assertEqual(await (await self.client.get("/players/search.json?q=g")).json(), [])
        await self.client.post("/logout", data={"csrf": await self.csrf("/")})
        self.assertEqual((await self.client.get("/players/search.json?q=gaz")).status, 401)

    async def test_new_admin_must_change_password(self):
        await self.login("boss", "boss-password")
        token = await self.csrf("/users")
        html = await (await self.client.post("/users", data={"csrf": token, "username": "newbie", "role": "admin"})).text()
        password = re.search(r'Temporary password: <b class="mono">([^<]+)</b>', html).group(1)
        await self.client.post("/logout", data={"csrf": token})
        await self.login("newbie", password)
        response = await self.client.get("/bans", allow_redirects=False)
        self.assertEqual(response.headers["Location"], "/account")
        token = await self.csrf("/account")
        await self.client.post("/account", data={"csrf": token, "current": password, "new": "a-new-password", "confirm": "a-new-password"})
        self.assertEqual((await self.client.get("/bans", allow_redirects=False)).status, 200)

    async def test_last_owner_cannot_be_demoted(self):
        await self.login("boss", "boss-password")
        token = await self.csrf("/users")
        boss = self.db.user_by_name("boss")
        html = await (await self.client.post(f"/users/{boss['id']}", data={"csrf": token, "action": "role", "role": "admin"})).text()
        self.assertIn("at least one senior admin", html)
        self.assertEqual(self.db.user_by_name("boss")["role"], "owner")

    async def test_disabled_admin_is_logged_out(self):
        await self.login("mod", "mod-password")
        mod_cookies = self.client.session.cookie_jar.filter_cookies(self.client.make_url("/"))
        self.client.session.cookie_jar.clear()
        await self.login("boss", "boss-password")
        token = await self.csrf("/users")
        await self.client.post(f"/users/{self.db.user_by_name('mod')['id']}", data={"csrf": token, "action": "disable"})
        self.client.session.cookie_jar.clear()
        self.client.session.cookie_jar.update_cookies(mod_cookies)
        response = await self.client.get("/", allow_redirects=False)
        self.assertEqual(response.headers["Location"], "/login")

    async def test_owners_get_no_server_actions(self):
        await self.login("boss", "boss-password")
        page = await (await self.client.get("/server/server-1")).text()
        self.assertNotIn("Server actions", page)
        self.assertNotIn("Restart mission", page)
        token = await self.csrf("/server/server-1")
        response = await self.client.post("/server/server-1/power", data={"csrf": token, "action": "restart_mission"})
        self.assertIn(response.status, (404, 405))
        self.assertNotIn("#restart", self.fake.commands)

    async def test_brand_assets_need_no_login(self):
        self.assertEqual((await self.client.get("/brand/fonts/Display.ttf")).status, 200)
        self.assertEqual((await self.client.get("/static/oyb-mark.svg")).status, 200)

    async def test_player_page_shows_oyb_record(self):
        with tempfile.TemporaryDirectory() as root:
            bot_data(root)
            self.client.app[STATS_KEY].data = Path(root)
            await self.login("boss", "boss-password")
            html = await (await self.client.get(f"/player/{HAVOC}")).text()
            self.assertIn("In-game record", html)
            self.assertIn("https://discord.com/users/42", html)
            self.assertNotIn("XP", html)
            html = await (await self.client.get("/server/server-1")).text()
            self.assertIn("2h 46m", html)
            html = await (await self.client.get("/players?q=havoc")).text()
            self.assertIn("Sgt Havoc", html)

    async def test_other_account_shows_its_discord_link(self):
        with tempfile.TemporaryDirectory() as root:
            bot_data(root)
            with sqlite3.connect(Path(root, "playtime.sqlite3")) as db:
                db.execute("INSERT INTO totals VALUES ('server-1', ?, 'Sgt Havoc', 60)", (ENEMY,))
            self.client.app[STATS_KEY].data = Path(root)
            self.connect(HAVOC, "Sgt Havoc", "203.0.113.7")
            self.connect(ENEMY, "Sgt Havoc", "203.0.113.7")
            await self.login("boss", "boss-password")
            html = await (await self.client.get(f"/player/{ENEMY}")).text()
            self.assertIn("their other account", html)
            self.assertIn("https://discord.com/users/42", html)

    async def test_server_page_has_health(self):
        await self.login("boss", "boss-password")
        html = await (await self.client.get("/server/server-1")).text()
        self.assertIn("Up, last 24h", html)
        self.assertIn("online", html)

    async def test_builds_page_reads_the_newest_save(self):
        await self.login("boss", "boss-password")
        self.assertIn("No autosave read", await (await self.client.get("/server/server-1/builds")).text())
        self.db.add_save("server-1", 100, 1000, 0, {"base": {"b": {"name": "Le Moule", "x": 0.0, "z": 0.0}},
                                                    "build": {"s": {"kind": "structure", "author": HAVOC, "x": 10.0, "z": 0.0,
                                                                    "name": "E_GuardTower_S_USSR_01", "progress": 1.0, "at": 900}}})
        html = await (await self.client.get("/server/server-1/builds")).text()
        self.assertIn("Guard tower", html)
        self.assertIn("Le Moule", html)

    async def test_actions_raise_alerts(self):
        self.manager.alerts = FakeAlerts()
        await self.login("boss", "boss-password")
        token = await self.csrf("/bans")
        await self.client.post("/bans", data={"csrf": token, "identity": HAVOC, "name": "Sgt Havoc",
                                              "reason": "team killing", "duration": "3600"})
        title, _, fields = self.manager.alerts.sent[0]
        self.assertEqual((title, fields["By"], fields["Reason"]), ("Banned Sgt Havoc", "boss", "team killing. Appeal: discord.gg/oyb"))

    async def test_connections_are_for_admins(self):
        with tempfile.TemporaryDirectory() as root:
            write_log(root, "logs_2026-09-25_10-16-32", REAL_LOG.replace("198.51.100.4", "203.0.113.7"))
            events, moved = LogReader(root).scan({})
            self.db.add_connections("server-1", events, moved)
        await self.login("boss", "boss-password")
        html = await (await self.client.get(f"/player/{GAZ}")).text()
        self.assertIn("203.0.113.7", html)
        self.assertIn("Sgt_Burd", html)
        html = await (await self.client.get("/players?q=203.0.113")).text()
        self.assertIn("GazLagom", html)
        await self.client.post("/logout", data={"csrf": await self.csrf()})
        await self.login("mod", "mod-password")
        html = await (await self.client.get(f"/player/{GAZ}")).text()
        self.assertNotIn("203.0.113.7", html)
        self.assertNotIn("Connections", html)

    async def test_live_list_flags_alts(self):
        self.fake.players.append(("5", "Sgt_Burd", BURD))
        self.fake.players.append(("6", "GazLagom", GAZ))
        with tempfile.TemporaryDirectory() as root:
            write_log(root, "logs_2026-09-25_10-16-32", REAL_LOG.replace("198.51.100.4", "203.0.113.7"))
            events, moved = LogReader(root).scan({})
            self.db.add_connections("server-1", events, moved)
        self.db.add_ban(BURD, "Sgt_Burd", "cheating", "boss")
        await self.manager.refresh_players(self.manager.state("server-1"))
        await self.login("boss", "boss-password")
        html = await (await self.client.get("/server/server-1/players.part")).text()
        self.assertIn("Banned alt", html)
        self.assertIn("1 alt", html)

    def connect(self, identity, name, ip, at=None):
        self.db.add_connections("server-1", [{"identity": identity, "name": name, "ip": ip, "guid": "",
                                              "at": at or now()}], {})

    async def test_a_new_account_on_a_banned_ip_is_only_flagged(self):
        self.connect(HAVOC, "Sgt Havoc", "203.0.113.7")
        await self.login("boss", "boss-password")
        token = await self.csrf("/bans")
        html = await (await self.client.post("/bans", data={"csrf": token, "identity": HAVOC, "name": "Sgt Havoc",
                                                             "reason": "cheating", "duration": "0", "ip": "1"})).text()
        self.assertIn("IP banned 1 address", html)
        rook = SAMPLE_PLAYERS[1]
        self.connect(rook[2], rook[1], "203.0.113.7")
        state = self.manager.state("server-1")
        await self.manager.refresh_players(state)
        await self.manager.enforce_ip_bans(state)
        self.assertNotIn(f"#kick {rook[0]}", self.fake.commands)
        self.assertIsNone(self.db.active_ban(rook[2]))
        entry = self.db.audit()[0]
        self.assertEqual((entry["username"], entry["action"], entry["target"]), ("panel", "same IP as banned", "Pte Rook"))
        alerts = len(self.db.audit())
        await self.manager.enforce_ip_bans(state)
        self.assertEqual(len(self.db.audit()), alerts)

    async def test_a_join_from_a_banned_ip_is_flagged_as_the_log_is_read(self):
        ban = self.db.add_ban(HAVOC, "Sgt Havoc", "cheating", "boss")
        self.db.add_ip_bans(ban, ["203.0.113.7"])
        rook = SAMPLE_PLAYERS[1]
        join = {"kind": "identity", "identity": rook[2], "name": rook[1], "ip": "203.0.113.7", "guid": "", "at": now()}

        class Reader:
            def __init__(self, event):
                self.event = event

            def scan(self, positions):
                return [self.event], {"console.log": 10}

        state = self.manager.state("server-1")
        await self.manager.read_logs(state, Reader(join))
        self.assertIsNone(self.db.active_ban(rook[2]))
        self.assertNotIn(rook[2], self.fake.bans)
        entry = self.db.audit()[0]
        self.assertEqual((entry["username"], entry["action"], entry["target"]), ("panel", "same IP as banned", "Pte Rook"))

    async def test_a_ban_the_game_refuses_is_not_counted_as_sent_or_retried_every_poll(self):
        original = self.fake.reply
        self.fake.reply = lambda text: "Failed: invalid identity" if text.startswith("#ban create") else original(text)
        ban = self.db.add_ban(HAVOC, "Sgt Havoc", "cheating", "boss")
        state = self.manager.state("server-1")
        results = await self.manager.push_ban(self.db.ban(ban))
        self.assertIn("refused by the game: Failed: invalid identity", results["server-1"])
        self.assertNotIn("server-1", self.db.synced(ban))
        self.assertEqual(self.db.audit()[0]["action"], "ban refused by the game")
        sends = sum(1 for c in self.fake.commands if c.startswith("#ban create"))
        await self.manager.sync_bans(state)
        await self.manager.sync_bans(state)
        self.assertEqual(sum(1 for c in self.fake.commands if c.startswith("#ban create")), sends)
        self.fake.reply = original
        self.manager._refused_at.clear()
        await self.manager.sync_bans(state)
        self.assertIn("server-1", self.db.synced(ban))

    async def test_no_ip_kick_after_unban_or_for_old_addresses(self):
        rook = SAMPLE_PLAYERS[1]
        ban = self.db.add_ban(HAVOC, "Sgt Havoc", "cheating", "boss")
        self.db.add_ip_bans(ban, ["203.0.113.7"])
        self.connect(rook[2], rook[1], "203.0.113.7", at=now() - 2 * 86400)
        state = self.manager.state("server-1")
        await self.manager.refresh_players(state)
        await self.manager.enforce_ip_bans(state)
        self.assertNotIn(f"#kick {rook[0]}", self.fake.commands)
        self.connect(rook[2], rook[1], "203.0.113.7")
        self.db.remove_ban(ban, "boss")
        await self.manager.enforce_ip_bans(state)
        self.assertNotIn(f"#kick {rook[0]}", self.fake.commands)

    async def test_ip_ban_takes_every_account_on_the_ip(self):
        rook, fennel = SAMPLE_PLAYERS[1], SAMPLE_PLAYERS[2]
        self.connect(HAVOC, "Sgt Havoc", "203.0.113.7")
        self.connect(rook[2], rook[1], "203.0.113.7")
        self.connect(fennel[2], fennel[1], "198.51.100.9")
        await self.login("boss", "boss-password")
        token = await self.csrf("/bans")
        html = await (await self.client.post("/bans", data={"csrf": token, "identity": HAVOC, "name": "Sgt Havoc",
                                                             "reason": "cheating", "duration": "86400", "ip": "1"})).text()
        self.assertIn("Banned 2 accounts", html)
        self.assertTrue(self.db.active_ban(rook[2]))
        self.assertIsNone(self.db.active_ban(fennel[2]))
        self.assertEqual(self.db.active_ban(rook[2])["expires_at"], self.db.active_ban(HAVOC)["expires_at"])
        self.assertIn(f"#kick {rook[0]}", self.fake.commands)

    async def test_every_ban_is_an_ip_ban(self):
        self.connect(HAVOC, "Sgt Havoc", "203.0.113.7")
        await self.login("boss", "boss-password")
        token = await self.csrf("/bans")
        await self.client.post("/bans", data={"csrf": token, "identity": HAVOC, "reason": "x", "duration": "0"})
        self.assertEqual(self.db.banned_ips(), {"203.0.113.7"})

    async def test_senior_admins_can_ban_the_account_alone(self):
        self.connect(HAVOC, "Sgt Havoc", "203.0.113.7")
        await self.login("boss", "boss-password")
        token = await self.csrf("/bans")
        self.assertIn('name="account_only"', await (await self.client.get("/bans")).text())
        await self.client.post("/bans", data={"csrf": token, "identity": HAVOC, "reason": "x", "duration": "0",
                                              "account_only": "1"})
        self.assertTrue(self.db.active_ban(HAVOC))
        self.assertEqual(self.db.banned_ips(), set())

    async def test_an_admins_ban_is_an_ip_ban_with_no_way_out(self):
        self.connect(HAVOC, "Sgt Havoc", "203.0.113.7")
        self.db.add_user("adm", auth.hash_password("adm-password"), "admin")
        await self.login("adm", "adm-password")
        token = await self.csrf("/bans")
        self.assertNotIn('name="account_only"', await (await self.client.get("/bans")).text())
        await self.client.post("/bans", data={"csrf": token, "identity": HAVOC, "reason": "x", "duration": "0",
                                              "account_only": "1"})
        self.assertEqual(self.db.banned_ips(), {"203.0.113.7"})

    async def test_summary_strip(self):
        state = self.manager.state("server-1")
        state.fps, state.fps_at = 57.6, now()
        await self.login("boss", "boss-password")
        html = await (await self.client.get("/server/server-1/summary.part")).text()
        self.assertIn("Ping (RCON)", html)
        self.assertIn(">58<", html)
        self.assertIn(" ms<", html)
        page = await (await self.client.get("/server/server-1")).text()
        self.assertIn('data-tab-panel="health"', page)

    async def test_the_server_page_shows_base_supplies_and_game_xp_from_the_autosave(self):
        await self.login("boss", "boss-password")
        self.assertIn("for this server to read its autosaves", await (await self.client.get("/server/server-1/save.part")).text())
        self.db.add_save("server-1", 100, now(), 590, {
            "base": {"b1": {"name": "Figari", "faction": "US", "x": 1.0, "z": 1.0, "supplies": 150}},
            "player": {HAVOC: {"faction": "USSR", "xp": 900, "dead": False, "seat": "Commander"},
                       BUFORD: {"faction": "US", "xp": 4000, "dead": True, "seat": None}}})
        html = await (await self.client.get("/server/server-1/save.part")).text()
        self.assertIn("<td>Figari</td><td>US</td><td class=\"num\">150</td>", html)
        self.assertIn("Not at a base: 590 supplies", html)
        self.assertLess(html.index(BUFORD), html.index(HAVOC))
        self.assertIn("In a vehicle (Commander)", html)
        self.assertIn("This game, from the autosave", await (await self.client.get("/server/server-1")).text())

    async def test_the_public_site_has_a_server_network_and_a_page_per_server(self):
        self.config.site_hosts = ["oybgaming.com"]
        host = {"Host": "oybgaming.com"}
        with tempfile.TemporaryDirectory() as data:
            self.config.oyb_data = data
            Path(data, "panel_bridge.json").write_text(json.dumps({"updated": now(), "servers": [{
                "id": "server-1", "label": "OYB Classic",
                "settings": "**Game:** Arma Reforger\n**Setup:** Vanilla / unmodded\n**Map:** Everon\n"
                            "Map, player slots and other settings have not been supplied yet."}]}))
            network = await self.client.get("/servers", headers=host)
            html = await network.text()
            self.assertEqual(network.status, 200)
            self.assertIn("OYB Classic", html)
            self.assertIn("Vanilla / unmodded", html)
            self.assertIn("Everon", html)
            self.assertNotIn("have not been supplied", html)
            for section in ('id="network"', 'id="join"', 'id="rules"', 'id="faq"'):
                self.assertIn(section, html)
            home = await (await self.client.get("/", headers=host)).text()
            self.assertNotIn("have not been supplied", home)
            self.assertIn('href="/servers/oyb-classic"', home)
            page = await self.client.get("/servers/oyb-classic", headers=host)
            detail = await page.text()
            self.assertEqual(page.status, 200)
            self.assertIn("<h1>OYB Classic</h1>", detail)
            self.assertIn("Online", detail)
            self.assertIn("<dt>Map</dt><dd>Everon</dd>", detail)
            self.assertIn("Find it in the game", detail)
            for hidden in ("RCON", "19991", "rcon", "panel"):
                self.assertNotIn(hidden, detail)
            self.assertEqual((await self.client.get("/servers/nowhere", headers=host)).status, 404)
        off_site = await self.client.get("/servers/oyb-classic", allow_redirects=False)
        self.assertEqual((off_site.status, off_site.headers["Location"]), (302, "/login"))

    async def test_the_status_feed_carries_slots_but_never_names(self):
        self.config.site_hosts = ["oybgaming.com"]
        state = self.manager.state("server-1")
        state.query = {"ok": True, "slots": 64, "map": "Everon", "version": "1.2"}
        live = await (await self.client.get("/status.json", headers={"Host": "oybgaming.com"})).json()
        self.assertEqual([s["slots"] for s in live["servers"] if s["id"] == "server-1"], [64])
        self.assertNotIn("Everon", json.dumps(live))
        html = await (await self.client.get("/servers", headers={"Host": "oybgaming.com"})).text()
        self.assertIn("<span data-slots>64</span>", html)
        self.assertIn('<p class="srv-facts">Everon</p>', html)

    async def test_the_public_leaderboard_has_weekly_and_all_time_boards_with_search(self):
        self.config.site_hosts = ["oybgaming.com"]
        host = {"Host": "oybgaming.com"}
        with tempfile.TemporaryDirectory() as root:
            bot_data(root)
            self.client.app[STATS_KEY].data = Path(root)
            self.client.app[STATS_KEY]._boards.clear()
            weekly = await (await self.client.get("/players", headers=host)).text()
            self.assertIn("No kills recorded this week yet", weekly)
            life = await (await self.client.get("/players?board=lifetime", headers=host)).text()
            self.assertIn('<td class="who">Sgt Havoc</td><td>3</td><td>1</td><td>3.00</td>', life)
            self.assertIn("1 player ·", life)
            hit = await (await self.client.get("/players?board=lifetime&q=HAVOC", headers=host)).text()
            self.assertIn("Sgt Havoc", hit)
            miss = await (await self.client.get("/players?board=lifetime&q=zzz", headers=host)).text()
            self.assertIn('Nobody called "zzz"', miss)
            self.assertNotIn("Sgt Havoc", miss)
            late = await self.client.get("/players?board=lifetime&page=99&q=", headers=host)
            self.assertEqual(late.status, 200)
        self.client.app[STATS_KEY]._boards.clear()
        self.client.app[STATS_KEY].data = Path("/nonexistent")
        gone = await self.client.get("/players", headers=host)
        self.assertEqual(gone.status, 200)
        self.assertIn("isn't available right now", await gone.text())

    async def test_the_dev_guide_is_only_for_windows_the_bot_opened(self):
        self.config.site_hosts, self.config.guide_host = ["oybgaming.com"], "guide.oybgaming.com"
        host = {"Host": "guide.oybgaming.com"}
        with tempfile.TemporaryDirectory() as root, unittest.mock.patch("panel.web.DEV_GUIDE_TRIES", 1):
            self.config.oyb_data = root
            opened = Path(root, "dev_guide_open.json")
            for query in ("", "?frame_id=1", "?instance_id=i-1"):
                self.assertEqual((await self.client.get("/" + query, headers=host)).status, 403, query)
            opened.write_text(json.dumps({"i-1": int(time.time()), "old": 1}))
            for query in ("?instance_id=i-2", "?instance_id=old"):
                self.assertEqual((await self.client.get("/" + query, headers=host)).status, 403, query)
            page = await self.client.get("/?instance_id=i-1", headers=host)
            text = await page.text()
        self.assertIn("First time doing OYB dev?", text)
        self.assertNotIn("X-Frame-Options", page.headers)
        files = re.findall(r'"(/g/[^"]+)"', text)
        self.assertTrue(files)
        for path in files + [files[0].rsplit("/", 1)[0] + "/AGENTS.md", "/api/v1/ranks"]:
            self.assertEqual((await self.client.get(path, headers=host)).status, 200, path)
        for path in ("/g/guess/guide.js", "/g/__PASS__/guide.js", "/static/guide.js", "/dev_guide/guide.js", "/login", "/bans", "/static/app.js"):
            self.assertEqual((await self.client.get(path, headers=host)).status, 404, path)
        self.assertEqual((await self.client.get("/dev-guide", headers={"Host": "oybgaming.com"})).status, 404)
        self.assertEqual((await self.client.get("/static/dev-guide/guide.html")).status, 404)
        self.assertEqual((await self.client.get("/login")).headers["X-Frame-Options"], "DENY")

    async def test_the_public_api_reads_and_hides_what_is_private(self):
        self.config.site_hosts = ["oybgaming.com"]
        host = {"Host": "oybgaming.com"}

        async def get(path, status=200):
            response = await self.client.get(path, headers=host)
            self.assertEqual(response.status, status, path)
            self.assertEqual(response.headers["Access-Control-Allow-Origin"], "*")
            return await response.json()

        with tempfile.TemporaryDirectory() as root:
            bot_data(root)
            self.client.app[STATS_KEY].data = Path(root)
            self.client.app[STATS_KEY]._boards.clear()
            index = await get("/api/v1")
            self.assertIn("/api/v1/players/{id}", index["endpoints"])
            self.assertEqual((await get("/api/v1/site"))["discord"], "https://discord.gg/oyb")
            servers = await get("/api/v1/servers")
            self.assertEqual((servers["online"], servers["playing"]), (1, 3))
            self.assertEqual((await get("/api/v1/servers/server-1/history"))["samples"], [])
            await get("/api/v1/servers/nope/history", 404)
            board = await get("/api/v1/leaderboard?board=lifetime")
            self.assertEqual(board["rows"], [{"place": 1, "name": "Sgt Havoc", "kills": 3, "deaths": 1, "kd": 3.0}])
            self.assertEqual((await get("/api/v1/players?q=havoc"))["players"], [{"identity": HAVOC, "name": "Sgt Havoc"}])
            await get("/api/v1/players?q=h", 400)
            player = await get(f"/api/v1/players/{HAVOC}")
            self.assertEqual((player["kills"], player["deaths"], player["kd"], player["playtime"]), (3, 1, 3.0, 10_000))
            self.assertEqual(player["names"], ["Sgt Havoc"])
            self.assertNotIn("discord", player)
            self.assertNotIn("42", json.dumps(player))
            await get("/api/v1/players/not-an-id", 404)
            await get("/api/v1/players/00000000-0000-4000-8000-000000000000", 404)
            kills = (await get("/api/v1/kills?limit=2"))["kills"]
            self.assertEqual(len(kills), 2)
            self.assertEqual(kills[0]["kind"], "kill")
            self.assertEqual(set(kills[0]), {"server", "at", "killer", "killer_name", "victim", "victim_name", "kind",
                                             "distance", "damage"})
            self.assertEqual((await get("/api/v1/matches"))["matches"], [])
            await get("/api/v1/kills?server=nope", 404)
            ranks = await get("/api/v1/ranks")
            self.assertEqual(ranks["ranks"][0]["name"], "Renegade")
            self.assertIn("rules", await get("/api/v1/rules"))
            await get("/api/v1/bans", 404)
            before = Path(root, "account_links.sqlite3").read_bytes()
            await get(f"/api/v1/players/{HAVOC}")
            self.assertEqual(Path(root, "account_links.sqlite3").read_bytes(), before)
        posted = await self.client.post("/api/v1/site", headers=host, data={"name": "x"})
        self.assertEqual(posted.status, 405)
        self.client.app[STATS_KEY].data = Path("/nonexistent")
        self.assertEqual((await get("/api/v1/kills"))["kills"], [])
        self.assertNotEqual((await self.client.get("/api/v1/servers", allow_redirects=False)).status, 200)

    async def test_the_ranks_page_follows_the_bots_own_rules(self):
        from bot.ranks.rank_rules import RANKS
        self.config.site_hosts = ["oybgaming.com"]
        host = {"Host": "oybgaming.com"}
        html = await (await self.client.get("/ranks", headers=host)).text()
        for rank in RANKS:
            self.assertIn(f"<h3>{rank.name}</h3>", html)
            self.assertIn(f"/ranks/insignia/{rank.slug}.svg", html)
        for needed in ("250 XP", "8500 XP", "every 10 minutes", "+5 XP", "+2 XP", "−15 XP", "up to 10 a day"):
            self.assertIn(needed, html)
        art = await self.client.get("/ranks/insignia/major.svg", headers=host)
        self.assertEqual((art.status, art.content_type), (200, "image/svg+xml"))
        for path in ("/ranks/insignia/nope.svg", "/ranks/insignia/major", "/ranks/insignia/..%2fmajor.svg"):
            self.assertEqual((await self.client.get(path, headers=host)).status, 404, path)
        home = await (await self.client.get("/", headers=host)).text()
        self.assertIn('href="/players"', home)
        self.assertIn('href="/ranks"', home)
        self.assertEqual((await self.client.get("/ranks", allow_redirects=False)).status, 302)

    async def test_site_shows_the_discord_rules(self):
        self.config.site_hosts = ["oybgaming.com"]
        with tempfile.TemporaryDirectory() as data:
            self.config.oyb_data = data
            Path(data, "panel_bridge.json").write_text(json.dumps({"updated": now(), "card": {
                "rules": "• **No teamkilling**\n• No cheating\n\n3. Respect admins"}}))
            html = await (await self.client.get("/servers", headers={"Host": "oybgaming.com"})).text()
            self.assertIn('href="#rules"', html)
            self.assertIn("<li>No teamkilling</li>", html)
            self.assertIn("<li>Respect admins</li>", html)
            self.db.publish_discord_doc("serverinfo", json.dumps({"rules": "Have fun"}), "gaz")
            html = await (await self.client.get("/servers", headers={"Host": "oybgaming.com"})).text()
            self.assertIn("<li>Have fun</li>", html)
            self.assertNotIn("No cheating", html)

    async def test_admins_in_game(self):
        await self.login("boss", "boss-password")
        cards = await (await self.client.get("/cards.part")).text()
        self.assertIn("No admin on", cards)
        token = await self.csrf(f"/player/{HAVOC}")
        await self.client.post(f"/player/{HAVOC}/staff", data={"csrf": token, "on": "1"})
        self.assertEqual(self.db.staff_ids(), {HAVOC})
        await self.manager.refresh_players(self.manager.state("server-1"))
        cards = await (await self.client.get("/cards.part")).text()
        self.assertNotIn("No admin on", cards)
        self.assertIn('<b class="on names" title="Sgt Havoc">Sgt Havoc</b>', await (await self.client.get("/?server=server-1")).text())
        players = await (await self.client.get("/server/server-1/players.part")).text()
        self.assertIn('<span class="pill on">Admin</span>', players)
        await self.client.post(f"/player/{HAVOC}/staff", data={"csrf": token, "on": "0"})
        self.assertEqual(self.db.staff_ids(), set())

    async def test_server_config_admins_count(self):
        with tempfile.TemporaryDirectory() as root:
            logs = Path(root, "AReforgerMaster", "logs")
            logs.mkdir(parents=True)
            Path(root, "Configs").mkdir()
            Path(root, "Configs", "serverconfig.json").write_text(json.dumps(
                {"game": {"admins": [HAVOC.upper(), "76561198000000000"]}}))
            self.manager.state("server-1").config.log_dir = str(logs)
            self.assertEqual(self.manager.config_admins(), {HAVOC})

    async def test_the_kill_map_starts_clean_with_each_game(self):
        def kill(at, victim):
            return (1, at, "kill", "k-id", "Killer", f"v-{victim}", victim, "KINETIC", 50, "", 100.0, 200.0, 110.0, 210.0)
        self.db.add_kills("server-1", [kill(now() - 3000, "Old"), kill(now() - 100, "New")])
        await self.login("boss", "boss-password")

        async def victims(query):
            data = await (await self.client.get("/server/server-1/kills.json" + query)).json()
            return sorted(k["victim"] for k in data["kills"])

        with tempfile.TemporaryDirectory() as root:
            started = time.strftime("logs_%Y-%m-%d_%H-%M-%S", time.localtime(now() - 600))
            Path(root, started).mkdir()
            self.manager.state("server-1").config.log_dir = root
            self.assertEqual(await victims("?range=game"), ["New"])
            self.assertEqual(await victims(""), ["New"])
            self.assertEqual(await victims("?range=1h"), ["New", "Old"])
            # A newer game's log folder starts the map afresh.
            Path(root, time.strftime("logs_%Y-%m-%d_%H-%M-%S", time.localtime(now() - 50))).mkdir()
            self.assertEqual(await victims("?range=game"), [])
        self.manager.state("server-1").config.log_dir = ""
        self.assertEqual(await victims("?range=game"), ["New"])

    async def test_the_map_gets_the_start_bases_and_place_names(self):
        from types import SimpleNamespace
        from panel import mobs
        mobs._seen.clear()
        line = ("12:52:24.663 SCRIPT       : 2026-10-28 12:52:24 MOBsSelected: SCR_MOBSelectedData{, MOB_names=[a, b], "
                "MOB_factions=[#AR-Faction_US, #AR-Faction_USSR], MOB_xs=[6437.16, 5384.56], MOB_ys=[1, 2], "
                "MOB_zs=[5938.73, 11059.6]}\n")
        await self.login("boss", "boss-password")
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root, time.strftime("logs_%Y-%m-%d_%H-%M-%S", time.localtime(now() - 600)))
            folder.mkdir()
            (folder / "console.log").write_text("start\n" + line)
            self.manager.state("server-1").config.log_dir = root
            data = await (await self.client.get("/server/server-1/kills.json")).json()
            self.assertEqual([(b["label"], round(b["x"]), round(b["z"])) for b in data["bases"]],
                             [("US MOB", 6437, 5939), ("RU MOB", 5385, 11060)])
        self.manager.state("server-1").config.log_dir = ""
        self.assertEqual((await (await self.client.get("/server/server-1/kills.json")).json())["bases"], [])
        everon = SimpleNamespace(describe=lambda: {"name": "Everon"})
        with unittest.mock.patch("panel.web.mortar_map", return_value=everon):
            places = (await (await self.client.get("/control-map/places.json")).json())["places"]
        self.assertIn("Airbase Saint-Philippe", [p["name"] for p in places])
        with unittest.mock.patch("panel.web.mortar_map", return_value=SimpleNamespace(describe=lambda: {"name": "Arland"})):
            self.assertEqual((await (await self.client.get("/control-map/places.json")).json())["places"], [])

    async def test_only_owners_mark_admins(self):
        self.db.add_user("adm", auth.hash_password("adm-password"), "admin")
        await self.login("adm", "adm-password")
        token = await self.csrf(f"/player/{HAVOC}")
        response = await self.client.post(f"/player/{HAVOC}/staff", data={"csrf": token, "on": "1"},
                                          allow_redirects=False)
        self.assertEqual(response.status, 403)

    async def test_live_player_search_box(self):
        await self.login("boss", "boss-password")
        page = await (await self.client.get("/server/server-1")).text()
        self.assertIn('data-filter-rows="#live-players"', page)
        self.assertIn('id="live-players"', page)

    async def test_players_are_listed_by_name(self):
        self.fake.players.append(("9", "alpha", "11111111-2222-4333-8444-555555555555"))
        await self.manager.refresh_players(self.manager.state("server-1"))
        await self.login("boss", "boss-password")
        html = await (await self.client.get("/server/server-1/players.part")).text()
        names = [p[1] for p in self.fake.players]
        found = sorted(names, key=lambda n: html.index(f">{n}<"))
        self.assertEqual(found, sorted(names, key=str.lower))

    async def test_live_feed(self):
        self.db.add_feed("server-1", "side", "GazLagom joined US")
        self.db.add_feed("server-1", "kill", "GazLagom killed Sgt_Burd (120 m)")
        self.fake.say("Something from the server")
        await asyncio.sleep(0.1)
        await self.login("boss", "boss-password")
        html = await (await self.client.get("/server/server-1")).text()
        self.assertIn("Live feed", html)
        self.assertIn('sidetag-us" title="US">US</i>GazLagom killed <i class="sidetag sidetag-none" title="No side picked">?</i>Sgt_Burd (120 m)', html)
        part = await (await self.client.get("/server/server-1/feed.part")).text()
        self.assertIn("Something from the server", part)
        self.assertNotIn("Logged In!", part)

    async def test_new_joiners_card(self):
        self.db.saw_player("id-new", "Fresh_Face", "server-1", at=now() - 120)
        self.db.saw_player("id-old", "Regular", "server-1", at=now() - 90 * 86400)
        self.db.saw_player("id-old", "Regular", "server-1", at=now() - 300)
        await self.login("boss", "boss-password")
        page = await (await self.client.get("/server/server-1")).text()
        self.assertEqual(page.count('data-base="/server/server-1/joiners.part"'), 2)
        self.assertIn('class="joins-tools"', page)
        self.assertNotIn('data-refresh="/server/server-1/joiners.part"', page)
        self.assertIn("data-close hidden", page)
        part = await (await self.client.get("/server/server-1/joiners.part?mins=30&steam=0")).text()
        self.assertIn("Fresh_Face", part)
        self.assertIn("Regular", part)
        self.assertIn("Never on OYB", part.split("Fresh_Face")[1].split("</tr>")[0])
        self.assertNotIn("Never on OYB", part.split("Regular")[1].split("</tr>")[0])
        none =await (await self.client.get("/server/server-1/joiners.part?mins=bogus")).text()
        self.assertIn("Fresh_Face", none)

    async def test_new_joiners_pc_only_and_custom_time(self):
        for identity, name, platform, steam in (("id-pc", "On_Pc", "steam", "76561198000000001"), ("id-con", "On_Console", "console", "")):
            self.db.saw_player(identity, name, "server-1", at=now() - 5 * 3600)
            self.db.add_platforms([{"identity": identity, "platform": platform, "steam": steam, "at": now()}])
        await self.login("boss", "boss-password")

        async def card(query):
            return await (await self.client.get("/server/server-1/joiners.part?" + query)).text()

        self.assertNotIn("On_Pc", await card("mins=30&pc=1"))
        day = await card("mins=1440&pc=1")
        self.assertIn("On_Pc", day)
        self.assertNotIn("On_Console", day)
        self.assertIn("in the last 1 day", day)
        self.assertIn("On_Console", await card("mins=1440&pc=0"))
        self.assertIn("in the last 30 minutes", await card("mins=abc"))
        self.assertIn("in the last 7 days", await card("mins=99999999"))

    async def test_new_joiners_run_checks_more_steam_accounts(self):
        await self.login("boss", "boss-password")
        with unittest.mock.patch("panel.web.steamage.refresh", new=unittest.mock.AsyncMock(return_value=False)) as refresh:
            await self.client.get("/server/server-1/joiners.part?steam=1")
            await self.client.get("/server/server-1/joiners.part?steam=1&run=1")
        limits = [call.kwargs["limit"] for call in refresh.await_args_list]
        self.assertEqual(limits[0], 4)
        self.assertGreater(limits[1], limits[0])

    async def test_new_joiners_steam_check_is_only_run_when_asked(self):
        self.db.saw_player("id-new", "Fresh_Face", "server-1", at=now() - 120)
        await self.login("boss", "boss-password")
        with unittest.mock.patch("panel.web.steamage.refresh", new=unittest.mock.AsyncMock(return_value=False)) as refresh:
            await self.client.get("/server/server-1/joiners.part?steam=0")
            refresh.assert_not_called()
            await self.client.get("/server/server-1/joiners.part?steam=1")
            refresh.assert_awaited_once()

    async def test_feed_names_link_to_their_player_and_the_overview_can_go_full_screen(self):
        self.db.saw_player("id-gaz", "GazLagom", "server-1")
        self.db.add_feed("server-1", "kill", "GazLagom killed Sgt_Burd (120 m)")
        await self.login("boss", "boss-password")
        page = await (await self.client.get("/server/server-1")).text()
        self.assertIn('<a href="/player/id-gaz">GazLagom</a> killed', page)
        self.assertNotIn('/player/id-gaz">Sgt_Burd', page)
        self.assertIn('class="ctl-panel roster" data-expand', page)
        part = await (await self.client.get("/server/server-1/feed.part")).text()
        self.assertIn('<a href="/player/id-gaz">GazLagom</a>', part)

    async def test_feed_filter_reaches_past_a_busy_minute(self):
        self.db.add_feed("server-1", "sus", "Hubcaps got 7 kills in 30 seconds", at=1000)
        self.db.log("boss", "kick", "server-1", "Hubcaps", "camping")
        for n in range(250):
            self.db.add_feed("server-1", "kill", f"Someone killed Player{n} (50 m)")
        await self.login("boss", "boss-password")
        everything = await (await self.client.get("/server/server-1/feed.part")).text()
        self.assertNotIn("7 kills in 30 seconds", everything)
        sus = await (await self.client.get("/server/server-1/feed.part?show=sus")).text()
        self.assertIn("7 kills in 30 seconds", sus)
        self.assertNotIn("Player1 ", sus)
        self.db.add_feed("server-1", "teamkill", "Tru_Aegis teamkilled THE_Mann97 (2 m)", at=900)
        tks = await (await self.client.get("/server/server-1/feed.part?show=tks")).text()
        self.assertIn("Tru_Aegis teamkilled", tks)
        self.assertNotIn("Player1 ", tks)
        admin = await (await self.client.get("/server/server-1/feed.part?show=admin")).text()
        self.assertIn("boss: kick Hubcaps (camping)", admin)
        self.assertNotIn("Player1 ", admin)
        rcon = await (await self.client.get("/server/server-1/feed.part?show=rcon")).text()
        self.assertIn("Server 1 is online", rcon)
        self.assertNotIn("Player1 ", rcon)

    async def test_names_are_escaped(self):
        self.fake.players.append(("9", "<script>alert(1)</script>", "11111111-2222-4333-8444-555555555555"))
        await self.manager.refresh_players(self.manager.state("server-1"))
        await self.login("boss", "boss-password")
        html = await (await self.client.get("/server/server-1")).text()
        self.assertNotIn("<script>alert", html)
        self.assertIn("&lt;script&gt;", html)


class SusWordingTests(unittest.TestCase):
    def test_feet_and_how(self):
        from panel.suspicion import feet, how
        self.assertEqual(feet([{"zone": "LFoot"}, {"zone": "RFoot"}]), ". All to the feet, most likely AP mines")
        self.assertEqual(feet([{"zone": "LFoot"}, {"zone": "Head"}]), ". 1 of them to the feet, most likely AP mines")
        self.assertEqual(feet([{"zone": "Chest"}]), "")
        self.assertEqual(how({"damage": "EXPLOSIVE", "zone": "RFoot"}), "explosion to the right foot")
        self.assertEqual(how({"damage": "KINETIC", "zone": "Head", "distance": 1049}), "bullet to the head from 1,049 m")


class FeedAndRevengeReadTests(unittest.TestCase):
    def setUp(self):
        self.db = PanelDB(":memory:")
        self.addCleanup(self.db.close)

    def test_the_feed_mixes_both_tables_newest_first(self):
        for at in range(1, 6):
            self.db.add_feed("one", "join", f"join {at}", at=at * 10)
            self.db.write("INSERT INTO audit (at, username, action, server) VALUES (?, 'boss', ?, 'one')", at * 10 + 5, f"act {at}")
        self.db.add_feed("two", "join", "elsewhere", at=1000)
        self.assertEqual([r["text"] for r in self.db.feed("one", limit=4)], ["boss: act 5", "join 5", "boss: act 4", "join 4"])
        self.assertEqual([r["text"] for r in self.db.feed("one", limit=2, show="admin")], ["boss: act 5", "boss: act 4"])
        self.assertEqual([r["text"] for r in self.db.feed("one", limit=2, show="joins")], ["join 5", "join 4"])

    def test_revenge_is_the_victims_own_teamkill_shortly_before(self):
        row = lambda at, killer, victim: (0, at, "teamkill", killer, killer, victim, victim, "KINETIC", 10.0, "",
                                          None, None, None, None)
        self.db.add_kills("s", [row(1000, "a", "b"), row(1300, "b", "a"), row(5000, "b", "a")])
        self.db.add_kills("t", [row(1310, "b", "a")])
        rows = self.db.all("SELECT * FROM kills ORDER BY at")
        found = self.db.revenges(rows)
        self.assertEqual([f["at"] if f else None for f in found], [None, 1000, None, None])
        self.assertEqual(self.db.revenges([]), [])


class KillLogGroupTests(unittest.TestCase):
    def test_renames_start_new_sections_newest_first(self):
        from panel.web import kill_log_groups
        me = "5dd87237-58a0-42a7-9379-fa2acfbee349"

        def line(day, killer, killer_name, victim, victim_name):
            return {"stamp": f"{day:02d} Oct 2026 · 10:00:00",
                    "row": {"killer": killer, "killer_name": killer_name, "victim": victim, "victim_name": victim_name}}
        lines = [line(6, me, "?", "a", "TIpToE"), line(9, me, "Lt. Rogers", "b", "Oracle"),
                 line(10, "c", "Michael", me, "Lt. Rogers"), line(13, me, "John Wick", "d", "DonLuis"),
                 line(13, me, "John Wick", "e", "Soap")]
        groups = kill_log_groups(me, lines)
        self.assertEqual([g["name"] for g in groups], ["John Wick", "Lt. Rogers", "a name the log didn't record"])
        self.assertEqual([(g["kills"], g["deaths"]) for g in groups], [(2, 0), (1, 1), (1, 0)])
        self.assertEqual((groups[1]["first"], groups[1]["last"]), ("09 Oct", "10 Oct"))
        self.assertEqual(groups[0]["lines"][0]["row"]["victim_name"], "Soap")


class ReasonTests(unittest.TestCase):
    def test_every_template_and_typed_reason_carries_the_appeal(self):
        from panel.reasons import BAN_REASONS, KICK_REASONS, options, with_appeal
        for reason in options(BAN_REASONS) + options(KICK_REASONS):
            self.assertTrue(reason.endswith("Appeal: discord.gg/oyb"), reason)
            self.assertLessEqual(len(reason), 200)
        self.assertEqual(with_appeal("Cheating. Appeal at discord.gg/OYB"), "Cheating. Appeal at discord.gg/OYB")
        self.assertEqual(with_appeal("Cheating."), "Cheating. Appeal: discord.gg/oyb")
        long = with_appeal("x" * 300)
        self.assertEqual(len(long), 200)
        self.assertTrue(long.endswith("Appeal: discord.gg/oyb"))


class SiteOrderTests(unittest.TestCase):
    def test_busiest_server_first_and_offline_last(self):
        from types import SimpleNamespace
        from panel import site
        configs = [SimpleNamespace(id=i, name=i) for i in ("everon", "classic", "plus", "down")]
        states = {"everon": SimpleNamespace(online=True, players=[1] * 40),
                  "classic": SimpleNamespace(online=True, players=[1] * 112),
                  "plus": SimpleNamespace(online=True, players=[1] * 5),
                  "down": SimpleNamespace(online=False, players=[])}
        doc = site.check_site({}, [c.id for c in configs])[0]
        shown = site.view(doc, configs, states, {})["servers"]
        self.assertEqual([s["id"] for s in shown], ["classic", "everon", "plus", "down"])
        self.assertEqual(shown[0]["join"], "")

    def test_slots_health_and_slugs_come_from_what_is_known(self):
        from types import SimpleNamespace
        from panel import site
        configs = [SimpleNamespace(id=i, name=n) for i, n in (("a", "3x Everon"), ("b", "3x Everon"), ("c", "Classic"))]
        states = {"a": SimpleNamespace(online=True, players=[1] * 3), "b": SimpleNamespace(online=False, players=[]),
                  "c": SimpleNamespace(online=True, players=[])}
        doc = site.check_site({}, ["a", "b", "c"])[0]
        view = site.view(doc, configs, states, {}, {"a": {"slots": 64, "map": "Everon", "version": "1.2"}})
        self.assertEqual([s["slug"] for s in view["servers"]], ["3x-everon", "classic", "3x-everon-b"])
        self.assertEqual((view["slots"], view["slots_all_known"], view["health"]), (64, False, "partial"))
        first = view["servers"][0]
        self.assertEqual((first["map"], first["slots"], first["version"]), ("Everon", 64, "1.2"))
        offline = view["servers"][2]
        self.assertEqual((offline["map"], offline["version"]), ("", ""))
        self.assertEqual(site.view(doc, [], {}, {})["health"], "unknown")
        down = site.view(doc, configs[:1], {"a": SimpleNamespace(online=False, players=[])}, {})
        self.assertEqual((down["health"], down["slots"]), ("down", None))

    def test_only_key_value_lines_of_the_settings_card_reach_visitors(self):
        from panel import site
        card = ("**Game:** Arma Reforger\n**Setup:** Vanilla / unmodded\n**Map:** Everon\n"
                "Map, player slots and other settings have not been supplied yet.")
        self.assertEqual(site.facts(card), {"game": "Arma Reforger", "setup": "Vanilla / unmodded", "map": "Everon"})
        self.assertEqual(site.facts("Nothing here\nJust a sentence."), {})


if __name__ == "__main__":
    unittest.main()


class ServerListingTests(unittest.TestCase):
    def test_slots_and_join_address_come_from_serverconfig(self):
        import json, tempfile
        from types import SimpleNamespace
        from panel import files, site
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "instances"
            conf = root / "OYB01" / "Arma" / "x" / "Configs"
            conf.mkdir(parents=True)
            (conf / "serverconfig.json").write_text(json.dumps(
                {"publicAddress": "203.0.113.5", "publicPort": 2001, "game": {"maxPlayers": 128}}))
            config = SimpleNamespace(log_dir=f"{root}/OYB01/logs", amp_instance="", query_host="")
            self.assertEqual(files.server_listing(config), {"slots": 128, "address": "203.0.113.5:2001"})
            gone = SimpleNamespace(log_dir=f"{root}/NOPE/logs", amp_instance="", query_host="")
            self.assertEqual(files.server_listing(gone), {})
        configs = [SimpleNamespace(id="a", name="A")]
        doc = site.check_site({}, ["a"])[0]
        view = site.view(doc, configs, {"a": SimpleNamespace(online=True, players=[])}, {},
                         {"a": {"slots": 128, "address": "203.0.113.5:2001"}})
        self.assertEqual((view["slots"], view["servers"][0]["address"]), (128, "203.0.113.5:2001"))


class ResendWatchTests(unittest.TestCase):
    def test_a_jump_that_stays_up_alerts_once_and_a_blip_does_not(self):
        from panel.resend_watch import ResendWatch
        watch = ResendWatch()
        at = 1_000_000
        for _ in range(30):
            at += 15
            self.assertIsNone(watch.feed(8, at))
        at += 15
        self.assertIsNone(watch.feed(100, at))          # one reading is a blip
        at += 15
        self.assertIsNone(watch.feed(8, at))
        at += 15
        self.assertIsNone(watch.feed(52, at))
        at += 15
        jump = watch.feed(92, at)                        # two in a row
        self.assertEqual((jump["peak"], jump["usual"]), (92, 8))
        for value in (100, 100, 100):
            at += 15
            self.assertIsNone(watch.feed(value, at))     # already told them
        at += 1000
        self.assertIsNotNone(watch.feed(100, at))        # still going a quarter of an hour later: tell them again

    def test_ordinary_resends_never_alert(self):
        from panel.resend_watch import ResendWatch
        watch = ResendWatch()
        for n in range(200):
            self.assertIsNone(watch.feed(30 if n % 7 == 0 else 8, 1000 + n * 15))

    def test_the_manager_queues_a_staff_alert(self):
        db = PanelDB(":memory:")
        self.addCleanup(db.close)
        manager = ServerManager(PanelConfig(servers=[ServerConfig("one", "Server 1")]), db, alerts=FakeAlerts())
        for n in range(30):
            manager.resend_alert({"tcp_retrans": 8}, 1000 + n * 15)
        manager.resend_alert({"tcp_retrans": 90}, 2000)
        self.assertEqual(db.staff_alerts(), [])
        manager.resend_alert({"tcp_retrans": 95}, 2015)
        alert = db.staff_alerts()[0]
        self.assertEqual(alert["title"], "Network: packets being lost on the way out")
        self.assertIn("95 a minute", alert["text"])
