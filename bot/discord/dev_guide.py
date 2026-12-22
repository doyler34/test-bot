"""The OYB dev channel: what devs can work on, how, and what they must leave alone.

The guide is one message in one channel (DEV_CHANNEL_ID): the Start here card,
with a button for each of the other pages, which opens that page for whoever
pressed it and no one else. The bot keeps that
channel to the OYB Dev role: everyone else is shut out, and any other permission
set on it is replaced. The role is made if it isn't there. The message is
posted once and edited when the wording here changes, so a restart never posts
it twice. Change the text below and restart the bot to update them.
"""
import logging

import discord

from bot.config import dev_channel_id
from bot.discord import look

LOG = logging.getLogger("reforger.devguide")

DEV_ROLE = "OYB Dev"
WEBSITE_REPO = "https://github.com/OYB-Gaming/oyb-website"
API = "https://oybgaming.com/api/v1"
PREFIX = "oyb:dev:"

CARDS = [
    (7123, "info", "## 🛠️ OYB devs: start here", [
        "This channel is only for members with the **OYB Dev** role. It covers the three things you can work on: "
        "the **website**, the **bot** and **OYB mods**: tap a button below for each one.",
        "---",
        "**✅ You can**\n"
        "• Change anything on the website: new pages, restyles, stats from the API\n"
        "• Suggest and write bot features, sent in for review\n"
        "• Make OYB mods, kept unlisted and sent in for review",
        "**⛔ You can't**\n"
        "• Touch the **panel** (OYB Control), its settings or its code. It runs the servers and holds staff tools.\n"
        "• Change anything live yourself: the bot, the panel, the game servers or AMP. "
        "A main dev puts approved work live.\n"
        "• Publish a mod as public, or under your own name for OYB\n"
        "• Share player data, IPs, ban lists, tokens or passwords, here or anywhere else",
        "---",
        "**How work goes in**\n"
        "1. Make your change on your own branch.\n"
        "2. Open a pull request and say what it does and how you tested it.\n"
        "3. The checks run. A main dev reviews it.\n"
        "4. Once a main dev approves it, it's merged and put live.",
        "**Main devs**\n"
        "• Gazlagom\n"
        "• burd\n"
        "• dk\n"
        "Every change is approved by one of them before it goes in.",
        look.small("Ask here if anything is unclear"),
    ]),
    (7124, "info", "## 🌐 Website", [
        f"**Repo:** {WEBSITE_REPO}\n"
        "Plain HTML, CSS and JavaScript in `site/`. No build step, nothing to install.",
        "**Starter pack**\n"
        "The repo starts with the current site rebuilt on the API, plus:\n"
        "• `README.md`: how to work on it and which file is which page\n"
        "• `API.md`: every API address and what it returns\n"
        "• `tools/check.py`: the check every change has to pass",
        "**Working on it**\n"
        "• Run it locally: `python3 -m http.server -d site 8000`, then open `localhost:8000`. "
        "Pages read the live API, so you see real numbers.\n"
        "• Run `python3 tools/check.py` before you push.\n"
        "• Passing changes on `main` go live on oybgaming.com by themselves.",
        "**Rules**\n"
        "• Put every name from the API through `esc()`: players pick their own names\n"
        "• No scripts or styles from other websites, no forms, no keys in the repo\n"
        "• Need data the API doesn't give? Ask here for a new API address",
        look.small(f"API: {API}"),
    ]),
    (7125, "info", "## 🤖 Bot: how it's built", [
        "Python with discord.py. Every part of the bot is a **feature**, and each feature runs as its own **cog**.",
        "**A feature is**\n"
        "• a **background job** (an `async def run()` loop), and/or\n"
        "• the **Discord events** it listens to, and/or\n"
        "• the **slash commands** it owns.",
        "**What the cog system does for you**\n"
        "• Each feature starts and stops on its own.\n"
        "• If one crashes, it is logged and started again a minute later. The rest carry on.\n"
        "• Any feature can be switched off without a code change: `BOT_FEATURES_OFF=heli_board,mortar`",
        "**Adding a feature**\n"
        "1. Put it in its own file in `bot/discord/`, as a class with a `run()` job.\n"
        "2. Register it in `server_notifications.py`:\n"
        "`self.feature(\"my_feature\", owner=self.my_feature, job=\"run\")`\n"
        "3. Channel IDs and settings come from `.env` through `bot/config.py`. Never hard-code them.\n"
        "4. Messages use `look.card()` so they match the rest. Use `look.keep()` for a message that updates itself.\n"
        "5. Add tests in `tests/`. Run all of them: `python -m unittest discover -s tests`",
        "**Rules**\n"
        "• Never block the bot: slow work goes in `asyncio.to_thread`\n"
        "• No new packages without asking first\n"
        "• The panel's code (`panel/`) is off limits",
    ]),
    (7126, "info", "## 🎮 OYB mods", [
        "OYB mods are Arma Reforger Workshop mods made for our servers, built in Workbench.",
        "**Rules**\n"
        "• Always publish as **Unlisted**. Never Public.\n"
        "• Publish under OYB, not your own name, and only once the code has been reviewed and approved.\n"
        "• Don't use other people's assets or code without their permission.\n"
        "• Never add licence checks, online calls or anything that phones home.",
        "**How a mod gets made**\n"
        "1. The mod's code goes in the repo under `mod/<ModName>` with a `README.md`: "
        "what it does, how to test it, what's done and what isn't.\n"
        "2. Prefix your log lines with the mod's tag (like `OYB_CORE`) so they can be filtered.\n"
        "3. Test it in Workbench. Say what you tested and paste the log lines.\n"
        "4. Open a pull request. Nothing is published until a main dev has approved it.\n"
        "5. Once it's approved, a main dev publishes it unlisted and adds it to a test server first. "
        "It only goes on the main servers after that.",
        look.small("Tested in Workbench is not tested on a server. Say which one you did."),
    ]),
]


