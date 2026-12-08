"""Draws the Start here message and the join greeting the way they were last
published from OYB Control, and answers their buttons.

The panel owns the wording: this only reads its database. What the panel
needs back (the server's roles and channels, and whether publishing worked)
goes in a small file next to the bot's other data, which the panel reads.
"""
import asyncio
from contextlib import closing
import json
import logging
import os
import re
from pathlib import Path
import sqlite3
import time

import discord

from bot.config import member_role_name, onboarding_channel_id
from bot.discord import channel_moves, feedback, server_stats, welcome_doc
from bot.discord import factions, look
from bot.discord.factions import ensure_faction_roles
from bot.discord.interactions import ack, say
from bot.discord.onboarding import MARKER, by_name, pick_faction, progress, skip_faction
from bot import config as conf

LOG = logging.getLogger("reforger.welcome")
INTERVAL = 30
PREFIX = "oyb:w:"
STYLES = {"green": discord.ButtonStyle.success, "blurple": discord.ButtonStyle.primary,
          "grey": discord.ButtonStyle.secondary, "red": discord.ButtonStyle.danger}


def read_doc(path, key):
    """(doc, version) as last published, or None."""
    if not Path(path).is_file():
        return None
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            row = db.execute("SELECT published, version FROM discord_docs WHERE key = ?", (key,)).fetchone()
    except sqlite3.Error:
        return None
    if not row or not row[0]:
        return None
    try:
        doc = json.loads(row[0])
    except ValueError:
        return None
    if key == "welcome" and isinstance(doc, dict) and isinstance(doc.get("buttons"), list):
        # There's no "No faction" choice any more, even on a message published before.
        doc["buttons"] = [b for b in doc["buttons"] if not (isinstance(b, dict) and b.get("type") == "no_faction")]
    return doc, row[1]


def read_posts(path):
    """{post id: (doc, version)} for every published post."""
    if not Path(path).is_file():
        return {}
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            rows = db.execute("SELECT key, published, version FROM discord_docs"
                              " WHERE key LIKE 'post:%' AND published IS NOT NULL").fetchall()
    except sqlite3.Error:
        return {}
    posts = {}
    for key, text, version in rows:
        try:
            posts[key[5:]] = (json.loads(text), version)
        except ValueError:
            pass
    return posts


def read_link_actions(path, after):
    """Link decisions made in OYB Control since the last one carried out.
    Anything older than a day is left alone, so a lost state file can't
    replay an old unlink over a newer link."""
    if not Path(path).is_file():
        return []
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            return db.execute("SELECT id, kind, target, identity, by FROM link_actions"
                              " WHERE id > ? AND at > ? ORDER BY id", (after, time.time() - 86400)).fetchall()
    except sqlite3.Error:
        return []


def read_staff_alerts(path, after):
    """Alerts OYB Control queued for the staff channel since the last one posted.
    Only recent ones: a stale alert about a teamkiller who left long ago helps nobody.
    Quiet ones are for the panel's Watch page only."""
    if not Path(path).is_file():
        return []
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            quiet = any(r[1] == "quiet" for r in db.execute("PRAGMA table_info(staff_alerts)"))
            return db.execute("SELECT id, server, at, title, text FROM staff_alerts WHERE id > ? AND created > ?"
                              + (" AND quiet = 0" if quiet else "") + " ORDER BY id",
                              (after, time.time() - 900)).fetchall()
    except sqlite3.Error:
        return []


def safe_role(guild, role):
    """Why a role can't go on a button, or None if it can. A button must never
    hand out power, and the bot can only give roles below its own."""
    me = guild.me
    if role.managed or role.is_default():
        return "it belongs to Discord or another bot"
    if role.permissions.value:
        return "it has permissions; button roles must have none"
    if me is None or not me.guild_permissions.manage_roles:
        return "the bot needs Manage Roles"
    if role >= me.top_role:
        return "it sits above the bot's role; move the bot's role higher"
    return None


