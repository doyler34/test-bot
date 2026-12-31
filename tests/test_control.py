import asyncio
import re
import unittest
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

from panel import archive, auth
from panel.config import PanelConfig, ServerConfig
from panel.db import PanelDB, now
from panel.servers import ServerManager
from panel.web import AMP, JOB_TASKS, create_app

PERSON = "0a1b2c3d-0000-4000-8000-000000000001"


class ControlPageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = PanelDB(":memory:")
        self.db.add_user("boss", auth.hash_password("boss-password"), "owner")
        self.db.add_user("mod", auth.hash_password("mod-password"), "mod")
        config = PanelConfig(database=":memory:", cookie_secure=False,
                             servers=[ServerConfig("one", "Everon Tactical", log_dir="/home/amp/.ampdata/instances/A3x01/logs"),
                                      ServerConfig("two", "Conflict Legacy")])
        self.manager = ServerManager(config, self.db)
        one = self.manager.states["one"]
        one.online, one.online_since = True, now() - 7200
        one.players = [{"name": "Gaz", "identity": PERSON}]
        one.joined = {PERSON: now() - 5400}
        one.query = {"ok": True, "ms": 31.6, "map": "Everon", "players": 1, "slots": 128}
        self.db.add_kills("one", archive.kill_rows([
            {"at": now() - 60, "kind": "teamkill", "killer": PERSON, "killer_name": "Gaz", "victim": "d-1",
             "victim_name": "Dave", "damage": "KINETIC", "distance": 41.2, "zone": "LForearm", "killer_at": (4000.0, 5000.0),
             "victim_at": (4030.0, 5020.0)},
            {"at": now() - 3000, "kind": "kill", "killer": "o-1", "killer_name": "Old", "victim": "n-1",
             "victim_name": "News", "damage": "KINETIC", "distance": 10, "killer_at": (1, 1), "victim_at": (2, 2)},
            {"at": now() - 5 * 86400, "kind": "kill", "killer": "", "victim": "n-1", "victim_name": "News",
             "damage": "EXPLOSIVE", "by_ai": True, "victim_at": (3, 3)},
            {"at": now() - 100, "kind": "kill", "killer": "o-1", "killer_name": "Old", "victim": "x-1",
             "victim_name": "Nowhere", "damage": "KINETIC"}]))
        for i in range(10):
            self.db.add_server_sample("one", {"players": 1, "proc_cpu": 20 + i, "rss": 3 * 1024 ** 3}, at=now() - 600 + i * 15)
        self.app = create_app(config, self.db, self.manager, start_manager=False)
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def login(self, who):
        await self.client.post("/login", data={"username": who, "password": f"{who}-password"})

    async def test_kick_from_a_players_record(self):
        await self.login("boss")
        one = self.manager.states["one"]
        one.players = [{"name": "Gaz", "identity": PERSON, "id": "4"}]
        page = await (await self.client.get(f"/player/{PERSON}")).text()
        self.assertIn('action="/server/one/kick"', page)
        csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        form = {"csrf": csrf, "identity": PERSON, "name": "Gaz", "reason": ""}
        self.manager.kick = mock.AsyncMock()
        one.players[0]["id"] = "9"      # they rejoined while the page was open
        await self.client.post("/server/one/kick", data=form)
        self.manager.kick.assert_awaited_once_with("one", "9")
        one.players = [{"name": "Dave", "identity": "", "id": "9"}]
        gone = await (await self.client.post("/server/one/kick", data=form)).text()
        self.manager.kick.assert_awaited_once()
        self.assertIn("on Everon Tactical any more", gone)
        self.assertNotIn('action="/server/one/kick"', gone)

    async def test_home_has_a_card_per_server_and_each_opens_its_page(self):
        await self.login("boss")
        home = await (await self.client.get("/")).text()
        for words in ("Everon Tactical", "Conflict Legacy", "<b>1<span> / 128</span></b>", "No admin on",
                      'href="/server/one"', 'href="/server/two"'):
            self.assertIn(words, home)
        for words in ("/power/stop", "ctl-btn", "Server Information", "Player List (1)"):
            self.assertNotIn(words, home)      # the power buttons and the open-up panel are gone from the dashboard
        no_amp = await (await self.client.get("/server/one")).text()
        self.assertIn('disabled title="Connect the panel to AMP to use this">Stop</button>', no_amp)
        page = await (await self.client.get("/server/one")).text()
        for words in ("Server Information", "2h 0m", "Player List", "Gaz", "1h 30m", "CPU usage", "Memory usage",
                      "Network", "Live Map", "Live feed", "Admins on", "None", "aria-label=\"All servers\"", "Memory", "bar cpu"):
            self.assertIn(words, page)
        two = await (await self.client.get("/server/two")).text()
        self.assertIn("The server is offline.", two)
        self.assertEqual((await self.client.get("/control", allow_redirects=False)).headers["Location"], "/")

    async def test_needs_attention(self):
        self.manager.states["one"].players = [{"name": f"P{i}", "identity": ""} for i in range(12)]
        self.db.add_feed("one", "sus", "5 players were blown up in the same second")
        await self.login("boss")
        home = await (await self.client.get("/")).text()
        self.assertIn("Needs attention", home)
        self.assertIn("No admin on Everon Tactical · 12 players", home)
        self.assertIn("1 sus flag in the last hour. Latest: 5 players were blown up", home)

    async def test_kills_from_the_last_half_hour(self):
        await self.login("mod")
        kills = (await (await self.client.get("/server/one/kills.json")).json())["kills"]
        self.assertEqual(len(kills), 1)                  # the last half hour, and only kills with a place
        self.assertEqual((kills[0]["killer"], kills[0]["killer_id"], kills[0]["victim_id"]), ("Gaz", PERSON, "d-1"))
        self.assertTrue(kills[0]["teamkill"])
        self.assertEqual((kills[0]["from"], kills[0]["to"]), ([4000.0, 5000.0], [4030.0, 5020.0]))
        self.assertEqual(kills[0]["zone"], "LForearm")
        week = (await (await self.client.get("/server/one/kills.json?range=7d")).json())["kills"]
        self.assertEqual([k["victim"] for k in week], ["Dave", "News", "News"])
        self.assertTrue(week[2]["ai"])
        self.assertIsNone(week[2]["from"])

    async def test_a_players_page_shows_where_their_bullets_land(self):
        rows = [{"at": now() - n, "kind": "kill", "killer": PERSON, "killer_name": "Gaz", "victim": f"v-{n}",
                 "victim_name": "Vee", "damage": "KINETIC", "distance": 100 + n, "zone": zone}
                for n, zone in enumerate(["Head", "Head", "Neck", "Chest", "LThigh"], start=1)]
        rows.append({"at": now() - 50, "kind": "kill", "killer": "x-1", "killer_name": "Ex", "victim": PERSON,
                     "victim_name": "Gaz", "damage": "KINETIC", "zone": "RForearm"})
        self.db.add_kills("two", archive.kill_rows(rows))
        await self.login("boss")
        page = await (await self.client.get(f"/player/{PERSON}")).text()
        self.assertIn("Where they hit people", page)
        self.assertIn("Head 60%, Torso 20%, Arms 0%, Legs 20%", page)      # the head group counts the neck too
        self.assertIn("Where they get hit: Head 0%, Torso 0%, Arms 100%, Legs 0%", page)
        self.assertIn("105 m", page)

    def test_kills_saved_before_places_were_kept_get_them_from_their_game(self):
        old = (100, 5000, "kill", "k-1", "Kay", "v-1", "Vee", "KINETIC", 50.0, "Chest")
        self.db.db.execute("INSERT INTO kills (server, game, at, kind, killer, killer_name, victim, victim_name, damage,"
                           " distance, zone) VALUES ('two', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", old)
        self.assertEqual(self.db.map_kills("two", 0), [])
        self.db.add_kills("two", [(*old, 10.0, 20.0, 30.0, 40.0)], "logs_old")
        spot = self.db.map_kills("two", 0)[0]
        self.assertEqual((spot["victim_x"], spot["victim_y"], spot["killer_x"], spot["killer_y"]), (10.0, 20.0, 30.0, 40.0))
        self.assertIsNotNone(self.db.one("SELECT 1 FROM kill_places_read WHERE server = 'two' AND folder = 'logs_old'"))

    async def test_power_goes_through_amp_and_needs_permission(self):
        amp = mock.Mock()
        amp.instances = mock.AsyncMock(return_value={"A3x01": {"InstanceID": "x", "InstanceName": "A3x01"}})
        amp.power = mock.AsyncMock()
        amp.status = mock.AsyncMock(return_value={"State": 20})
        self.app[AMP] = amp
        await self.login("boss")
        self.assertNotIn("/power/", await (await self.client.get("/")).text())      # not on the dashboard cards
        page = await (await self.client.get("/server/one")).text()
        self.assertIn('action="/server/one/power/stop"', page)
        self.assertIn('action="/server/one/power/update"', page)
        token = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        reply = await self.client.post("/server/one/power/restart", data={"csrf": token}, allow_redirects=False)
        self.assertEqual(reply.headers["Location"], "/")
        with mock.patch("panel.web.WATCH_PAUSE", 0):
            await asyncio.gather(*list(self.app[JOB_TASKS]))
        amp.power.assert_awaited_once()
        self.assertEqual(amp.power.await_args.args, ({"InstanceID": "x", "InstanceName": "A3x01"}, "restart"))
        self.assertEqual(self.db.all("SELECT action FROM audit WHERE action LIKE '%AMP%'")[0]["action"], "restart through AMP")
        await self.client.post("/logout", data={"csrf": token})
        await self.login("mod")
        page = await (await self.client.get("/server/one")).text()
        self.assertNotIn('action="/server/one/power/stop"', page)
        token = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        reply = await self.client.post("/server/one/power/stop", data={"csrf": token}, allow_redirects=False)
        self.assertEqual(reply.status, 403)
        self.assertEqual(amp.power.await_count, 1)


class PictureTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import tempfile
        from pathlib import Path
        from panel.web import PICTURES
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = PanelDB(":memory:")
        self.db.add_user("boss", auth.hash_password("boss-password"), "owner")
        self.db.add_user("mod", auth.hash_password("mod-password"), "mod")
        config = PanelConfig(database=":memory:", cookie_secure=False, servers=[ServerConfig("one", "Everon Tactical")])
        app = create_app(config, self.db, ServerManager(config, self.db), start_manager=False)
        app[PICTURES] = self.folder = Path(self.tmp.name) / "server-pictures"
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def login(self, who):
        await self.client.post("/login", data={"username": who, "password": f"{who}-password"})
        page = await (await self.client.get("/")).text()
        return re.search(r'name="csrf" value="([^"]+)"', page).group(1)

    async def upload(self, token, target, data, name="pic.png"):
        import aiohttp
        form = aiohttp.FormData()
        form.add_field("picture", data, filename=name, content_type="application/octet-stream")
        return await self.client.post(f"/settings/pictures/{target}/picture/upload?csrf={token}", data=form,
                                      allow_redirects=False)

    async def test_senior_admins_set_a_picture_that_shows_on_the_card(self):
        token = await self.login("boss")
        self.assertIn("No picture", await (await self.client.get("/settings/pictures")).text())
        png = b"\x89PNG\r\n\x1a\n" + b"\0" * 100
        self.assertEqual((await self.upload(token, "one", png)).headers["Location"], "/settings/pictures")
        self.assertTrue((self.folder / "one.png").is_file())
        home = await (await self.client.get("/")).text()
        address = re.search(r'src="(/server-picture/one\.png\?v=\d+)"', home).group(1)
        self.assertEqual(await (await self.client.get(address)).read(), png)
        jpg = b"\xff\xd8\xff\xe0" + b"\0" * 50
        await self.upload(token, "one", jpg, "new.jpg")
        self.assertFalse((self.folder / "one.png").exists())
        self.assertTrue((self.folder / "one.jpg").is_file())
        await self.upload(token, "one", b"<script>alert(1)</script>", "evil.png")
        self.assertTrue((self.folder / "one.jpg").is_file())
        self.assertEqual([p.name for p in self.folder.iterdir()], ["one.jpg"])
        await self.upload(token, "default", png)
        self.assertTrue((self.folder / "default.png").is_file())
        await self.client.post("/settings/pictures/one/remove", data={"csrf": token})
        self.assertFalse((self.folder / "one.jpg").exists())
        self.assertIn('src="/server-picture/default.png', await (await self.client.get("/")).text())
        self.assertEqual((await self.upload(token, "nope", png)).status, 404)
        self.assertEqual((await self.client.get("/server-picture/../panel.sqlite3")).status, 404)

    async def test_others_cant(self):
        token = await self.login("mod")
        self.assertEqual((await self.client.get("/settings/pictures")).status, 403)
        reply = await self.upload(token, "one", b"\x89PNG\r\n\x1a\n")
        self.assertEqual(reply.status, 403)
        self.assertFalse(self.folder.exists())


class DashboardDetailTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = PanelDB(":memory:")
        self.db.add_user("boss", auth.hash_password("boss-password"), "owner")
        self.db.add_user("mod", auth.hash_password("mod-password"), "mod")
        config = PanelConfig(database=":memory:", cookie_secure=False, servers=[ServerConfig("one", "Everon Tactical"),
                                                                                  ServerConfig("two", "Conflict Legacy")])
        self.manager = ServerManager(config, self.db)
        one = self.manager.states["one"]
        one.online, one.players = True, [{"name": "Gaz", "identity": PERSON}]
        one.query = {"ok": True, "ms": 20.0, "map": "Everon", "players": 1, "slots": 128, "version": "1.2.1.189"}
        self.client = TestClient(TestServer(create_app(config, self.db, self.manager, start_manager=False)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def login(self, who):
        await self.client.post("/login", data={"username": who, "password": f"{who}-password"})
        return re.search(r'name="csrf" value="([^"]+)"', await (await self.client.get("/")).text()).group(1)

    async def test_only_the_picked_servers_show_on_home(self):
        token = await self.login("boss")
        self.assertIn('href="/server/two"', await (await self.client.get("/cards.part")).text())      # nobody has picked yet
        await self.client.post("/settings/pictures/home", data={"csrf": token, "server": ["one", "nope"]})
        for path in ("/", "/cards.part"):
            home = await (await self.client.get(path)).text()
            self.assertIn('href="/server/one"', home)
            self.assertNotIn('class="ctl-card-link" href="/server/two"', home)
        self.manager.states["one"].online = False       # a picked server that goes down stays
        self.assertIn('href="/server/one"', await (await self.client.get("/cards.part")).text())
        page = await (await self.client.get("/settings/pictures")).text()
        self.assertIn('value="one" checked', page)
        self.assertNotIn('value="two" checked', page)
        self.assertEqual((await self.client.get("/server/two")).status, 200)
        await self.client.post("/settings/pictures/home", data={"csrf": token})
        self.assertIn("No servers are picked for Home", await (await self.client.get("/")).text())

    async def test_picking_home_servers_needs_the_cards_permission(self):
        token = await self.login("mod")
        reply = await self.client.post("/settings/pictures/home", data={"csrf": token, "server": "one"})
        self.assertEqual(reply.status, 403)

    async def test_card_details_show_on_the_dashboard(self):
        token = await self.login("boss")
        home = await (await self.client.get("/")).text()
        self.assertIn("128 Slot", home)
        page = await (await self.client.get("/server/one")).text()
        self.assertIn("1.2.1.189", page)
        self.assertNotIn("steam://connect", page)                 # no address yet: no Join
        await self.client.post("/settings/pictures/one/details",
                               data={"csrf": token, "description": "Milsim / Daily Ops", "address": "185.123.45.67:2001"})
        home = await (await self.client.get("/")).text()
        self.assertIn("128 Slot - Milsim / Daily Ops", home)
        page = await (await self.client.get("/server/one")).text()
        self.assertIn('href="steam://connect/185.123.45.67:2001"', page)
        self.assertIn('data-copy-text="185.123.45.67:2001"', page)
        await self.client.post("/settings/pictures/one/details", data={"csrf": token, "description": "x", "address": "not an address"})
        self.assertIn("185.123.45.67:2001", await (await self.client.get("/server/one")).text())     # a bad address isn't saved
        two = await (await self.client.get("/server/two")).text()
        self.assertIn("Conflict Legacy", two)
        self.assertEqual((await self.client.get("/?server=two", allow_redirects=False)).headers["Location"], "/server/two")

    async def test_search_finds_a_server_and_the_bell_counts(self):
        await self.login("mod")
        reply = await self.client.get("/players", params={"q": "conflict legacy"}, allow_redirects=False)
        self.assertEqual(reply.headers["Location"], "/server/two")
        self.assertNotIn('class="count"', await (await self.client.get("/")).text())
        self.db.add_feed("one", "sus", "3 players were blown up in the same second")
        home = await (await self.client.get("/")).text()
        self.assertIn('<i class="count">1</i>', home)
        self.assertIn("1 sus flag in the last hour", home)
        # the server's own page has the player panel, which also carries the live feed
        page = await (await self.client.get("/server/one")).text()
        self.assertIn('data-side-tab="feed"', page)
        self.assertIn('data-refresh="/server/one/feed.part"', page)
        self.assertIn("3 players were blown up in the same second", page)
        self.assertEqual((await self.client.post("/settings/pictures/one/details", data={})).status, 403)
