import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

from bot.discord import look
from bot.discord.dev_guide import CARDS, DevGuide, cards


class DevGuideTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.channel = Mock(spec=discord.TextChannel)
        self.channel.name = "dev"
        self.history = []
        self.channel.history = Mock(side_effect=lambda limit: self.replay())
        self.channel.send = AsyncMock(side_effect=self.posted)
        guild = SimpleNamespace(get_channel=Mock(return_value=self.channel), fetch_channel=AsyncMock())
        self.bot = SimpleNamespace(user=SimpleNamespace(id=5), config=SimpleNamespace(guild_id=1),
                                   get_guild=Mock(return_value=guild), wait_until_ready=AsyncMock())

    def replay(self):
        async def cursor():
            for message in list(reversed(self.history)):
                yield message
        return cursor()

    async def posted(self, view, **_):
        message = SimpleNamespace(author=SimpleNamespace(id=5), embeds=[], content="",
                                  components=look.parsed(view), edit=AsyncMock())
        self.history.append(message)
        return message

    async def test_each_card_is_posted_once_and_a_restart_posts_nothing_new(self):
        with patch("bot.discord.dev_guide.dev_channel_id", return_value=99):
            await DevGuide(self.bot).run()
            self.assertEqual(self.channel.send.await_count, len(CARDS))
            await DevGuide(self.bot).run()
        self.assertEqual(self.channel.send.await_count, len(CARDS))
        for message in self.history:
            message.edit.assert_not_awaited()
        self.assertIn("start here", look.message_text(self.history[0]))

    async def test_nothing_happens_without_a_channel(self):
        with patch("bot.discord.dev_guide.dev_channel_id", return_value=None):
            await DevGuide(self.bot).run()
        self.bot.wait_until_ready.assert_not_awaited()

    async def test_cards_fit_discord_and_use_their_own_markers(self):
        used = set()
        for path in Path("bot").rglob("*.py"):
            if path.name != "dev_guide.py":
                used |= {int(n) for n in re.findall(r"\b(7[01]\d\d)\b", path.read_text())}
        for mark, view in cards():
            self.assertNotIn(mark, used)
            self.assertLessEqual(len(look.view_text(view)), look.TEXT_LIMIT)
        text = " ".join(look.view_text(view) for _, view in cards())
        self.assertIn("Unlisted", text)
        self.assertIn("panel", text.lower())


if __name__ == "__main__":
    unittest.main()
