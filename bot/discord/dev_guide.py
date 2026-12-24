"""The OYB dev channel: what devs can work on, how, and what they must leave alone.

The guide is one message in one channel (DEV_CHANNEL_ID): the Start here card,
with a button for each of the other pages, which opens that page for whoever
pressed it and no one else. The Guide button opens the full guide inside Discord,
as an activity: panel/dev_guide, served on the panel's guide_host. Only the OYB
Dev role can open it, and the panel serves it to no window the bot didn't open. The bot keeps that
channel to the OYB Dev role: everyone else is shut out, and any other permission
set on it is replaced. The role is made if it isn't there. The message is
posted once and edited when the wording here changes, so a restart never posts
it twice. Change the text below and restart the bot to update them. When the guide
has changed, the people in DEV_UPDATE_PINGS are tagged once.
"""
import hashlib
import json
import logging
import time
from pathlib import Path

import discord

from bot.config import dev_channel_id, dev_update_pings, panel_bridge
from bot.discord import look

LOG = logging.getLogger("reforger.devguide")

DEV_ROLE = "OYB Dev"
WEBSITE_REPO = "https://github.com/OYB-Gaming/oyb-website"
API = "https://oybgaming.com/api/v1"
PREFIX = "oyb:dev:"

CARDS = [
    (7123, "info", "## 🛠️ OYB devs: start here", [
        "This channel is only for members with the **OYB Dev** role. It covers the three things you can work on: "
        "the **website**, the **bot** and **OYB mods**: tap a button below for each one. "
        "First time? Start with **Learn**.",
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
        "1. Fork the repo, so you have your own copy, and make your change there.\n"
        "2. Open a pull request and say what it does and how you tested it.\n"
        "3. The checks run. A main dev reviews it.\n"
        "4. Once a main dev approves it, it's merged. Putting it live is a separate step a main dev does.",
        "**Main devs**\n"
        "• Gazlagom\n"
        "• burd\n"
        "Every change is approved by one of them before it goes in. "
        "On the **website**, **dk** can approve changes too.",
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
        "• This repo is a copy of the website. Nothing in it goes live by itself: "
        "a main dev moves approved work over to oybgaming.com.",
        "**Using AI (Claude, ChatGPT and so on)**\n"
        "Give it `AGENTS.md` before you ask for anything, so it isn't guessing. **Learn** has the file and how to use it.",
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
    (7127, "info", "## 🎓 First time doing OYB dev?", [
        "Welcome! You don't need to know how to code. The AI writes it. You need to know enough to tell it what you want "
        "and to see if it got it right.",
        "**1.** Set up your AI\n"
        "**2.** Learn the basic words\n"
        "**3.** See how the code works\n"
        "**4.** Learn how to ask, and how to check\n"
        "**5.** Make your first change",
        look.small("Start with 1, then press Next at the bottom of each page"),
    ]),
    (7128, "info", "## Set up your AI", [
        "**Using Claude or ChatGPT?** Give it our file first. It tells the AI how our site works, so it isn't guessing.",
        "1. Press **Get the AI file** below and save it.\n"
        "2. Start a new chat in Claude or ChatGPT.\n"
        "3. Attach the file and say: \"Read this first. I'm working on the OYB website and I'm new to it.\"",
        "Do that every time you start a new chat.",
    ]),
    (7129, "info", "## The parts of a page", [
        "Open oybgaming.com and find each of these:",
        "• **Header**: the bar at the top, with the logo\n"
        "• **Menu**: the links to the other pages\n"
        "• **Section**: one block of the page, like the servers\n"
        "• **Card**: a box about one thing, like one server\n"
        "• **Button**: something you press\n"
        "• **Footer**: the bit at the very bottom",
        "**Why it matters:** \"change the top bit\" is a guess. \"Change the header\" isn't.",
    ]),
    (7130, "info", "## How it looks", [
        "• **Background**: the colour or picture behind something\n"
        "• **Text colour**: the colour of the words\n"
        "• **Font**: the style of the letters\n"
        "• **Border**: the line around a box\n"
        "• **Padding**: the space inside a box\n"
        "• **Margin**: the space outside a box",
        "Always say which thing you mean. The page has a background, and so does every card and button.",
        "**Instead of:** \"make it darker\"\n"
        "**Say:** \"make the background of the server cards darker\"",
    ]),
    (7131, "info", "## How the code works", [
        "A page is made of three things:\n"
        "• **HTML**: what's on the page\n"
        "• **CSS**: how it looks\n"
        "• **JavaScript**: what it does, like loading the player numbers",
        "**HTML**, a button:\n"
        "```html\n<a class=\"button\">Join Discord</a>\n```\n"
        "**CSS**, how that button looks:\n"
        "```css\n.button {\n  background: red;\n  color: white;\n  padding: 10px;\n}\n```\n"
        "Red behind it, white words, and a bit of space inside. The name `button` is what ties the two together.",
        "**Try it:** which word would you change to make the button blue?",
        "**What about Python?** You don't need it for the website. We do use it throughout OYB though, the bot included, "
        "so it's worth learning some.",
    ]),
    (7132, "info", "## Asking the AI", [
        "Tell it three things:\n"
        "1. **Where**: which page and which part\n"
        "2. **What**: the one thing you want changed\n"
        "3. **What to leave alone**",
        "**Example**\n"
        "> On the home page, make the background of the server cards a bit darker. Don't change anything else.",
        "**Handy things to say**\n"
        "• \"Tell me what you're going to do first.\"\n"
        "• \"Explain that in simple words.\"\n"
        "• \"That's not what I meant. Undo it.\"",
        "Ask for one change at a time, and never give it passwords.",
    ]),
    (7133, "info", "## Checking what it did", [
        "AI answers are long. You don't have to read it all. Just check:",
        "1. **Did it change what I asked for?** Open the page and look.\n"
        "2. **Did it change anything else?** Ask it: \"List everything you changed.\"\n"
        "3. **Does it still look right on a phone?**",
        "If there's a part you don't understand, ask it to explain. That's how you learn it.",
        "**Stop and ask in here if it** wants to install something, wants a password, or deletes a lot.",
    ]),
    (7134, "info", "## Your first change", [
        "Pick something small, like changing some words or one colour.",
        f"1. Open the website's project page: {WEBSITE_REPO}\n"
        "2. Press **Fork**. That makes your own copy, so you can't break the real one.\n"
        "3. Ask your AI to help you make the change in your copy.\n"
        "4. Check it.\n"
        "5. Send it to us. That's called a **pull request**. Your AI can walk you through it.",
        "A main dev looks at it, then it goes in or we tell you what to fix.",
        look.small("Stuck? Post a screenshot in here and say what you were trying to do"),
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
PAGES = {"web": ("Website", "🌐", 7124), "learn": ("Learn", "🎓", 7127), "bot": ("Bot", "🤖", 7125),
         "mods": ("Mods", "🎮", 7126)}
# The Learn path, in order: each page has a Next button to the one after it.
PATH = {"setup": 7128, "parts": 7129, "looks": 7130, "code": 7131, "ask": 7132, "check": 7133, "first": 7134}
# Where the Learn page's own buttons jump in.
PARTS = {"setup": ("Set up your AI", "1️⃣"), "parts": ("Basic words", "2️⃣"), "code": ("The code", "3️⃣"),
         "ask": ("Ask and check", "4️⃣"), "first": ("First change", "5️⃣")}
ROOT = Path(__file__).resolve().parents[2]
AI_FILE = ROOT / "assets" / "dev" / "AGENTS.md"
FULL_GUIDE_FILES = [ROOT / "panel" / "dev_guide" / name for name in ("guide.html", "guide.css", "guide.js")]
# Before the pages had buttons, each was its own message. Those are taken down.
RETIRED = {7124, 7125, 7126}


def page(mark, **extra):
    _, kind, title, blocks = next(c for c in CARDS if c[0] == mark)
    return look.card(title, *blocks, kind=kind, **extra)


def button(key, label, emoji, main=False):
    style = discord.ButtonStyle.primary if main else discord.ButtonStyle.secondary
    return discord.ui.Button(style=style, label=label, emoji=emoji, custom_id=PREFIX + key)


def full_guide():
    return button("guide", "Guide", "📖", main=True)


def guide_card():
    return page(CARDS[0][0], marker=CARDS[0][0],
                buttons=[button(key, label, emoji) for key, (label, emoji, _) in PAGES.items()] + [full_guide()])


def version():
    """Changes whenever the guide does: its cards, the AI file or the full guide Discord opens."""
    found = hashlib.sha256(repr((CARDS, PAGES, PATH, PARTS)).encode())
    for path in (AI_FILE, *FULL_GUIDE_FILES):
        found.update(path.read_bytes() if path.is_file() else b"")
    return found.hexdigest()


# How long a window the bot opened may go on loading the guide.
OPEN_FOR = 12 * 3600


def note_opened(instance, now=None):
    """Write down a window Discord opened for a dev. The panel gives the guide to these and nothing else."""
    now, path = int(now or time.time()), Path(panel_bridge()).with_name("dev_guide_open.json")
    try:
        opened_at = json.loads(path.read_text())
    except (OSError, ValueError):
        opened_at = {}
    opened_at = {key: at for key, at in opened_at.items() if at > now - OPEN_FOR}
    opened_at[instance] = now
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    partial.write_text(json.dumps(opened_at))
    partial.replace(path)


async def open_guide(interaction):
    if not any(r.name.lower() == DEV_ROLE.lower() for r in getattr(interaction.user, "roles", ())):
        await interaction.response.send_message(f"The guide is only for the **{DEV_ROLE}** role.", ephemeral=True)
        return
    try:
        opened_window = await interaction.response.launch_activity()
    except discord.HTTPException:
        LOG.exception("Could not open the guide; check Activities is on for the bot in the Developer Portal")
        await interaction.response.send_message("The guide couldn't open. Tell a main dev.", ephemeral=True)
        return
    if opened_window.resource is None:
        LOG.error("Discord opened the guide without saying which window, so the panel will refuse it")
        return
    note_opened(opened_window.resource.id)


# What the bot says when it tags them: the first time, and for every change after.
FIRST_NEWS = ("## 📖 The website guide is ready",
              "Gaz sent me off to make a guide for the website. It's done now, and I was told to @ you two when it was.\n"
              "Press **Guide** to have a look.")
LATER_NEWS = ("## 📖 The website guide has been updated",
              "Gaz had me make some changes to the website guide. They're in now, and I was told to @ you two.\n"
              "Press **Guide** to see what's new.")


async def tell(channel, store, guild_id):
    """Tag the people in DEV_UPDATE_PINGS once for each change to the guide."""
    people, now, told = dev_update_pings(), version(), store.dev_guide_version(guild_id)
    if not people or told == now:
        return
    card = look.card(*(LATER_NEWS if told else FIRST_NEWS), kind="info",
                     ping=" ".join(f"<@{who}>" for who in people), buttons=[full_guide()])
    try:
        await channel.send(view=card, allowed_mentions=discord.AllowedMentions(
            everyone=False, roles=False, users=[discord.Object(id=who) for who in people]))
    except discord.HTTPException:
        LOG.exception("Could not tell anyone the dev guide changed")
        return
    store.save_dev_guide_version(guild_id, now)


def opened(key):
    """The page behind a button, with that page's own buttons, or None if there isn't one."""
    if key == "learn":
        return page(PAGES[key][2], buttons=[button(k, label, emoji) for k, (label, emoji) in PARTS.items()])
    if key in PAGES:
        return page(PAGES[key][2])
    if key not in PATH:
        return None
    order = list(PATH)
    after = order[order.index(key) + 1:]
    buttons = [button("file", "Get the AI file", "📄")] if key == "setup" else []
    if after:
        buttons.append(button(after[0], "Next", "➡️", main=True))
    buttons.append(button("learn", "All parts", "🎓"))
    return page(PATH[key], buttons=buttons)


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
        await tell(channel, self.bot.store, guild.id)

    async def handle(self, interaction):
        """A page button: that page, shown only to whoever pressed it."""
        custom_id = (interaction.data or {}).get("custom_id", "")
        if interaction.type != discord.InteractionType.component or not custom_id.startswith(PREFIX):
            return False
        key = custom_id[len(PREFIX):]
        if key == "file":
            await interaction.response.send_message("Give this to your AI before you ask it for anything.",
                                                    file=discord.File(AI_FILE), ephemeral=True)
            return True
        if key == "guide":
            await open_guide(interaction)
            return True
        view = opened(key)
        if view is None:
            await interaction.response.send_message("That page has gone. Scroll up to the latest guide.", ephemeral=True)
        else:
            await interaction.response.send_message(view=view, ephemeral=True)
        return True
