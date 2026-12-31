import re
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from panel import auth
from panel.config import PanelConfig, ServerConfig
from panel.db import PanelDB
from panel.servers import ServerManager
from panel.web import create_app, staff_text


class StaffTextTests(unittest.TestCase):
    def test_a_little_formatting_and_nothing_unsafe(self):
        html = str(staff_text("# Bans\nAlways **give a reason**.\n- one\n- two\n1. first\n[rules](/staff/rules) <b>x</b>"
                              " [bad](javascript:alert(1))"))
        self.assertIn("<h3>Bans</h3>", html)
        self.assertIn("<b>give a reason</b>", html)
        self.assertIn("<ul><li>one</li><li>two</li></ul><ol><li>first</li></ol>", html)
        self.assertIn('<a href="/staff/rules">rules</a>', html)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", html)
        self.assertNotIn('href="javascript', html)


class StaffPagesTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = PanelDB(":memory:")
        for name, role in (("boss", "manager"), ("senior", "owner"), ("adam", "admin"), ("mo", "moderator")):
            self.db.add_user(name, auth.hash_password(f"{name}-password"), role)
        self.data = Path(tempfile.mkdtemp())
        config = PanelConfig(database=":memory:", cookie_secure=False, servers=[ServerConfig("one", "One")],
                             oyb_data=str(self.data))
        self.app = create_app(config, self.db, ServerManager(config, self.db), start_manager=False)
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def login(self, who):
        self.client.session.cookie_jar.clear()
        await self.client.post("/login", data={"username": who, "password": f"{who}-password"})
        for user in self.db.users():
            self.db.write("UPDATE users SET toured = 99, manage_toured = 99 WHERE id = ?", user["id"])
        page = await (await self.client.get("/account")).text()
        return re.search(r'name="csrf" value="([^"]+)"', page).group(1)

    async def test_notices_pop_up_once_for_the_people_they_are_for(self):
        token = await self.login("boss")
        await self.client.post("/staff/notices", data={"csrf": token, "title": "Admins meeting", "body": "Friday **8pm**",
                                                        "audience": "admin"})
        await self.client.post("/staff/notices", data={"csrf": token, "title": "Everyone", "body": "Hello", "audience": "moderator"})
        token = await self.login("mo")
        page = await (await self.client.get("/players")).text()
        self.assertIn("Everyone", page)
        self.assertNotIn("Admins meeting", page)          # not for moderators
        everyone = self.db.all("SELECT id FROM staff_notices WHERE title = 'Everyone'")[0]["id"]
        reply = await self.client.post(f"/staff/notices/{everyone}/read", data={"csrf": token, "back": "/players"},
                                       allow_redirects=False)
        self.assertEqual(reply.headers["Location"], "/players")
        self.assertNotIn("notice-card", await (await self.client.get("/players")).text())

        await self.login("adam")
        page = await (await self.client.get("/players")).text()
        self.assertIn("Admins meeting", page)
        self.assertIn("1 more after this", page)
        self.assertIn("<b>8pm</b>", page)
        # Moderators can't post or see who has read them.
        await self.login("mo")
        self.assertEqual((await self.client.get("/staff/notices")).status, 403)

        token = await self.login("boss")
        page = await (await self.client.get("/staff/notices")).text()
        self.assertIn("2 of 4 read", page)                # Everyone: boss posted it, mo read it
        self.assertIn("1 of 3 read", page)                # Admins meeting: admin, senior, manager
        self.assertNotIn("notice-card", page)             # nobody gets their own notice
        meeting = self.db.all("SELECT id FROM staff_notices WHERE title = 'Admins meeting'")[0]["id"]
        await self.client.post(f"/staff/notices/{meeting}/end", data={"csrf": token})
        await self.login("senior")
        page = await (await self.client.get("/players")).text()
        self.assertNotIn("Admins meeting", page)

    async def test_rules_everyone_reads_and_managers_change(self):
        await self.login("mo")
        self.assertIn("No staff rules have been written yet", await (await self.client.get("/staff/rules")).text())
        self.assertEqual((await self.client.post("/staff/rules", data={"csrf": "x", "body": "x"})).status, 403)
        token = await self.login("boss")
        await self.client.post("/staff/rules", data={"csrf": token, "body": "# Bans\n- Always give a reason",
                                                      "what": "Added the ban rule", "tell": "1"})
        await self.login("mo")
        page = await (await self.client.get("/staff/rules")).text()
        self.assertIn("<h3>Bans</h3>", page)
        self.assertIn("The staff rules have changed", page)      # the pop-up
        self.assertIn("Added the ban rule", page)
        self.assertNotIn("?edit=1", page)

    async def test_activity_shows_who_is_busy_and_who_is_quiet(self):
        await self.login("adam")
        await self.client.get("/players")
        self.db.log("adam", "ban", target="Cheater")
        self.db.log("adam", "ban", target="Other")
        self.db.log("adam", "kick", target="Loud")
        self.db.log("adam", "restart through AMP")
        self.assertEqual((await self.client.get("/staff/activity")).status, 403)
        await self.login("boss")
        page = await (await self.client.get("/staff/activity?days=7")).text()
        rows = re.findall(r"<tr[^>]*>\s*<td>.*?</tr>", page, re.S)
        self.assertIn("adam", rows[0])                     # busiest first
        cells = re.findall(r'<td class="num[^"]*"[^>]*>(\d+)</td>', rows[0])
        self.assertEqual(cells[:4], ["1", "2", "1", "0"])  # days on, bans, kicks, warnings
        self.assertIn("Quiet", next(r for r in rows if ">mo<" in r))

    async def test_a_failed_login_or_a_plain_login_is_not_activity(self):
        await self.login("boss")
        self.db.log("mo", "login failed", ok=False)
        page = await (await self.client.get("/staff/activity?days=7")).text()
        rows = re.findall(r"<tr[^>]*>\s*<td>.*?</tr>", page, re.S)
        self.assertIn("Quiet", next(r for r in rows if ">mo<" in r))
        boss = next(r for r in rows if ">boss<" in r)
        self.assertRegex(boss, r'data-label="Other">0<')

    def bot_links(self, rows, names=()):
        links = sqlite3.connect(self.data / "account_links.sqlite3")
        links.execute("CREATE TABLE account_links (guild INTEGER, discord_id INTEGER, identity TEXT, linked_at REAL,"
                      " verified_by TEXT)")
        links.execute("CREATE TABLE link_requests (token TEXT, guild INTEGER, discord_id INTEGER, identity TEXT, name TEXT,"
                      " status TEXT, created REAL, reviewer INTEGER, discord_name TEXT)")
        links.executemany("INSERT INTO account_links VALUES (1, ?, ?, ?, 'test')", rows)
        links.executemany("INSERT INTO link_requests VALUES ('t', 1, ?, '', '', 'done', 1, NULL, ?)", names)
        links.commit()
        links.close()

    async def test_admins_link_to_their_game_accounts_through_discord(self):
        t = int(time.time())
        pc, xbox, other = "a" * 32, "b" * 32, "c" * 32
        for identity, name in ((pc, "Adam PC"), (xbox, "Adam Xbox"), (other, "Someone")):
            self.db.write("INSERT INTO players VALUES (?, ?, ?, ?, 'one')", identity, name, t, t - 60)
        self.db.add_game_players("one", "logs_1", t - 3600, [{"identity": xbox, "name": "Adam Xbox", "first": 0, "last": 7200,
                                 "kills": 1, "deaths": 0, "rifle": 0, "heads": 0, "long": 0, "metres": 0, "measured": 0}])
        self.bot_links([(555000000000000001, pc, 1), (555000000000000001, xbox, 2)], [(555000000000000001, "adam#1")])
        adam = next(u for u in self.db.users() if u["username"] == "adam")
        token = await self.login("boss")
        await self.client.post(f"/users/{adam['id']}", data={"csrf": token, "action": "game", "player": "adam pc"})
        adam = self.db.user(adam["id"])
        self.assertEqual((adam["game_identity"], adam["discord_id"]), (pc, "555000000000000001"))
        page = await (await self.client.get("/users")).text()
        self.assertIn("Adam PC</a>, <a", page)
        self.assertIn("Adam Xbox", page)                    # the other platform, through Discord
        self.assertIn("Discord adam#1", page)
        activity = await (await self.client.get("/staff/activity")).text()
        row = next(r for r in re.findall(r"<tr[^>]*>\s*<td>.*?</tr>", activity, re.S) if ">adam<" in r)
        self.assertIn("2.0h", row)
        # A Discord ID pasted on its own works too; Unlink clears it.
        await self.client.post(f"/users/{adam['id']}", data={"csrf": token, "action": "game", "player": "555000000000000001"})
        self.assertEqual(self.db.user(adam["id"])["discord_id"], "555000000000000001")
        await self.client.post(f"/users/{adam['id']}", data={"csrf": token, "action": "game", "clear": "1"})
        self.assertEqual((self.db.user(adam["id"])["discord_id"], self.db.user(adam["id"])["game_identity"]), ("", ""))
        # Moderators can't link anyone.
        token = await self.login("mo")
        self.assertEqual((await self.client.post(f"/users/{adam['id']}", data={"csrf": token, "action": "game",
                                                                                "player": "someone"})).status, 403)

    async def test_pages_you_cannot_open_say_so_in_the_panel(self):
        await self.login("mo")
        browser = {"Accept": "text/html,application/xhtml+xml"}
        refused = await self.client.get("/audit", headers=browser)
        page = await refused.text()
        self.assertEqual(refused.status, 403)
        self.assertIn("You do not have permission for that.", page)
        self.assertIn('class="bar"', page)
        missing = await self.client.get("/no-such-page", headers=browser)
        self.assertEqual((missing.status, "There's no page at this address." in (await missing.text()).replace("&#39;", "'")), (404, True))
        self.assertNotIn("<html", await (await self.client.get("/audit")).text())     # scripts still get plain words
        guide = await (await self.client.get("/guide/dashboard")).text()
        self.assertNotIn('href="/guide/settings"', guide)

    async def test_monitor_opens_for_a_server_with_no_readings_yet(self):
        await self.login("mo")
        self.assertEqual((await self.client.get("/server/one/monitor")).status, 200)


if __name__ == "__main__":
    unittest.main()