def build_view(doc, prefix=PREFIX):
    view = discord.ui.View(timeout=None)
    for button in doc["buttons"]:
        kwargs = {"label": button["label"] or None, "row": button["line"] - 1}
        if button["emoji"]:
            kwargs["emoji"] = discord.PartialEmoji.from_str(button["emoji"])
        if button["type"] == "url":
            view.add_item(discord.ui.Button(style=discord.ButtonStyle.link, url=button["url"], **kwargs))
        else:
            view.add_item(discord.ui.Button(style=STYLES[button["style"]],
                                            custom_id=prefix + button["id"], **kwargs))
    return view


def plain_emojis(doc):
    """Phones add an invisible variation selector to many emojis (☕️); Discord
    refuses some of them with it, so this is what's retried without it."""
    return {**doc, "buttons": [{**b, "emoji": b["emoji"].replace("\ufe0f", "")} for b in doc["buttons"]]}


def emoji_culprit(doc, text):
    """Which button Discord named in "components.0.components.R.components.I.emoji", by label.
    R counts the card's text blocks before the button rows."""
    match = re.search(r"components\.(\d+)\.components\.(\d+)\.emoji", text or "")
    if not match:
        return None
    rows = [[b for b in doc["buttons"] if b["line"] == line] for line in range(1, 6)]
    rows = [row for row in rows if row]
    row, index = int(match[1]) - len(post_blocks(doc)), int(match[2])
    if row < len(rows) and index < len(rows[row]):
        button = rows[row][index]
        return button["label"] or button["emoji"]
    return None


async def put_message(channel, message, doc, footer, prefix):
    """Send or edit, retrying once without variation selectors if Discord
    rejects an emoji. Returns the message; raises HTTPException otherwise."""
    if message is not None and message.embeds:
        # A post in the old embed look can't become a card; it is posted again.
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        message = None
    for attempt in (doc, plain_emojis(doc)):
        card = build_card(attempt, WELCOME_MARK if footer == MARKER else POST_MARK, prefix)
        try:
            if message is None:
                return await channel.send(view=card, silent=True,
                                          allowed_mentions=discord.AllowedMentions.none())
            if not look.unchanged(message, card):
                await message.edit(view=card, allowed_mentions=discord.AllowedMentions.none())
            return message
        except discord.HTTPException as exc:
            if "emoji" not in (exc.text or "").lower() or attempt is not doc:
                raise
    raise RuntimeError("unreachable")


def refused(doc, exc):
    culprit = emoji_culprit(doc, exc.text)
    if culprit:
        return f"Discord doesn't accept the emoji on the {culprit} button. Pick another emoji, or leave it blank."
    return (f"Discord refused the message ({exc.text or exc.status}). "
            "Check the emojis and that the bot can post in that channel.")


WELCOME_MARK, POST_MARK = 7121, 7122


def post_blocks(doc):
    """The card's text: the title as a heading, then each section (bold heading, then its text)."""
    blocks = [f"## {doc['title']}"] if doc.get("title") else []
    for section in doc.get("sections", []):
        heading, text = section.get("heading", "").strip(), section.get("text", "").strip()
        if heading or text:
            blocks.append("\n".join(p for p in (f"**{heading}**" if heading else "", text) if p))
    return blocks


def build_card(doc, marker=POST_MARK, prefix=PREFIX):
    return look.Card(build_view(doc, prefix=prefix), *post_blocks(doc), kind=int(doc["colour"][1:], 16), marker=marker)


