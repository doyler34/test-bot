import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from bot import core
from bot.core import Feature, OybBot
from bot.discord.server_notifications import OLD_LAYOUT_GONE, NotificationBot
from bot.notification_config import NotificationConfig, Server


class Job:
    def __init__(self, fails=0):
        self.fails, self.runs, self.closed = fails, 0, 0

    async def run(self):
        self.runs += 1
        if self.runs <= self.fails:
            raise RuntimeError("boom")
        await asyncio.Event().wait()

    async def close(self):
        self.closed += 1


class FeatureTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = OybBot(1)
        self.addAsyncCleanup(self.bot.close)

    async def test_a_crashed_feature_starts_again_and_the_others_keep_going(self):
        broken, fine = Job(fails=1), Job()
        self.bot.feature("broken", owner=broken, job="run")
        self.bot.feature("fine", owner=fine, job="run")
        with patch.object(core, "RESTART_AFTER", 0), self.assertLogs("reforger.core", "ERROR") as logs:
            self.bot.start_features()
            for _ in range(10):
                await asyncio.sleep(0)
        self.assertIn("broken stopped with an error", logs.output[0])
        self.assertEqual((broken.runs, fine.runs), (2, 1))
        self.assertTrue(all(not f.task.done() for f in self.bot.features))

    async def test_closing_closes_each_feature_once(self):
        job = Job()
        self.bot.feature("board", owner=job, job="run", close="close")
        await self.bot.load_features()
        self.bot.start_features()
        await asyncio.sleep(0)
        await self.bot.close()
        self.assertEqual(job.closed, 1)
        self.assertTrue(self.bot.features[0].task.cancelled())

    async def test_events_are_listened_to_while_the_cog_is_loaded(self):
        seen = AsyncMock()
        self.bot.feature("xp", events={"on_message": seen})
        await self.bot.load_features()
        self.assertIn(seen, self.bot.extra_events["on_message"])
        await self.bot.remove_cog("xp")
        self.assertNotIn(seen, self.bot.extra_events.get("on_message", []))

    async def test_switched_off_features_lose_their_job_and_command(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        config = NotificationConfig("token", 1, (Server("server-1", "S", "server-1", "/logs", "x", "y"),),
                                    str(Path(tmp.name) / "state.sqlite3"))
        with patch.dict(os.environ, {"BOT_FEATURES_OFF": "mortar, Heli_Board"}):
            bot = NotificationBot(config)
        try:
            await bot.load_features()
            names = [f.name for f in bot.features]
            self.assertNotIn("mortar", names)
            self.assertNotIn("heli_board", names)
            self.assertIn("ranks", names)
            self.assertIsNone(bot.tree.get_command("mortar", guild=bot.guild_object))
            self.assertIsNotNone(bot.tree.get_command("rank", guild=bot.guild_object))
        finally:
            await bot.close()
            bot.store.close()
            bot.account_links.close()


class OldLayoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_old_layout_clean_up_stops_once_nothing_is_left(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        config = NotificationConfig("token", 1, (Server("server-1", "S", "server-1", "/logs", "x", "y"),),
                                    str(Path(tmp.name) / "state.sqlite3"))
        bot = NotificationBot(config)
        guild = SimpleNamespace(fetch_channels=AsyncMock(return_value=[]), channels=[])
        try:
            with patch("bot.discord.server_layout.cleanup_legacy_layout", AsyncMock(return_value=False)) as clean, \
                    patch("bot.discord.server_layout.remove_timer_categories", AsyncMock(return_value=True)):
                await bot.retire_old_layout(guild)
                self.assertIsNone(bot.store.channel(OLD_LAYOUT_GONE))   # something kept: try again later
                clean.return_value = True
                await bot.retire_old_layout(guild)
                self.assertIsNotNone(bot.store.channel(OLD_LAYOUT_GONE))
                await bot.retire_old_layout(guild)
                self.assertEqual(clean.await_count, 2)                  # never again once done
        finally:
            await bot.close()
            bot.store.close()
            bot.account_links.close()


if __name__ == "__main__":
    unittest.main()
