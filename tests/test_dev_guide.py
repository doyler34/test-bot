import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord


class Target(SimpleNamespace):
    __hash__ = object.__hash__

from bot.discord import look
from bot.discord.dev_guide import AI_FILE, CARDS, OPEN_FOR, PAGES, PARTS, PATH, DevGuide, guide_card, lock, note_opened, opened, page, tell
from bot.storage.notification_store import NotificationStore


class DevGuideTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.channel = Mock(spec=discord.TextChannel)
        self.channel.name = "dev"
        self.history = []
        self.channel.history = Mock(side_effect=lambda limit: self.replay())
        self.channel.send = AsyncMock(side_effect=self.posted)
        self.channel.overwrites = {}
        self.channel.edit = AsyncMock(side_effect=lambda overwrites, reason: setattr(self.channel, "overwrites", overwrites))
        self.everyone, self.me = Target(name="@everyone"), Target(name="bot")
        self.dev = Target(name="OYB Dev")
        guild = SimpleNamespace(id=1, get_channel=Mock(return_value=self.channel), fetch_channel=AsyncMock(),
                                roles=[self.everyone, self.dev], default_role=self.everyone, me=self.me,
                                create_role=AsyncMock())
        self.guild = guild
        self.bot = SimpleNamespace(user=SimpleNamespace(id=5), config=SimpleNamespace(guild_id=1),
                                   get_guild=Mock(return_value=guild), wait_until_ready=AsyncMock(),
                                   store=Mock())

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

    async def test_one_message_with_a_button_per_page_and_a_restart_posts_nothing_new(self):
        with patch("bot.discord.dev_guide.dev_channel_id", return_value=99):
            await DevGuide(self.bot).run()
            await DevGuide(self.bot).run()
        self.channel.send.assert_awaited_once()
        self.history[0].edit.assert_not_awaited()
        view = self.channel.send.await_args.kwargs["view"]
        self.assertIn("start here", look.view_text(view))
        ids = [item.custom_id for item in view.walk_children() if isinstance(item, discord.ui.Button)]
        self.assertEqual(ids, [f"oyb:dev:{key}" for key in (*PAGES, "guide")])

    async def test_the_old_separate_cards_are_taken_down(self):
        for mark in (7124, 7125, 7126):
            await self.posted(page(mark, marker=mark))
        old = list(self.history)
        for message in old:
            message.delete = AsyncMock()
        with patch("bot.discord.dev_guide.dev_channel_id", return_value=99):
            await DevGuide(self.bot).run()
        for message in old:
            message.delete.assert_awaited_once()

    async def test_a_button_shows_its_page_only_to_whoever_pressed_it(self):
        reply = AsyncMock()
        press = SimpleNamespace(type=discord.InteractionType.component, data={"custom_id": "oyb:dev:mods"},
                                response=SimpleNamespace(send_message=reply))
        self.assertTrue(await DevGuide(self.bot).handle(press))
        self.assertTrue(reply.await_args.kwargs["ephemeral"])
        self.assertIn("Unlisted", look.view_text(reply.await_args.kwargs["view"]))
        other = SimpleNamespace(type=discord.InteractionType.component, data={"custom_id": "oyb:w:link"})
        self.assertFalse(await DevGuide(self.bot).handle(other))

    async def press(self, key):
        reply = AsyncMock()
        press = SimpleNamespace(type=discord.InteractionType.component, data={"custom_id": f"oyb:dev:{key}"},
                                response=SimpleNamespace(send_message=reply))
        self.assertTrue(await DevGuide(self.bot).handle(press))
        self.assertTrue(reply.await_args.kwargs["ephemeral"])
        return reply.await_args

    @staticmethod
    def keys(view):
        return [i.custom_id.split(":")[-1] for i in view.walk_children() if isinstance(i, discord.ui.Button)]

    async def test_next_walks_the_whole_learn_path_in_order(self):
        self.assertEqual(self.keys((await self.press("learn")).kwargs["view"]), list(PARTS))
        order = list(PATH)
        for key, after in zip(order, order[1:] + [None]):
            keys = self.keys((await self.press(key)).kwargs["view"])
            self.assertEqual([k for k in keys if k in PATH], [after] if after else [])
            self.assertIn("learn", keys)

    async def test_the_ai_file_is_handed_out(self):
        self.assertIn("file", self.keys(opened("setup")))
        self.assertTrue(AI_FILE.is_file())
        self.assertEqual((await self.press("file")).kwargs["file"].filename, "AGENTS.md")

    async def test_the_guide_opens_for_the_dev_role_only(self):
        opened_window = SimpleNamespace(resource=SimpleNamespace(id="i-1"))
        response = SimpleNamespace(launch_activity=AsyncMock(return_value=opened_window), send_message=AsyncMock())
        press = SimpleNamespace(type=discord.InteractionType.component, data={"custom_id": "oyb:dev:guide"},
                                response=response, user=SimpleNamespace(roles=[self.everyone]))
        with tempfile.TemporaryDirectory() as root, \
                patch("bot.discord.dev_guide.panel_bridge", return_value=str(Path(root, "panel_bridge.json"))):
            noted = Path(root, "dev_guide_open.json")
            await DevGuide(self.bot).handle(press)
            response.launch_activity.assert_not_awaited()
            self.assertTrue(response.send_message.await_args.kwargs["ephemeral"])
            press.user.roles.append(self.dev)
            response.launch_activity.side_effect = discord.HTTPException(Mock(status=400, reason="no"), "not an activity")
            await DevGuide(self.bot).handle(press)
            self.assertFalse(noted.exists())
            response.launch_activity.side_effect = None
            await DevGuide(self.bot).handle(press)
            self.assertEqual(list(json.loads(noted.read_text())), ["i-1"])
            note_opened("i-2", now=json.loads(noted.read_text())["i-1"] + OPEN_FOR + 1)
            self.assertEqual(list(json.loads(noted.read_text())), ["i-2"])

    async def test_a_changed_guide_tags_the_named_people_once(self):
        with tempfile.TemporaryDirectory() as root:
            store = NotificationStore(Path(root, "state.sqlite3"))
            self.addCleanup(store.close)
            channel = SimpleNamespace(send=AsyncMock())
            with patch("bot.discord.dev_guide.dev_update_pings", return_value=[]):
                await tell(channel, store, 1)
            channel.send.assert_not_awaited()
            with patch("bot.discord.dev_guide.dev_update_pings", return_value=[11, 22]):
                await tell(channel, store, 1)
                await tell(channel, store, 1)
                channel.send.assert_awaited_once()
                sent = channel.send.await_args.kwargs
                self.assertIn("<@11> <@22>", look.view_text(sent["view"]))
                self.assertIn("guide is ready", look.view_text(sent["view"]))
                self.assertEqual([who.id for who in sent["allowed_mentions"].users], [11, 22])
                with patch("bot.discord.dev_guide.version", return_value="changed"):
                    await tell(channel, store, 1)
            self.assertEqual(channel.send.await_count, 2)
            self.assertIn("has been updated", look.view_text(channel.send.await_args.kwargs["view"]))

    async def test_only_the_dev_role_and_the_bot_can_see_the_channel(self):
        self.channel.overwrites = {Target(name="Staff"): discord.PermissionOverwrite(view_channel=True)}
        await lock(self.guild, self.channel)
        shown = self.channel.overwrites
        self.assertEqual(set(shown), {self.everyone, self.dev, self.me})
        self.assertFalse(shown[self.everyone].view_channel)
        self.assertTrue(shown[self.dev].view_channel)
        self.assertTrue(shown[self.me].view_channel)
        await lock(self.guild, self.channel)
        self.channel.edit.assert_awaited_once()          # already right, so left alone
        self.guild.create_role.assert_not_awaited()

    async def test_the_role_is_made_when_missing(self):
        self.guild.roles = [self.everyone]
        self.guild.create_role.return_value = self.dev
        await lock(self.guild, self.channel)
        self.assertEqual(self.guild.create_role.await_args.kwargs["name"], "OYB Dev")
        self.assertFalse(self.guild.create_role.await_args.kwargs["permissions"].value)
        self.assertTrue(self.channel.overwrites[self.dev].view_channel)

    async def test_a_failed_lock_still_posts_the_guide(self):
        self.channel.edit.side_effect = discord.Forbidden(Mock(status=403, reason="no"), "missing perms")
        with patch("bot.discord.dev_guide.dev_channel_id", return_value=99):
            await DevGuide(self.bot).run()
        self.channel.send.assert_awaited_once()

    async def test_nothing_happens_without_a_channel(self):
        with patch("bot.discord.dev_guide.dev_channel_id", return_value=None):
            await DevGuide(self.bot).run()
        self.bot.wait_until_ready.assert_not_awaited()

    async def test_cards_fit_discord_and_use_their_own_markers(self):
        used = set()
        for path in Path("bot").rglob("*.py"):
            if path.name != "dev_guide.py":
                used |= {int(n) for n in re.findall(r"\b(7[01]\d\d)\b", path.read_text())}
        views = [guide_card()] + [opened(key) for key in (*PAGES, *PATH)]
        for mark, *_ in CARDS:
            self.assertNotIn(mark, used)
        for view in views:
            self.assertLessEqual(len(look.view_text(view)), look.TEXT_LIMIT)
        text = " ".join(look.view_text(view) for view in views)
        self.assertIn("Unlisted", text)
        self.assertIn("panel", text.lower())


if __name__ == "__main__":
    unittest.main()
