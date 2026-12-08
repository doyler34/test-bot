import os
import unittest
from unittest.mock import patch

from bot import config


class SettingsTests(unittest.TestCase):
    def test_settings_are_read_live(self):
        with patch.dict(os.environ, {"STAFF_ALERT_CHANNEL_ID": "123"}):
            self.assertEqual(config.staff_alert_channel_id(), 123)
            os.environ["STAFF_ALERT_CHANNEL_ID"] = "456"            # picked in OYB Control while running
            self.assertEqual(config.staff_alert_channel_id(), 456)
        with patch.dict(os.environ, {"STAFF_ALERT_CHANNEL_ID": ""}):
            self.assertIsNone(config.staff_alert_channel_id())

    def test_defaults_and_lists(self):
        with patch.dict(os.environ, {"PLAYTIME_DB": "", "BAN_TICKET_CATEGORY": " 11, x ,22 ", "RANK_ANNOUNCEMENTS": ""}):
            self.assertEqual(config.playtime_db(), "data/playtime.sqlite3")
            self.assertEqual(config.ban_ticket_categories(), [11, 22])
            self.assertTrue(config.rank_announcements_enabled())
        with patch.dict(os.environ, {"RANK_ANNOUNCEMENTS": "Off", "STAT_LABEL_SERVER_2": " 3x Everon "}):
            self.assertFalse(config.rank_announcements_enabled())
            self.assertEqual(config.stat_label("server-2"), "3x Everon")

    def test_bad_values_are_named_at_start_up(self):
        bad = {"LINK_REVIEW_CHANNEL_ID": "#links", "MORTAR_WEB_PORT": "80a", "PLAYTIME_ENABLED": "maybe",
               "BAN_TICKET_CATEGORY": "1,two"}
        with patch.dict(os.environ, bad), self.assertLogs("reforger.config", "WARNING") as logs:
            problems = config.check_settings()
        self.assertEqual(len(problems), 4)
        self.assertIn("LINK_REVIEW_CHANNEL_ID='#links' is not a Discord ID", logs.output[0])
        with patch.dict(os.environ, {"LINK_REVIEW_CHANNEL_ID": "123", "PLAYTIME_ENABLED": "true"}):
            self.assertFalse([p for p in config.settings_problems() if "LINK_REVIEW" in p or "PLAYTIME" in p])


if __name__ == "__main__":
    unittest.main()