def dev_role(guild):
    return next((r for r in guild.roles if r.name.lower() == DEV_ROLE.lower()), None)


def overwrites(guild, role):
    return {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        role: discord.PermissionOverwrite(view_channel=True, read_message_history=True, send_messages=True),
        guild.me: discord.PermissionOverwrite(view_channel=True, read_message_history=True, send_messages=True,
                                              manage_messages=True),
    }


async def lock(guild, channel):
    """Keep the channel to the OYB Dev role. A failure is logged and the guide still goes up."""
    try:
        role = dev_role(guild)
        if role is None:
            role = await guild.create_role(name=DEV_ROLE, permissions=discord.Permissions.none(),
                                           reason="OYB devs: the dev channel is theirs")
            LOG.info("Made the %s role", DEV_ROLE)
        wanted = overwrites(guild, role)
        if channel.overwrites != wanted:
            await channel.edit(overwrites=wanted, reason="Dev channel is for the OYB Dev role only")
            LOG.info("#%s is now for the %s role only", channel.name, DEV_ROLE)
    except discord.HTTPException:
        LOG.exception("Could not lock the dev channel to %s; check Manage Roles and Manage Channels", DEV_ROLE)


# The pages behind the buttons, by the button's id: (label, emoji, the CARDS entry's marker).
PAGES = {"web": ("Website", "🌐", 7124), "bot": ("Bot", "🤖", 7125), "mods": ("Mods", "🎮", 7126)}
# Before the pages had buttons, each was its own message. Those are taken down.
RETIRED = {7124, 7125, 7126}


def page(mark, **extra):
    _, kind, title, blocks = next(c for c in CARDS if c[0] == mark)
    return look.card(title, *blocks, kind=kind, **extra)


def guide_card():
    buttons = [discord.ui.Button(style=discord.ButtonStyle.secondary, label=label, emoji=emoji, custom_id=PREFIX + key)
               for key, (label, emoji, _) in PAGES.items()]
    return page(CARDS[0][0], marker=CARDS[0][0], buttons=buttons)


async def retire(channel, bot_id):
    async for message in channel.history(limit=50):
        if getattr(message.author, "id", None) == bot_id and any(look.marked(message, m) for m in RETIRED):
            try:
                await message.delete()
            except discord.HTTPException:
                LOG.warning("Could not take down an old dev guide card %s", message.id)


class DevGuide:
    def __init__(self, bot):
        self.bot = bot

    async def run(self):
        wanted = dev_channel_id()
        if wanted is None:
            return
        await self.bot.wait_until_ready()
        guild = self.bot.get_guild(self.bot.config.guild_id)
        channel = guild.get_channel(wanted) if guild else None
        if channel is None and guild is not None:
            try:
                channel = await guild.fetch_channel(wanted)
            except discord.HTTPException:
                channel = None
        if not isinstance(channel, discord.TextChannel):
            LOG.warning("DEV_CHANNEL_ID %s is not a text channel I can see", wanted)
            return
        await lock(guild, channel)
        await retire(channel, self.bot.user.id)
        await look.keep(channel, self.bot.user.id, guide_card(), CARDS[0][0])
        LOG.info("Dev guide is up in #%s", channel.name)

    async def handle(self, interaction):
        """A page button: that page, shown only to whoever pressed it."""
        custom_id = (interaction.data or {}).get("custom_id", "")
        if interaction.type != discord.InteractionType.component or not custom_id.startswith(PREFIX):
            return False
        found = PAGES.get(custom_id[len(PREFIX):])
        if found is None:
            await interaction.response.send_message("That page has gone. Scroll up to the latest guide.", ephemeral=True)
        else:
            await interaction.response.send_message(view=page(found[2]), ephemeral=True)
        return True