class Welcome:
    def __init__(self, bot):
        self.bot = bot
        self.path = conf.panel_db()
        self.bridge = Path(conf.panel_bridge())
        self.docs = {}
        self.posts = {}
        self.applied = {}
        self.state = self._load_state()
        # Channels and roles chosen in OYB Control count as if they were in the
        # .env. They are applied again on every tick, so a new channel is used
        # without a restart; picking none goes back to what the .env says.
        self.env = {key: os.environ.get(key) for key in
                    welcome_doc.CHANNEL_KEYS + tuple(k for k, _ in welcome_doc.ROLE_SETTINGS)}
        self.placed = None
        found = read_doc(self.path, "channels")
        if found:
            self.use_channels(found)
            LOG.info("Using the channels and roles published in OYB Control (version %s)", found[1])
        # Names and wording are needed before anything is first drawn at boot.
        found = read_doc(self.path, "names")
        if found:
            self._use_names(found)
        found = read_doc(self.path, "factions")
        if found:
            factions.LOOK.clear()
            factions.LOOK.update(found[0]["factions"])
        from bot.discord import server_notifications, weekly_winners
        for key, target in (("serverinfo", server_notifications.SERVER_INFO),
                            ("matchping", server_notifications.MATCH_PING),
                            ("weekly", weekly_winners.WEEKLY)):
            found = read_doc(self.path, key)
            if found:
                target.clear()
                target.update(found[0])

    def use_channels(self, found):
        picked = {**found[0].get("channels", {}), **found[0].get("roles", {})}
        for key, original in self.env.items():
            value = picked.get(key) or original
            if value:
                os.environ[key] = str(value)
            else:
                os.environ.pop(key, None)
        self.docs["channels"] = found
        # Not "channels": that's the list of Discord channels the panel reads.
        self.state["channels_doc"] = {"version": found[1], "at": int(time.time()), "problems": []}

    async def move_channels(self, guild):
        """Put what the bot keeps in a channel into the newly picked one."""
        now = {key: os.environ.get(key, "") for _, key, _ in welcome_doc.PAGE_CHANNELS}
        now["LEADERBOARD_CHANNEL_ID"] = os.environ.get("LEADERBOARD_CHANNEL_ID", "")
        before, self.placed = self.placed, now
        if before is None:
            return
        for key in now:
            if now[key] == before.get(key):
                continue
            LOG.info("%s changed in OYB Control; moving to channel %s", key, now[key] or "(the default)")
            try:
                await channel_moves.move(self.bot, guild, key)
            except Exception:
                LOG.exception("Couldn't move %s to its new channel", key)

    def _use_names(self, found):
        self.docs["names"] = found
        server_stats.OVERRIDES.clear()
        server_stats.OVERRIDES.update(found[0].get("names", {}))
        server_stats.HIDDEN.clear()
        server_stats.HIDDEN.update(found[0].get("hidden", []))
        logs = dict(found[0].get("logs", {}))
        if logs != server_stats.LOGS:
            server_stats.LOGS.clear()
            server_stats.LOGS.update(logs)
            if getattr(self.bot, "_booted", False) and hasattr(self.bot, "relink_servers"):
                asyncio.get_event_loop().create_task(self.bot.relink_servers())

    def published(self, key):
        found = read_doc(self.path, key)
        if found:
            self.docs[key] = found
        return found is not None

    async def run(self):
        while not self.bot.is_closed():
            try:
                await self.tick()
            except Exception:
                LOG.exception("Welcome sync failed; retrying")
            await asyncio.sleep(INTERVAL)

    async def tick(self):
        guild = self.bot.get_guild(self.bot.config.guild_id)
        if guild is None:
            return
        for key in ("welcome", "greeting", "names", "serverinfo", "bans", "matchping", "weekly", "staffalerts",
                    "factions", "feedback"):
            found = await asyncio.to_thread(read_doc, self.path, key)
            if found:
                self.docs[key] = found
        found = await asyncio.to_thread(read_doc, self.path, "channels")
        if found and found != self.docs.get("channels"):
            self.use_channels(found)
        await self.move_channels(guild)
        names = self.docs.get("names")
        if names and self.state.get("names", {}).get("version") != names[1]:
            await self.apply_names(guild, names)
        info = self.docs.get("serverinfo")
        if info and self.state.get("serverinfo", {}).get("version") != info[1]:
            await self.apply_serverinfo(info)
        looks = self.docs.get("factions")
        if looks and self.state.get("factions", {}).get("version") != looks[1]:
            await self.apply_factions(guild, looks)
        welcome = self.docs.get("welcome")
        if welcome and self.state.get("welcome", {}).get("version") != welcome[1]:
            await self.publish_welcome(guild)
        self.posts = await asyncio.to_thread(read_posts, self.path)
        applied = self.state.setdefault("posts", {})
        for post_id, (doc, version) in self.posts.items():
            if applied.get(post_id, {}).get("version") != version:
                await self.publish_post(guild, post_id, doc, version)
        await self.link_actions(guild)
        await self.staff_alerts(guild)
        ping = self.docs.get("matchping")
        if ping:
            from bot.discord import server_notifications
            server_notifications.MATCH_PING.clear()
            server_notifications.MATCH_PING.update(ping[0])
            self.state["matchping"] = {"version": ping[1], "at": int(time.time()), "problems": []}
        weekly = self.docs.get("weekly")
        if weekly:
            from bot.discord import weekly_winners
            weekly_winners.WEEKLY.clear()
            weekly_winners.WEEKLY.update(weekly[0])
            self.state["weekly"] = {"version": weekly[1], "at": int(time.time()), "problems": []}
        found = self.docs.get("feedback")
        if found:
            feedback.SETTINGS.clear()
            feedback.SETTINGS.update(found[0])
            self.state["feedback"] = {"version": found[1], "at": int(time.time()), "problems": []}
        bans = self.docs.get("bans")
        if bans:
            # The ban DMs and ticket cards read these as they go; nothing to redraw.
            self.state["bans"] = {"version": bans[1], "at": int(time.time()), "problems": []}
        greeting = self.docs.get("greeting")
        if greeting:
            self.state["greeting"] = {"version": greeting[1], "at": int(time.time()), "problems": []}
        self._write_bridge(guild)

    async def link_actions(self, guild):
        links = getattr(self.bot, "account_links", None)
        if links is None:
            return
        from bot.discord.link_review import panel_decision
        done = self.state.setdefault("links", {"last": 0, "results": {}})
        for action_id, kind, target, identity, by in await asyncio.to_thread(
                read_link_actions, self.path, done["last"]):
            try:
                worked, text = await panel_decision(self.bot, guild, kind, target, identity, by)
            except Exception:
                LOG.exception("Link action %s from OYB Control failed", action_id)
                worked, text = False, "Something went wrong; the bot's log has the details."
            LOG.info("Link action %s (%s %s by %s): %s", action_id, kind, target, by, text)
            done["last"] = action_id
            done["results"][str(action_id)] = {"ok": worked, "text": text, "at": int(time.time())}
        for old in sorted(done["results"], key=int)[:-50]:
            del done["results"][old]

    async def staff_alerts(self, guild):
        """Post what OYB Control flagged for staff, like a mass teamkill, in the staff channel."""
        done = self.state.setdefault("staff_alerts", {"last": 0})
        rows = await asyncio.to_thread(read_staff_alerts, self.path, done["last"])
        if not rows:
            return
        channel_id = conf.staff_alert_channel_id()
        channel = guild.get_channel(channel_id) if channel_id else None
        if channel is None:
            LOG.warning("A staff alert is waiting but no channel is picked (Discord → Staff alerts)")
            return
        settings = (self.docs.get("staffalerts") or (welcome_doc.default_staffalerts(), 0))[0]
        for alert_id, server, at, title, text in rows:
            # Each part of the Staff alerts page can ping its own role.
            wanted = welcome_doc.alert_role(settings, title)
            role = by_name(guild, wanted) if wanted else None
            card = look.card(f"## 🚨 {title[:200]}", text[:3500], look.small(look.stamp(at, "f"), "OYB Control · staff alert"),
                             kind="bad", ping=role.mention if role else None)
            try:
                await channel.send(view=card,
                                   allowed_mentions=discord.AllowedMentions(roles=[role] if role else False,
                                                                            everyone=False, users=False))
            except discord.HTTPException as exc:
                LOG.warning("Couldn't post a staff alert in #%s: %s", channel.name, exc.text or exc.status)
                return
            done["last"] = alert_id

    def _link_report(self, guild):
        links = getattr(self.bot, "account_links", None)
        if links is None:
            return None

        def who(discord_id, fallback):
            member = guild.get_member(discord_id)
            return member.display_name if member else (fallback or "")
        pending = [{"token": t, "discord_id": str(d), "member": who(d, n2), "identity": i, "name": n,
                    "created": int(c)} for t, d, i, n, n2, c in links.waiting(guild.id)]
        linked = [{"discord_id": str(d), "member": who(d, n2), "identity": i, "name": n or "",
                   "at": int(a), "how": v} for d, i, a, v, n, n2 in links.linked(guild.id)]
        return {"pending": pending, "linked": linked}

    async def apply_names(self, guild, found):
        """Everywhere a server's name shows: the stat channel, the #servers
        card, the notification buttons; match posts pick it up as they go."""
        self._use_names(found)
        problems = []
        stats = getattr(self.bot, "server_stats", None)
        if stats is not None:
            try:
                await stats.tick()
            except discord.HTTPException:
                problems.append("Couldn't rename the SERVER STATUS channels yet; the bot will keep trying.")
        refresh = getattr(self.bot, "refresh_servers", None)
        if refresh is not None:
            await refresh()
        channel = getattr(self.bot, "notification_channel", None)
        if channel is not None:
            try:
                from bot.discord.notification_roles import prepare_notifications
                await prepare_notifications(self.bot, guild, channel)
            except discord.HTTPException:
                problems.append("Couldn't update the match-notification buttons; check Manage Roles.")
        self.state["names"] = {"version": found[1], "at": int(time.time()), "problems": problems}
        LOG.info("Server names now %s", found[0].get("names", {}))

    async def apply_factions(self, guild, found):
        """Rename and recolour the faction roles and redraw the faction picker."""
        factions.LOOK.clear()
        factions.LOOK.update(found[0]["factions"])
        try:
            problems = await ensure_faction_roles(self.bot, guild)
            await factions.refresh_picker(self.bot, guild)
        except discord.HTTPException:
            LOG.exception("Couldn't update the faction roles")
            problems = ["Couldn't update the faction roles; the bot needs Manage Roles."]
        self.state["factions"] = {"version": found[1], "at": int(time.time()), "problems": problems}

    async def apply_serverinfo(self, found):
        from bot.discord import server_notifications
        server_notifications.SERVER_INFO.clear()
        server_notifications.SERVER_INFO.update(found[0])
        problems = []
        refresh = getattr(self.bot, "refresh_servers", None)
        if refresh is not None:
            await refresh()
        else:
            problems.append("The #servers card isn't set up on this bot.")
        self.state["serverinfo"] = {"version": found[1], "at": int(time.time()), "problems": problems}

    async def publish_post(self, guild, post_id, doc, version):
        """Post it, edit it in place, move it, or take it down."""
        old = self.state["posts"].get(post_id, {})
        record = {"version": version, "at": int(time.time()), "problems": [],
                  "channel_id": old.get("channel_id"), "message_id": old.get("message_id")}
        self.state["posts"][post_id] = record
        before = guild.get_channel(old.get("channel_id") or 0)
        if doc.get("deleted") or (old.get("channel_id") and old["channel_id"] != doc.get("channel_id")):
            if isinstance(before, discord.TextChannel) and old.get("message_id"):
                try:
                    await (await before.fetch_message(old["message_id"])).delete()
                except discord.HTTPException:
                    pass
            record["channel_id"] = record["message_id"] = None
            if doc.get("deleted"):
                return
        channel = guild.get_channel(doc.get("channel_id") or 0)
        if not isinstance(channel, discord.TextChannel):
            record["problems"].append("Pick a channel the bot can see and post in.")
            return
        for button in doc["buttons"]:
            if button["type"] in ("role", "pick"):
                _, why = await self._role(guild, button)
                if why:
                    record["problems"].append(f"The {button['label'] or button['emoji']} button: {why}")
        try:
            message = None
            if record["message_id"]:
                try:
                    message = await channel.fetch_message(record["message_id"])
                except discord.NotFound:
                    message = None
            message = await put_message(channel, message, doc, None, f"oyb:p:{post_id}:")
            record["channel_id"], record["message_id"] = channel.id, message.id
            LOG.info("Published post %s version %s in #%s", post_id, version, channel.name)
        except discord.HTTPException as exc:
            LOG.warning("Discord refused post %s: %s", post_id, exc.text)
            record["problems"].append(refused(doc, exc))

    async def publish_welcome(self, guild):
        doc, version = self.docs["welcome"]
        problems = []
        channel_id = doc.get("channel_id") or onboarding_channel_id()
        channel = guild.get_channel(channel_id) if channel_id else None
        record = {"version": version, "at": int(time.time()), "problems": problems,
                  "channel_id": channel_id, "message_id": self.state.get("welcome", {}).get("message_id")}
        if not isinstance(channel, discord.TextChannel):
            problems.append("Pick a channel the bot can see and post in.")
            self.state["welcome"] = record
            return
        if any(b["type"] in ("faction", "no_faction") for b in doc["buttons"]):
            try:
                await ensure_faction_roles(self.bot, guild)
            except discord.HTTPException:
                problems.append("Couldn't set up the faction roles; the bot needs Manage Roles.")
        for button in doc["buttons"]:
            if button["type"] in ("role", "pick"):
                role, why = await self._role(guild, button)
                if why:
                    problems.append(f"The {button['label'] or button['emoji']} button: {why}")
        try:
            message = await self._find_message(guild, channel, record["message_id"])
            message = await put_message(channel, message, doc, MARKER, PREFIX)
            record["message_id"], record["channel_id"] = message.id, channel.id
            LOG.info("Published Start here version %s in #%s", version, channel.name)
        except discord.HTTPException as exc:
            LOG.warning("Discord refused Start here: %s", exc.text)
            problems.append(refused(doc, exc))
        self.state["welcome"] = record
        self._write_bridge(guild)

    async def _find_message(self, guild, channel, message_id):
        old = self.state.get("welcome", {})
        if message_id and old.get("channel_id") and old["channel_id"] != channel.id:
            # Moved to another channel: take the old one down.
            before = guild.get_channel(old["channel_id"])
            if isinstance(before, discord.TextChannel):
                try:
                    await (await before.fetch_message(message_id)).delete()
                except discord.HTTPException:
                    pass
            message_id = None
        if message_id:
            try:
                return await channel.fetch_message(message_id)
            except discord.HTTPException:
                pass
        async for message in channel.history(limit=50):
            if message.author.id == self.bot.user.id and (look.marked(message, WELCOME_MARK) or any(
                    e.footer and e.footer.text == MARKER for e in message.embeds)):
                return message
        return None

    async def _role(self, guild, button):
        """The button's role, made if it's new. (role, problem)."""
        role = guild.get_role(button["role_id"]) if button.get("role_id") else None
        if role is None and button.get("role_name"):
            role = discord.utils.get(guild.roles, name=button["role_name"])
            if role is None:
                try:
                    role = await guild.create_role(name=button["role_name"], permissions=discord.Permissions.none(),
                                                   mentionable=False, reason="OYB Control button role")
                except discord.HTTPException:
                    return None, f"couldn't create the {button['role_name']} role; the bot needs Manage Roles"
        if role is None:
            return None, "its role no longer exists; pick another"
        why = safe_role(guild, role)
        return role, (f"can't hand out {role.name}: {why}" if why else None)

    # Buttons

    async def handle(self, interaction):
        custom_id = (interaction.data or {}).get("custom_id", "")
        if interaction.type != discord.InteractionType.component or not custom_id.startswith(
                (PREFIX, "oyb:p:", feedback.PREFIX)):
            return False
        if interaction.guild_id != self.bot.config.guild_id:
            await say(interaction, "Use this in the OYB server.")
            return True
        if custom_id.startswith(feedback.PREFIX):
            await feedback.press(self.bot, interaction)
            return True
        if custom_id.startswith("oyb:p:"):
            post_id, _, button_id = custom_id[6:].partition(":")
            found = self.posts.get(post_id)
            button = next((b for b in found[0]["buttons"] if b["id"] == button_id), None) if found else None
            if button is None or button["type"] not in ("link", "progress", "role", "pick", "feedback"):
                await say(interaction, "That button has been changed. Scroll up to the latest message.")
                return True
            if button["type"] == "link":
                from bot.discord.join_oyb import LinkModal
                await interaction.response.send_modal(LinkModal(self.bot))
            elif button["type"] == "feedback":
                await feedback.open_form(self.bot, interaction)
            elif button["type"] == "progress":
                await ack(interaction)
                await say(interaction, progress(self.bot, interaction.guild, interaction.user))
            else:
                await ack(interaction)
                await say(interaction, await self._press_role(interaction, button, found[0]))
            return True
        found = self.docs.get("welcome")
        button = next((b for b in found[0]["buttons"] if b["id"] == custom_id[len(PREFIX):]), None) if found else None
        if button is None:
            await say(interaction, "That button has been changed. Scroll up to the latest message.")
            return True
        kind = button["type"]
        if kind == "link":
            from bot.discord.join_oyb import LinkModal
            await interaction.response.send_modal(LinkModal(self.bot))
        elif kind == "progress":
            await ack(interaction)
            await say(interaction, progress(self.bot, interaction.guild, interaction.user))
        elif kind == "feedback":
            await feedback.open_form(self.bot, interaction)
        elif kind == "faction":
            await pick_faction(self.bot, interaction, button["faction"])
        elif kind == "no_faction":
            await skip_faction(self.bot, interaction)
        elif kind in ("role", "pick"):
            await ack(interaction)
            await say(interaction, await self._press_role(interaction, button, found[0]))
        return True

    async def _press_role(self, interaction, button, doc):
        guild, member = interaction.guild, interaction.user
        if button["linked_only"] and not self.bot.account_links.identities(guild.id, member.id):
            return "Link your Reforger account first, then press this again."
        role, why = await self._role(guild, button)
        if why:
            LOG.warning("Button %s: %s", button["id"], why)
            return "That button isn't working right now. Give an admin a shout."
        try:
            if button["type"] == "role":
                if role in member.roles:
                    await member.remove_roles(role, reason="OYB button")
                    return f"Removed **{role.name}**."
                await member.add_roles(role, reason="OYB button")
                return f"You've got **{role.name}**. Press again to remove it."
            group = [b for b in doc["buttons"] if b["type"] == "pick" and b["group"] == button["group"]]
            others = []
            for other in group:
                if other["id"] != button["id"]:
                    other_role, other_why = await self._role(guild, other)
                    if other_role is not None and not other_why and other_role in member.roles:
                        others.append(other_role)
            locked = any(b["locked"] for b in group)
            if role in member.roles:
                if locked:
                    return f"You're locked to **{role.name}**. Ask an admin if you need to change."
                await member.remove_roles(role, reason="OYB button")
                return f"Removed **{role.name}**."
            if others and locked:
                return f"You're locked to **{others[0].name}**. Ask an admin if you need to change."
            if others:
                await member.remove_roles(*others, reason="OYB button: swapped in group")
            await member.add_roles(role, reason="OYB button")
            extra = f" (swapped from {', '.join(r.name for r in others)})" if others else ""
            return f"You've got **{role.name}**{extra}." + (" That's locked in now." if locked else "")
        except discord.HTTPException:
            return "I couldn't change your roles. Give an admin a shout."

    # Join greeting

    async def greet(self, member):
        if member.bot or member.guild.id != self.bot.config.guild_id:
            return
        found = await asyncio.to_thread(read_doc, self.path, "greeting") or self.docs.get("greeting")
        if not found:
            LOG.info("%s joined; no greeting has been published", member.display_name)
            return
        doc = found[0]
        if not doc.get("enabled") or not doc.get("text"):
            LOG.info("%s joined; the greeting is turned off", member.display_name)
            return
        start = self.state.get("welcome", {}).get("channel_id") or onboarding_channel_id()
        text = welcome_doc.fill_greeting(doc["text"], member.mention, member.display_name, member.guild.name,
                                         member.guild.member_count or 0, f"<#{start}>" if start else "Start here")
        mentions = discord.AllowedMentions(users=[member], roles=False, everyone=False)
        try:
            if doc["where"] == "dm":
                await member.send(text, allowed_mentions=mentions)
                LOG.info("Greeted %s by DM", member.display_name)
            else:
                channel = member.guild.get_channel(doc.get("channel_id") or 0)
                if not isinstance(channel, discord.TextChannel):
                    LOG.warning("%s joined; can't find the greeting channel %s", member.display_name,
                                doc.get("channel_id"))
                    return
                await channel.send(text, allowed_mentions=mentions)
                LOG.info("Greeted %s in #%s", member.display_name, channel.name)
        except discord.HTTPException as exc:
            LOG.warning("Couldn't greet %s: %s (DMs closed, or the bot can't post there)", member.display_name,
                        exc.text or exc.status)

    # What the panel reads back

    def _load_state(self):
        try:
            data = json.loads(self.bridge.read_text())
            return {k: data[k] for k in ("welcome", "greeting", "names", "serverinfo", "bans", "posts", "matchping", "weekly", "links", "factions", "feedback")
                    if isinstance(data.get(k), dict)}
        except (OSError, ValueError):
            return {}

    def _write_bridge(self, guild):
        me = guild.me
        roles = []
        for role in sorted(guild.roles, key=lambda r: -r.position):
            if role.is_default() or role.managed:
                continue
            roles.append({"id": str(role.id), "name": role.name, "colour": f"#{role.colour.value:06x}",
                          "problem": safe_role(guild, role)})
        channels = [{"id": str(c.id), "name": c.name, "category": c.category.name if c.category else ""}
                    for c in guild.text_channels]
        servers = [{"id": s.id, "default": server_stats.default_label(s), "label": server_stats.label_for(s),
                    "enabled": s.enabled, "settings": getattr(s, "settings", ""),
                    "log_dir": getattr(s, "log_dir", ""), "hidden": s.id in server_stats.HIDDEN}
                   for s in getattr(self.bot.config, "servers", [])]
        from bot.discord import server_notifications
        configured = [s for s in getattr(self.bot.config, "servers", []) if hasattr(s, "rules")]
        card = {"title": server_notifications.SERVERS_TITLE, "intro": server_notifications.SERVERS_INTRO,
                "rules_title": server_notifications.RULES_TITLE,
                "rules": server_notifications.default_rules(self.bot) if configured else ""}
        data = {"updated": int(time.time()), "guild": guild.name, "roles": roles, "channels": channels,
                "servers": servers, "card": card,
                "categories": [{"id": str(c.id), "name": c.name} for c in getattr(guild, "categories", [])],
                "ban_settings": _ban_settings(self.path),
                "settings_now": settings_now(self.bot),
                "member_events": bool(self.bot.intents.members),
                "member_role": member_role_name(),
                "start_channel": str(onboarding_channel_id() or ""),
                "link_requests": self._link_report(guild),
                **{k: v for k, v in self.state.items()}}
        try:
            self.bridge.parent.mkdir(parents=True, exist_ok=True)
            partial = self.bridge.with_name(self.bridge.name + ".part")
            partial.write_text(json.dumps(data))
            partial.replace(self.bridge)
        except OSError:
            LOG.warning("Couldn't write %s for OYB Control", self.bridge)


