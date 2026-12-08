"""Feedback from members. A Give feedback button opens a short form; what they
write goes to a staff channel, where staff can reply to them by DM or mark it
done, which thanks them."""
import logging
import time

import discord

from bot.discord import look, welcome_doc
from bot.discord.interactions import ack, say, update
from bot.discord.onboarding import by_name
from bot import config as conf

LOG = logging.getLogger("reforger.feedback")
PREFIX = "oyb:fb:"
COOLDOWN = 300
OPEN, DONE = 0xD9A441, 0x3BA55D
MARK = 7110
# The Feedback page as published from OYB Control.
SETTINGS: dict = {}
_sent = {}


def settings():
    return {**welcome_doc.default_feedback(), **SETTINGS}


def staff_channel(guild):
    channel_id = conf.feedback_channel_id()
    channel = guild.get_channel(channel_id) if channel_id else None
    return channel if isinstance(channel, discord.TextChannel) else None


def wait_left(member_id, now=None):
    return max(0, int(_sent.get(member_id, 0) + COOLDOWN - (now or time.time())))


class FeedbackForm(discord.ui.Modal, title="Give feedback"):
    """The topic is picked from the list set on the Feedback page, or typed when there's no list."""

    def __init__(self, bot, topics=()):
        super().__init__()
        self.bot = bot
        if topics:
            self.topic = discord.ui.Select(placeholder="Pick one",
                                           options=[discord.SelectOption(label=t) for t in topics[:25]])
        else:
            self.topic = discord.ui.TextInput(max_length=100, placeholder="A server, a rule, the Discord, an admin...")
        self.add_item(discord.ui.Label(text="What's it about?", component=self.topic))
        self.text = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=1500)
        self.add_item(discord.ui.Label(text="Your feedback", component=self.text))

    def chosen(self):
        if isinstance(self.topic, discord.ui.Select):
            return self.topic.values[0] if self.topic.values else ""
        return str(self.topic)

    async def on_submit(self, interaction):
        await say(interaction, await submit(interaction.guild, interaction.user, self.chosen(), str(self.text)))


class ReplyForm(discord.ui.Modal, title="Reply by DM"):
    text = discord.ui.TextInput(label="Your reply", style=discord.TextStyle.paragraph, max_length=1500)

    def __init__(self, member_id, message):
        super().__init__()
        self.member_id, self.message = member_id, message

    async def on_submit(self, interaction):
        await say(interaction, await reply(interaction, self.member_id, self.message, str(self.text)))


async def open_form(bot, interaction):
    if not settings()["on"]:
        await say(interaction, "Feedback is closed right now.")
    elif staff_channel(interaction.guild) is None:
        LOG.warning("Someone pressed Give feedback but no feedback channel is picked (Discord → Feedback)")
        await say(interaction, "Feedback isn't set up yet. Give an admin a shout.")
    elif wait_left(interaction.user.id):
        await say(interaction, f"You've just sent some. You can send more in {wait_left(interaction.user.id) // 60 + 1} min.")
    else:
        await interaction.response.send_modal(FeedbackForm(bot, settings()["topics"]))


def staff_view(member_id):
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(label="Reply by DM", emoji="✉️", style=discord.ButtonStyle.primary,
                                    custom_id=f"{PREFIX}reply:{member_id}"))
    view.add_item(discord.ui.Button(label="Done", emoji="✅", style=discord.ButtonStyle.success,
                                    custom_id=f"{PREFIX}done:{member_id}"))
    return view


async def submit(guild, member, topic, text):
    channel = staff_channel(guild)
    if channel is None:
        return "Feedback isn't set up yet. Give an admin a shout."
    found = settings()
    role = by_name(guild, found["ping_role"]) if found["ping_role"] else None
    card = staff_card(member.id, [f"## 💬 {(topic.strip() or 'Feedback')[:200]}", text.strip()[:3000], "---",
                                  f"From {member.mention} ({discord.utils.escape_markdown(str(member))})",
                                  look.small("Feedback", look.stamp(time.time(), "f"))],
                      ping=role.mention if role else None)
    try:
        await channel.send(view=card,
                           allowed_mentions=discord.AllowedMentions(roles=[role] if role else False,
                                                                    everyone=False, users=False))
    except discord.HTTPException as exc:
        LOG.warning("Couldn't post feedback in #%s: %s", channel.name, exc.text or exc.status)
        return "That didn't go through. Try again in a bit."
    _sent[member.id] = time.time()
    LOG.info("Feedback from %s: %s", member.display_name, topic)
    return found["thanks"]


def staff_card(member_id, blocks, ping=None, done=False):
    """The note staff see. Open, it carries Reply by DM and Done; done, it turns green and loses them."""
    if done:
        return look.card(*blocks, kind="good", marker=MARK)
    return look.Card(staff_view(member_id), *blocks, kind="warn", marker=MARK, ping=ping)


def topic_of(message):
    if message.embeds:
        title = message.embeds[0].title or ""
    else:
        title = next((b for b in look.blocks_of(message) if b.startswith("## ")), "")[3:]
    return title.removeprefix("💬 ").strip() or "your feedback"


def note_blocks(message):
    """The note as it stands, minus any ping above the card."""
    return [b for b in look.blocks_of(message) if not (b.startswith("<@") and b.endswith(">"))]


async def dm(guild, member_id, **kwargs):
    member = guild.get_member(member_id)
    if member is None:
        return False
    try:
        await member.send(**kwargs)
        return True
    except discord.HTTPException:
        return False


async def reply(interaction, member_id, message, text):
    sent = await dm(interaction.guild, member_id,
                    view=look.card(f"### Reply about: {topic_of(message)[:200]}", text.strip()[:3500], "---",
                                   look.small(f"From the {interaction.guild.name} staff"), kind="info"))
    name = f"Reply from {interaction.user.display_name}" + ("" if sent else " (not delivered: DMs closed)")
    try:
        if message.embeds:
            note = message.embeds[0]
            if len(note.fields) < 24:
                note.add_field(name=name[:256], value=text.strip()[:1024], inline=False)
                await message.edit(embed=note)
        else:
            blocks = note_blocks(message)
            if look.text_of(blocks) < 3000:
                await message.edit(view=staff_card(member_id, blocks + [f"**{name}**\n{text.strip()[:800]}"]))
    except discord.HTTPException:
        pass
    return "Sent to them by DM." if sent else "Couldn't DM them (they've left, or their DMs are closed)."


async def mark_done(interaction, member_id):
    # The DM can be slow, and Discord allows three seconds: take the click first.
    await ack(interaction)
    message = interaction.message
    thanks = settings()["done_dm"].replace("{topic}", topic_of(message)).strip()
    sent = await dm(interaction.guild, member_id, content=thanks) if thanks else False
    how = " and thanked them by DM" if sent else ""
    line = f"By {interaction.user.mention}{how}, <t:{int(time.time())}:R>"
    if message.embeds:
        note = message.embeds[0]
        note.colour = DONE
        if len(note.fields) < 25:
            note.add_field(name="Done", value=line, inline=False)
        await update(interaction, embed=note, view=None)
    else:
        await update(interaction, view=staff_card(member_id, note_blocks(message) + [f"**✅ Done** · {line}"], done=True))


async def press(bot, interaction):
    kind, _, member = (interaction.data or {}).get("custom_id", "")[len(PREFIX):].partition(":")
    if not member.isdigit():
        await say(interaction, "That button is broken.")
    elif kind == "reply":
        await interaction.response.send_modal(ReplyForm(int(member), interaction.message))
    elif kind == "done":
        await mark_done(interaction, int(member))
    else:
        await say(interaction, "That button is broken.")
