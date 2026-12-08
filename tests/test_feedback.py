import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from bot.discord import feedback, look, welcome_doc


class Channel(discord.TextChannel):
    def __init__(self, channel_id):
        self.id, self.name, self.sent = channel_id, "staff-feedback", []

    async def send(self, content=None, embed=None, view=None, allowed_mentions=None):
        self.sent.append(SimpleNamespace(content=content, embed=embed, view=view))


def member(member_id, dms=True):
    send = AsyncMock() if dms else AsyncMock(side_effect=discord.HTTPException(SimpleNamespace(status=403, reason=""), ""))
    return SimpleNamespace(id=member_id, display_name=f"Player{member_id}", mention=f"<@{member_id}>",
                           display_avatar=SimpleNamespace(url="https://cdn/a.png"), send=send,
                           __str__=lambda self: "player")


class FeedbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.channel = Channel(700)
        self.rook = member(7)
        self.admin = SimpleNamespace(id=1, name="Admin", mention="<@&1>")
        self.guild = SimpleNamespace(name="OYB", roles=[self.admin],
                                     get_channel=lambda i: self.channel if i == 700 else None,
                                     get_member=lambda i: self.rook if i == 7 else None)
        feedback.SETTINGS.clear()
        feedback._sent.clear()
        patcher = patch.dict(os.environ, {"FEEDBACK_CHANNEL_ID": "700"})
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_feedback_lands_in_the_staff_channel_with_who_sent_it(self):
        feedback.SETTINGS.update(ping_role="Admin")
        said = await feedback.submit(self.guild, self.rook, "Server 2", "Spawns are too far out")
        self.assertEqual(said, welcome_doc.FEEDBACK_THANKS)
        post = self.channel.sent[0]
        text = look.view_text(post.view)
        self.assertEqual(look.first_line(post.view), "<@&1>")
        self.assertIn("## 💬 Server 2", text)
        self.assertIn("From <@7>", text)
        self.assertEqual([b.custom_id for b in post.view.walk_children() if isinstance(b, discord.ui.Button)],
                         ["oyb:fb:reply:7", "oyb:fb:done:7"])
        self.assertGreater(feedback.wait_left(7), 0)

    async def test_no_channel_means_nothing_is_lost_silently(self):
        with patch.dict(os.environ, {"FEEDBACK_CHANNEL_ID": ""}):
            said = await feedback.submit(self.guild, self.rook, "x", "y")
        self.assertIn("isn't set up", said)
        self.assertEqual(self.channel.sent, [])

    async def test_done_thanks_them_and_reply_goes_by_dm(self):
        await feedback.submit(self.guild, self.rook, "Server 2", "Spawns")
        message = SimpleNamespace(embeds=[], components=look.parsed(self.channel.sent[0].view), edit=AsyncMock())
        staff = SimpleNamespace(display_name="Gaz", mention="<@2>")
        said = await feedback.reply(SimpleNamespace(guild=self.guild, user=staff), 7, message, "Moved them closer")
        self.assertEqual(said, "Sent to them by DM.")
        self.assertIn("\nMoved them closer\n", look.view_text(self.rook.send.await_args.kwargs["view"]))
        noted = message.edit.await_args.kwargs["view"]
        self.assertIn("**Reply from Gaz**\nMoved them closer", look.view_text(noted))
        self.assertTrue(any(isinstance(b, discord.ui.Button) for b in noted.walk_children()))
        message.components = look.parsed(noted)
        edited = {}

        async def edit_message(**kwargs):
            edited.update(kwargs)
        clicks = []
        interaction = SimpleNamespace(guild=self.guild, user=staff, message=message, edit_original_response=edit_message,
                                      response=SimpleNamespace(is_done=lambda: bool(clicks),
                                                               defer=AsyncMock(side_effect=lambda **k: clicks.append(1))))
        await feedback.mark_done(interaction, 7)
        self.assertIn("**Server 2**", self.rook.send.await_args.kwargs["content"])
        done = edited["view"]
        self.assertEqual(look.view_colour(done), look.colour("good"))
        self.assertFalse(any(isinstance(b, discord.ui.Button) for b in done.walk_children()))
        self.assertIn("thanked them by DM", look.view_text(done))
        self.assertIn("**Reply from Gaz**", look.view_text(done))
        self.assertNotIn("<@&", look.view_text(done))

    async def test_an_older_note_in_the_embed_look_still_takes_replies(self):
        embed = discord.Embed(title="💬 Server 2")
        message = SimpleNamespace(embeds=[embed], edit=AsyncMock())
        await feedback.reply(SimpleNamespace(guild=self.guild, user=SimpleNamespace(display_name="Gaz")), 7, message, "hi")
        self.assertEqual(embed.fields[-1].name, "Reply from Gaz")
        self.assertIn("Server 2", look.view_text(self.rook.send.await_args.kwargs["view"]))

    async def test_closed_dms_are_noted(self):
        self.rook = member(7, dms=False)
        message = SimpleNamespace(embeds=[discord.Embed(title="💬 x")], edit=AsyncMock())
        said = await feedback.reply(SimpleNamespace(guild=self.guild, user=SimpleNamespace(display_name="Gaz")),
                                    7, message, "hi")
        self.assertIn("Couldn't DM", said)
        self.assertIn("not delivered", message.embeds[0].fields[0].name)

    def test_feedback_button_on_a_post(self):
        doc, problems = welcome_doc.check_post({"channel_id": "123456789012345678", "title": "Feedback",
                                                "sections": [{"heading": "", "text": "Tell us"}],
                                                "buttons": [{"type": "feedback", "label": "Give feedback"}]})
        self.assertEqual(problems, [])
        self.assertEqual(doc["buttons"][0]["type"], "feedback")
        doc, problems = welcome_doc.check_feedback({"on": False, "thanks": "", "done_dm": "", "ping_role": " Admin ",
                                                    "topics": [" Servers ", "Admins", "servers", ""]})
        self.assertEqual(doc, {"on": False, "thanks": welcome_doc.FEEDBACK_THANKS, "done_dm": "", "ping_role": "Admin",
                               "topics": ["Servers", "Admins"]})
        _, problems = welcome_doc.check_feedback({"on": True, "topics": [f"T{n}" for n in range(26)]})
        self.assertEqual(problems, ["Discord allows up to 25 topics in the list."])

    async def test_topics_are_a_dropdown_when_set(self):
        form = feedback.FeedbackForm(None, ["Servers", "Admins"])
        self.assertEqual([o.label for o in form.topic.options], ["Servers", "Admins"])
        form.topic._values = ["Admins"]
        self.assertEqual(form.chosen(), "Admins")
        typed = feedback.FeedbackForm(None, [])
        self.assertIsInstance(typed.topic, discord.ui.TextInput)


if __name__ == "__main__":
    unittest.main()