def _ban_settings(path):
    from bot.discord.ban_roles import ban_settings
    settings = dict(ban_settings(path))
    settings["ticket_channel"] = str(settings["ticket_channel"] or "")
    settings["ticket_categories"] = [str(c) for c in settings["ticket_categories"]]
    return settings


def settings_now(bot):
    """The channels and roles the bot is using right now, as the panel shows them."""
    from bot import config
    now = {key: os.getenv(key, "") for key in welcome_doc.CHANNEL_KEYS}
    for key, read in (("ONBOARDING_CHANNEL_ID", config.onboarding_channel_id),
                      ("LIVE_BOARD_CHANNEL_ID", config.live_board_channel_id),
                      ("GAME_LEADERBOARD_CHANNEL_ID", config.game_leaderboard_channel_id),
                      ("LEADERBOARD_CHANNEL_ID", config.leaderboard_channel_id),
                      ("FACTION_CHANNEL_ID", config.faction_channel_id)):
        now[key] = str(read() or "")
    for key, channel in (("MATCH_ALERT_CHANNEL_ID", getattr(bot, "announce_channel", None)),
                         ("SERVERS_CHANNEL_ID", getattr(bot, "_server_channel", None))):
        if channel is not None and not now[key]:
            now[key] = str(channel.id)
    links = getattr(bot, "account_links", None)
    if hasattr(links, "review_settings") and not now["LINK_REVIEW_CHANNEL_ID"]:
        review = links.review_settings(bot.config.guild_id)["channel"]
        now["LINK_REVIEW_CHANNEL_ID"] = str(review or "")
    now["MEMBER_ROLE_NAME"] = config.member_role_name()
    now["UNVERIFIED_ROLE_NAME"] = config.unverified_role_name()
    return now
