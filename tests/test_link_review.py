import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from bot.storage.account_links import AccountLinks
import bot.discord.link_review as link_review
from bot.discord import look
from bot.discord.link_review import (AdminPanelView, ReviewButtons, TOKEN_PREFIX,
                                     HANDLED_MARKER, CONTROL_MARKER, post_request_alert, prune_handled)

IDENT = "11111111-2222-3333-4444-555555555555"


class FakeChannel:
    def __init__(self):
        self.sent = []

    async def send(self, **kwargs):
        self.sent.append(kwargs)
        return SimpleNamespace(id=1, **kwargs)


class Role:
    def __init__(self, id):
        self.id = id
        self.mention = f"<@&{id}>"


class Guild:
    def __init__(self, id, channel=None, role=None):
        self.id, self._channel, self._role = id, channel, role

    def get_channel(self, id):
        return self._channel

    def get_role(self, id):
        return self._role


def interaction(*, admin=True, user=99, embeds=None, guild=None):
    return SimpleNamespace(
        guild_id=1, guild=guild,
        user=SimpleNamespace(id=user),
        permissions=discord.Permissions(manage_guild=True) if admin else discord.Permissions.none(),
        message=SimpleNamespace(embeds=embeds or [], edit=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
        response=SimpleNamespace(edit_message=AsyncMock(), send_message=AsyncMock(),
                                 defer=AsyncMock(), is_done=lambda: False))


def alert_embed(token):
    embed = discord.Embed(description="x")
    embed.set_footer(text=TOKEN_PREFIX + token)
    return embed


class FakeMsg:
    def __init__(self, id, author_id, footer, kind=discord.MessageType.default):
        self.id = id
        self.author = SimpleNamespace(id=author_id)
        e = discord.Embed(description="x")
        e.set_footer(text=footer)
        self.embeds = [e] if footer else []
        self.type = kind
        self.pinned = False
        self.deleted = False

    async def delete(self):
        self.deleted = True


class HistoryChannel:
    def __init__(self, messages):
        self.messages = messages

    async def history(self, limit=None, before=None):
        for m in self.messages:
            yield m


class PruneTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.links = AccountLinks(Path(self.tmp.name) / "l.db")
        self.links.save_review_settings(1, channel=42, control=7)
        self.bot = SimpleNamespace(account_links=self.links, user=SimpleNamespace(id=500))

    async def asyncTearDown(self):
        self.links.close()
        self.tmp.cleanup()

    async def test_removes_handled_keeps_pending_control_and_others(self):
        handled = FakeMsg(1, 500, HANDLED_MARKER)
        pending = FakeMsg(2, 500, TOKEN_PREFIX + "abc")
        control = FakeMsg(7, 500, CONTROL_MARKER)
        foreign = FakeMsg(3, 999, HANDLED_MARKER)  # another user's message
        automatic = FakeMsg(4, 500, link_review.AUTO_LINK_MARKER)
        pin_notice = FakeMsg(5, 500, None, discord.MessageType.pins_add)
        panel = FakeMsg(6, 500, link_review.AUTO_LINK_MARKER)
        panel.pinned = True                       # pinned, even under an old id, is never cleared
        channel = HistoryChannel([handled, pending, control, foreign, automatic, pin_notice, panel])
        guild = SimpleNamespace(id=1, get_channel=lambda i: channel)
        with patch.object(link_review.discord, "TextChannel", HistoryChannel):
            removed = await prune_handled(self.bot, guild)
        self.assertEqual(removed, 2)
        self.assertTrue(handled.deleted and automatic.deleted)
        self.assertFalse(pin_notice.deleted or panel.deleted)
        self.assertFalse(pending.deleted)
        self.assertFalse(control.deleted)
        self.assertFalse(foreign.deleted)


class ReviewSettingsTests(unittest.TestCase):
    def test_partial_update_keeps_other_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            links = AccountLinks(Path(tmp) / "l.db")
            try:
                links.save_review_settings(1, channel=10, reviewer_role=20)
                links.save_review_settings(1, control=30)  # partial: only control
                cfg = links.review_settings(1)
                self.assertEqual((cfg["channel"], cfg["control"], cfg["reviewer_role"]), (10, 30, 20))
            finally:
                links.close()


class AlertTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.links = AccountLinks(Path(self.tmp.name) / "links.db")
        self.token = self.links.submit(1, 10, IDENT, "Player One", "CoolNickname")
        self.links.save_review_settings(1, channel=42, reviewer_role=555)
        self.channel = FakeChannel()
        self.role = Role(555)
        self.bot = SimpleNamespace(account_links=self.links, config=SimpleNamespace(guild_id=1))
        self.tc = patch.object(link_review.discord, "TextChannel", FakeChannel)
        self.tc.start()

    async def asyncTearDown(self):
        self.tc.stop()
        self.links.close()
        self.tmp.cleanup()

    async def test_alert_carries_token_and_pings_reviewer_role(self):
        await post_request_alert(self.bot, Guild(1, self.channel, self.role), self.token)
        self.assertEqual(len(self.channel.sent), 1)
        sent = self.channel.sent[0]
        text = look.view_text(sent["view"])
        self.assertEqual(look.first_line(sent["view"]), "<@&555>")
        self.assertEqual(link_review.token_of(SimpleNamespace(embeds=[], components=look.parsed(sent["view"]))), self.token)
        self.assertIn("Player One", text)
        self.assertIn("CoolNickname", text)  # Discord name, not just the ID
        self.assertEqual(sent["allowed_mentions"].roles, [self.role])

    async def test_approving_a_card_closes_it_without_buttons_or_token(self):
        await post_request_alert(self.bot, Guild(1, self.channel, self.role), self.token)
        posted = look.parsed(self.channel.sent[0]["view"])
        i = interaction()
        i.message = SimpleNamespace(embeds=[], components=posted, edit=AsyncMock())
        await ReviewButtons(self.bot)._decide(i, True)
        self.assertEqual(self.links.lookup(1, 10), IDENT)
        closed = i.response.edit_message.await_args.kwargs["view"]
        text = look.view_text(closed)
        self.assertIn("**✅ Approved** · by <@99>", text)
        self.assertNotIn(self.token, text)
        self.assertNotIn("<@&555>", text)
        self.assertFalse(any(isinstance(c, discord.ui.Button) for c in closed.walk_children()))
        self.assertEqual(link_review.footnote(SimpleNamespace(embeds=[], components=look.parsed(closed))), HANDLED_MARKER)

    async def test_no_channel_configured_is_safe(self):
        # guild 2 has no saved review settings -> nothing is sent, no error.
        await post_request_alert(self.bot, Guild(2, self.channel, self.role), "missing")
        self.assertEqual(len(self.channel.sent), 0)

    async def test_approve_button_links_the_account(self):
        i = interaction(embeds=[alert_embed(self.token)])
        await ReviewButtons(self.bot)._decide(i, True)
        self.assertEqual(self.links.lookup(1, 10), IDENT)
        i.response.edit_message.assert_awaited()

    async def test_reject_button_leaves_unlinked(self):
        i = interaction(embeds=[alert_embed(self.token)])
        await ReviewButtons(self.bot)._decide(i, False)
        self.assertIsNone(self.links.lookup(1, 10))

    async def test_non_admin_cannot_decide(self):
        i = interaction(admin=False, embeds=[alert_embed(self.token)])
        await ReviewButtons(self.bot)._decide(i, True)
        i.response.send_message.assert_awaited()  # denied
        self.assertIsNone(self.links.lookup(1, 10))

    async def test_already_handled_request_disables_buttons(self):
        first = interaction(embeds=[alert_embed(self.token)])
        await ReviewButtons(self.bot)._decide(first, True)  # approve once
        second = interaction(embeds=[alert_embed(self.token)])
        await ReviewButtons(self.bot)._decide(second, True)  # same token again
        second.response.send_message.assert_awaited()  # "already handled" message
        second.message.edit.assert_awaited()  # buttons removed

    async def test_unapprovable_request_is_auto_rejected_and_the_member_told(self):
        # The game account belongs to somebody else, so this request can never
        # be approved. It closes itself rather than sitting in the queue.
        self.links.verified_link(1, 77, IDENT, "admin:1")
        member = SimpleNamespace(id=10, send=AsyncMock())
        guild = SimpleNamespace(id=1, get_member=lambda i: member, get_channel=lambda i: None)
        i = interaction(embeds=[alert_embed(self.token)], guild=guild)
        await ReviewButtons(self.bot)._decide(i, True)
        self.assertEqual(self.links.request(1, self.token)[3], "rejected")
        member.send.assert_awaited_once()
        self.assertIn("already linked to another Discord account", member.send.await_args.args[0])
        edited = i.message.edit.await_args.kwargs["embed"]
        self.assertEqual(edited.footer.text, HANDLED_MARKER)
        self.assertEqual(edited.fields[-1].name, "\U0001F6AB Auto-rejected")

    async def test_closed_dms_fall_back_to_the_join_channel(self):
        self.links.verified_link(1, 77, IDENT, "admin:1")
        member = SimpleNamespace(id=10, send=AsyncMock(side_effect=discord.HTTPException(Mock(), "closed")))
        channel = FakeChannel()
        with self.links.db:
            self.links.db.execute("CREATE TABLE IF NOT EXISTS join_channel (guild INTEGER PRIMARY KEY, channel INTEGER, message INTEGER)")
            self.links.db.execute("INSERT OR REPLACE INTO join_channel VALUES (1, 77, NULL)")
        guild = SimpleNamespace(id=1, get_member=lambda i: member, get_channel=lambda i: channel)
        i = interaction(embeds=[alert_embed(self.token)], guild=guild)
        await ReviewButtons(self.bot)._decide(i, True)
        self.assertIn("<@10>", channel.sent[0]["content"])

    async def test_admin_panel_carries_every_control_and_refuses_members(self):
        view = link_review.AdminPanelView(self.bot)
        self.assertTrue(view.is_persistent())
        ids = {child.custom_id for child in view.children}
        self.assertEqual(ids, {"oyb:admin:pending", "oyb:admin:forcelink",
                               "oyb:admin:unlink", "oyb:linkalerts:toggle"})
        denied = interaction(admin=False)
        await view.pending.callback(denied)
        denied.response.send_message.assert_awaited()

    async def test_panel_embed_reports_the_queue(self):
        self.assertIn("**1** waiting", "\n".join(link_review.admin_panel_blocks(self.links, 1)))
        self.links.review(1, self.token, 99, False)
        self.assertIn("nothing waiting", "\n".join(link_review.admin_panel_blocks(self.links, 1)))

    async def test_toggle_adds_then_removes_reviewer_role(self):
        member = SimpleNamespace(id=99, roles=[], add_roles=AsyncMock(), remove_roles=AsyncMock())
        guild = SimpleNamespace(get_role=lambda i: self.role)
        i = SimpleNamespace(guild_id=1, guild=guild, user=member,
                            permissions=discord.Permissions(manage_guild=True),
                            followup=SimpleNamespace(send=AsyncMock()),
                            response=SimpleNamespace(send_message=AsyncMock(),
                                                     defer=AsyncMock(), is_done=lambda: False))
        view = AdminPanelView(self.bot)
        await view.toggle.callback(i)
        member.add_roles.assert_awaited_once()
        member.roles = [self.role]  # now subscribed
        await view.toggle.callback(i)
        member.remove_roles.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()


class EditMsg(FakeMsg):
    async def edit(self, **kwargs):
        self.edited = kwargs


class PanelDecisionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.links = AccountLinks(Path(self.tmp.name) / "links.db")
        self.links.save_review_settings(1, channel=42)
        self.token = self.links.submit(1, 10, IDENT, "Player One")
        self.alert = EditMsg(5, 500, TOKEN_PREFIX + self.token)
        self.channel = HistoryChannel([self.alert])
        self.member = SimpleNamespace(id=10, send=AsyncMock())
        self.guild = SimpleNamespace(id=1, get_channel=lambda i: self.channel, get_member=lambda i: self.member)
        self.bot = SimpleNamespace(account_links=self.links, user=SimpleNamespace(id=500))
        p = patch.object(link_review.discord, "TextChannel", HistoryChannel)
        p.start()
        self.addCleanup(p.stop)
        self.grant = AsyncMock()
        self.strip = AsyncMock()
        for name, mock in (("grant_member", self.grant), ("_strip_rank_roles", self.strip)):
            p = patch(f"bot.discord.join_oyb.{name}", mock)
            p.start()
            self.addCleanup(p.stop)

    async def asyncTearDown(self):
        self.links.close()
        self.tmp.cleanup()

    async def decide(self, kind, target=None, identity=None):
        return await link_review.panel_decision(self.bot, self.guild, kind, target or self.token, identity, "gaz")

    async def test_approve_links_grants_and_closes_the_alert(self):
        worked, _ = await self.decide("approve")
        self.assertTrue(worked)
        self.assertEqual(self.links.identities(1, 10), [IDENT])
        self.assertEqual(self.links.db.execute("SELECT verified_by FROM account_links").fetchone()[0], "panel:gaz")
        self.grant.assert_awaited_once()
        embed = self.alert.edited["embed"]
        self.assertEqual(embed.footer.text, HANDLED_MARKER)
        self.assertIn("OYB Control by gaz", embed.fields[-1].value)
        worked, text = await self.decide("approve")
        self.assertFalse(worked)
        self.assertIn("already approved", text)

    async def test_reject(self):
        worked, _ = await self.decide("reject")
        self.assertTrue(worked)
        self.assertEqual(self.links.request(1, self.token)[3], "rejected")
        self.assertEqual(self.links.identities(1, 10), [])
        self.grant.assert_not_awaited()

    async def test_link_an_unmatched_request(self):
        token = self.links.submit_unresolved(1, 11, "Somebody")
        worked, _ = await self.decide("link", token, IDENT)
        self.assertTrue(worked)
        self.assertEqual(self.links.identities(1, 11), [IDENT])
        self.assertEqual(self.links.request(1, token)[3], "approved")

    async def test_a_taken_account_closes_the_request_and_tells_them(self):
        self.links.verified_link(1, 77, IDENT, "admin:1")
        worked, text = await self.decide("approve")
        self.assertFalse(worked)
        self.assertIn("already linked", text)
        self.assertEqual(self.links.request(1, self.token)[3], "rejected")
        self.member.send.assert_awaited_once()

    async def test_unlink(self):
        self.links.verified_link(1, 77, IDENT, "admin:1")
        worked, _ = await self.decide("unlink", "77", IDENT)
        self.assertTrue(worked)
        self.assertEqual(self.links.identities(1, 77), [])
        self.strip.assert_awaited_once()
        worked, text = await self.decide("unlink", "77", IDENT)
        self.assertFalse(worked)
