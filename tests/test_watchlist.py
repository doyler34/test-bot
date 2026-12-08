"""The watch list's join alerts, and the kick or ban once someone has enough warnings."""
import json
import unittest
from unittest import mock

from bot.discord import welcome_doc
from panel.alerts import Alerts
from panel.config import PanelConfig, ServerConfig
from panel.db import PanelDB
from panel.servers import ServerManager

BUFORD = "4bd39e3d-a6e3-4090-a338-00e1dc08ca69"


class QuietAlerts(Alerts):
    def __init__(self):
        super().__init__("")

    def send(self, *args, **kwargs):
        pass


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = PanelDB(":memory:")
        self.addCleanup(self.db.close)
        self.manager = ServerManager(PanelConfig(servers=[ServerConfig("one", "Server 1")]), self.db,
                                     alerts=QuietAlerts())
        self.state = self.manager.states["one"]
        self.state.players = [{"id": "7", "identity": BUFORD, "name": "Buford"}]
        self.kicked = []

        async def kick(server_id, player_id):
            self.kicked.append(player_id)
            return "ok"
        self.manager.kick = kick
        self.manager.push_ban = mock.AsyncMock(return_value={})

    def settings(self, **extra):
        self.db.publish_discord_doc("staffalerts", json.dumps({"on": True, "count": 3, "seconds": 60, **extra}), "gaz")


class WatchList(Base):
    async def test_a_watched_player_joining_is_a_staff_alert_once(self):
        self.db.watch(BUFORD, "Buford", "check for ESP", "gaz")
        await self.manager.enforce_ip_bans(self.state)
        await self.manager.enforce_ip_bans(self.state)
        alerts = self.db.staff_alerts()
        self.assertEqual([a["title"] for a in alerts], ["Watched player joined Server 1"])
        self.assertIn("**Buford** joined Server 1. On the watch list, added by gaz: check for ESP", alerts[0]["text"])

    async def test_nobody_watched_or_switched_off_is_quiet(self):
        await self.manager.enforce_ip_bans(self.state)
        self.db.watch(BUFORD, "Buford", "", "gaz")
        self.settings(watch_on=False)
        self.state.evasion_checked.clear()
        await self.manager.enforce_ip_bans(self.state)
        self.assertEqual(self.db.staff_alerts(), [])

    def test_taking_someone_off(self):
        self.db.watch(BUFORD, "Buford", "", "gaz")
        self.db.unwatch(BUFORD)
        self.assertIsNone(self.db.watched(BUFORD))
        self.assertEqual(self.db.watchlist(), [])


class WarningLimits(Base):
    def warn(self, n=1):
        for _ in range(n):
            self.db.add_warning(BUFORD, "Buford", "gaz", "")

    async def test_off_by_default(self):
        self.warn(5)
        self.assertEqual(await self.manager.warning_limits(BUFORD, "Buford"), "")
        self.assertEqual(self.kicked, [])

    async def test_kick_then_ban(self):
        self.settings(warn_kick=2, warn_ban=3, warn_ban_length=0)
        self.warn()
        self.assertEqual(await self.manager.warning_limits(BUFORD, "Buford"), "")
        self.warn()
        self.assertEqual(await self.manager.warning_limits(BUFORD, "Buford"), "kick")
        self.assertEqual(self.kicked, ["7"])
        self.warn()
        self.assertEqual(await self.manager.warning_limits(BUFORD, "Buford"), "ban")
        ban = self.db.active_ban(BUFORD)
        self.assertEqual((ban["reason"], ban["expires_at"]), ("3 warnings (automatic ban)", None))
        self.assertEqual([a["title"] for a in self.db.staff_alerts()][:2],
                         ["Auto-banned for warnings", "Auto-kicked for warnings"])

    async def test_taken_back_warnings_and_admins_do_not_count(self):
        self.settings(warn_kick=2)
        self.warn(2)
        first = self.db.warnings(BUFORD)[0]["id"]
        self.db.withdraw_warning(first, "gaz")
        self.assertEqual(await self.manager.warning_limits(BUFORD, "Buford"), "")
        self.warn()
        self.db.set_staff(BUFORD, "gaz", True)
        self.assertEqual(await self.manager.warning_limits(BUFORD, "Buford"), "")


class Settings(unittest.TestCase):
    def test_limits_are_checked(self):
        doc, problems = welcome_doc.check_staffalerts({"warn_kick": "3", "warn_ban": "2", "watch_on": False})
        self.assertEqual((doc["warn_kick"], doc["warn_ban"], doc["watch_on"]), (3, 2, False))
        self.assertIn("The ban for warnings has to be at more than the kick, or there'd be no kick first.", problems)
        doc, _ = welcome_doc.check_staffalerts({})
        self.assertEqual((doc["warn_kick"], doc["warn_ban"], doc["watch_on"]), (0, 0, True))
