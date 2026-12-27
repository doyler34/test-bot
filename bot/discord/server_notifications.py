"""Create read-only server channels and delete match alerts after 30 minutes."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
import time
from pathlib import Path

import discord

from bot.config import (mortar_command_enabled, mortar_map_config, mortar_session_ttl, mortar_web_base_url,
                        mortar_web_host, mortar_web_port, staging_enabled)
from bot.storage.notification_store import NotificationStore
from bot.discord import look
from bot.discord.server_stats import label_for, format_elapsed
from bot.tracking.reforger_monitor import ReforgerMonitor
from bot.core import OybBot
from bot.discord.category_timer import CategoryTimers
from bot.storage.account_links import AccountLinks
from bot.discord.join_oyb import prepare_join_channel
from bot.ranks.rank_sync import RankSync
from bot.discord.ban_roles import BanRoles
from bot.discord.ban_tickets import BanTickets
from bot.discord.welcome import Welcome
from bot.discord.rank_command import RankCommand
from bot.storage.combat_store import migrate as migrate_combat
from bot.tracking.combat_ingestor import CombatIngestor
from bot.discord.stats_command import StatsCommand
from bot.discord.mortar_command import MortarCommand
from bot.discord.help_command import HelpCommand
from bot.web.server import MortarWeb
from bot.discord.leaderboard_display import LeaderboardDisplay
from bot.discord.weekly_winners import WeeklyWinners
from bot.discord.heli_board import HeliBoard
from bot.discord.dev_guide import DevGuide
from bot.discord.live_board import LiveBoard
from bot.discord.match_results import MatchResults
from bot.ranks.message_xp import award_message
from bot.storage.maintenance import Maintenance
from bot.discord.server_stats import ServerStats
from bot.discord import server_stats
from bot import config as conf

logger = logging.getLogger("reforger.notifications")
ANNOUNCEMENT_TTL = 30 * 60
SERVERS_MARKER = "OYB • Servers • Settings, rules and match notifications"
SERVERS_CARD_MARKER = "OYB • Servers overview"
RULES_MARKER = "OYB • In-game rules"
ANNOUNCE_MARKER = "OYB • Match announcements"
OLD_LAYOUT_GONE = "__old_layout_gone__"


def server_status_line(bot, server):
    if not server.enabled:
        return "⚫ Coming soon — not active yet."
    match = getattr(bot, "match_times", {}).get(server.id)
    if match is not None:
        return f"🟢 **Match live** — started <t:{int(match[0])}:t> · {format_elapsed(match)}"
    monitor = next((m for sid, m in getattr(bot, "monitors", []) if sid == server.id), None)
    if monitor is not None and getattr(monitor, "online", False):
        return "🟡 Online — waiting for a match to start."
    return "🔴 Offline — server is not running."


SERVERS_TITLE = "🎮 OYB Servers"
SERVERS_INTRO = ("Live status for all OYB servers. When a match starts, the announcements channel "
                 "pings whoever opted in to that server's alerts. This channel is read-only.")
RULES_TITLE = "🎮 OYB · In-game rules"
# Wording published from OYB Control; anything left blank there keeps the above.
SERVER_INFO: dict = {}
PING_TITLE = "🟢 {server} — match started"
PING_TEXT = "A new match is live. Join the server!"
# The match-started post, as published from OYB Control.
MATCH_PING: dict = {}


def ping_title(name):
    return (MATCH_PING.get("title") or PING_TITLE).replace("{server}", name)[:256]


def default_rules(bot):
    return next((s.rules for s in bot.config.servers if s.enabled), bot.config.servers[0].rules)


SERVERS_MARK, RULES_MARK, PING_MARK = 7118, 7119, 7120


def servers_blocks(bot):
    """Live status and settings of every server not hidden in OYB Control."""
    blocks = [f"## {SERVER_INFO.get('title') or SERVERS_TITLE}", SERVER_INFO.get("intro") or SERVERS_INTRO]
    settings = SERVER_INFO.get("settings", {})
    for server in bot.config.servers:
        if server.id in server_stats.HIDDEN:
            continue
        blocks += ["---", f"### {label_for(server)}\n{server_status_line(bot, server)}\n"
                          f"**Settings:** {(settings.get(server.id) or server.settings)[:900]}"]
    return blocks


def rules_blocks(bot, room=look.TEXT_LIMIT):
    """The universal in-game rules (identical across all servers), cut to the room left in the message."""
    title = f"## {SERVER_INFO.get('rules_title') or RULES_TITLE}"
    rules = SERVER_INFO.get("rules") or default_rules(bot)
    room = max(200, room - len(title) - 10)
    return [title, rules if len(rules) <= room else rules[:room - 1].rstrip() + "…"]


def servers_card(bot):
    """One message: the status card, then the rules card under it. Discord allows 4000
    characters of text per message, so the rules get whatever the status leaves."""
    status = servers_blocks(bot)
    rules = rules_blocks(bot, look.TEXT_LIMIT - look.text_of(status))
    view = look.card(*status, kind="good", marker=SERVERS_MARK)
    view.add_item(look.card(*rules, kind="info", marker=RULES_MARK).children[0])
    return view


def readonly_overwrites(guild, hidden=False):
    return {
        guild.default_role: discord.PermissionOverwrite(
            view_channel=not hidden, read_message_history=True, send_messages=False,
            create_public_threads=False, create_private_threads=False,
            send_messages_in_threads=False, add_reactions=False,
            use_application_commands=False, use_external_apps=False,
        ),
        guild.me: discord.PermissionOverwrite(
            view_channel=True, read_message_history=True, send_messages=True,
            embed_links=True,
        ),
    }


def owns_message(message, user_id, marker):
    if message.author.id != user_id:
        return False
    if marker == SERVERS_CARD_MARKER and look.marked(message, SERVERS_MARK):
        return True
    return any(embed.footer.text == marker for embed in message.embeds)


class NotificationBot(OybBot):
    def __init__(self, config):
        super().__init__(config.guild_id)
        self.allowed_mentions = discord.AllowedMentions.none()
        self.config = config
        self.store = NotificationStore(config.state_path)
        self.account_links = AccountLinks(conf.account_links_db(str(Path(config.state_path).with_name("account_links.sqlite3"))))
        self.channels_by_server = {}
        self._server_channel = None
        self._servers_card_id = None
        self.announce_channel = None
        self.roles_by_server = {}
        # Wall clock for Discord timestamps; monotonic time for precise elapsed.
        self.match_times = {}
        self.category_timers = CategoryTimers(self)
        self._dirty_cards = set()
        self.notification_role_lock = asyncio.Lock()
        self.monitors = []
        self._jobs = []
        self._trackers = []
        self._server_jobs = {}
        self.rank_sync = RankSync(self)
        self.rank_command = RankCommand(self)
        migrate_combat(self.account_links.db)
        self.stats_command = StatsCommand(self)
        self.mortar_web = MortarWeb(
            base_url=mortar_web_base_url(), host=mortar_web_host(), port=mortar_web_port(),
            ttl=mortar_session_ttl(), config=mortar_map_config())
        self.mortar_command = MortarCommand(self)
        self.help_slash = HelpCommand(self)
        self.leaderboard_display = LeaderboardDisplay(self)
        self.weekly_winners = WeeklyWinners(self)
        self.match_results = MatchResults(self)
        self.live_board = LiveBoard(self)
        self.heli_board = HeliBoard(self)
        self.dev_guide = DevGuide(self)
        self.combat_ingestor = CombatIngestor(self)
        self.server_stats = ServerStats(self)
        self.maintenance = Maintenance(self)
        self.ban_roles = BanRoles(self)
        self.ban_tickets = BanTickets(self)
        self.welcome = Welcome(self)
        self._boot_lock = asyncio.Lock()
        self._booted = False
        # Each feature runs as its own cog, started in this order once the
        # channels are ready. BOT_FEATURES_OFF switches any of them off.
        self.feature("match_alerts", owner=self, job="delivery_loop")
        self.feature("ranks", owner=self.rank_sync, job="run", slash=(self.rank_command.command,))
        self.feature("message_xp", events={"on_message": self.award_post})
        self.feature("combat", owner=self.combat_ingestor, job="run",
                     slash=(self.stats_command.command, self.stats_command.lifetime_command))
        self.feature("leaderboard", owner=self.leaderboard_display, job="run")
        self.feature("weekly_winners", owner=self.weekly_winners, job="run")
        self.feature("live_board", owner=self.live_board, job="run", close="close")
        self.feature("match_results", owner=self.match_results, close="close")
        self.feature("heli_board", owner=self.heli_board, job="run")
        self.feature("server_stats", owner=self.server_stats, job="run")
        self.feature("maintenance", owner=self.maintenance, job="run")
        self.feature("ban_roles", owner=self.ban_roles, job="run")
        self.feature("ban_tickets", events={"on_guild_channel_create": self.ticket_channel,
                                            "on_thread_create": self.ticket_thread})
        self.feature("welcome", owner=self.welcome, job="run",
                     events={"on_member_join": self.arrival, "on_interaction": self.start_here})
        self.feature("mortar", owner=self.mortar_web, job="run", close="close",
                     slash=(self.mortar_command.command,) if mortar_command_enabled() else ())
        self.feature("help", slash=(self.help_slash.command,))
        self.feature("dev_guide", owner=self.dev_guide, job="run", events={"on_interaction": self.dev_page})

    async def setup_hook(self):
        self.leaderboard_display.register()
        self.heli_board.register()
        from bot.discord.link_review import AdminPanelView, ReviewButtons
        from bot.discord.factions import FactionView
        from bot.discord.onboarding import OnboardingView
        from bot.discord.notification_roles import ServersNotificationView
        # First, so servers switched on in OYB Control get their button and card like the rest.
        server_stats.apply_links(self)
        self.add_view(ServersNotificationView(self))
        self.add_view(AdminPanelView(self))
        self.add_view(ReviewButtons(self))
        self.add_view(FactionView(self))
        self.add_view(OnboardingView(self))
        await self.load_features()
        self._jobs.append(asyncio.create_task(self.sync_commands()))

    async def arrival(self, member):
        """Label an arrival so staff can see who is still at the gate. Needs
        ENABLE_MEMBERS_INTENT; without it Discord never sends this event."""
        if member.guild.id != self.config.guild_id:
            return
        logger.info("%s joined the Discord", member.display_name)
        try:
            from bot.discord.onboarding import mark_unverified
            await mark_unverified(self, member.guild, member)
        except Exception:
            logger.exception("Could not label %s unverified", member.id)
        try:
            await self.welcome.greet(member)
        except Exception:
            logger.exception("Could not greet %s", member.id)

    async def start_here(self, interaction):
        try:
            await self.welcome.handle(interaction)
        except Exception:
            logger.exception("Start here button failed")

    async def dev_page(self, interaction):
        try:
            await self.dev_guide.handle(interaction)
        except Exception:
            logger.exception("Dev guide button failed")

    async def award_post(self, message):
        await award_message(self, message)

    async def ticket_channel(self, channel):
        try:
            await self.ban_tickets.channel_created(channel)
        except Exception:
            logger.exception("Checking new channel %s for a banned player failed", channel.id)

    async def ticket_thread(self, thread):
        try:
            await self.ban_tickets.thread_created(thread)
        except Exception:
            logger.exception("Checking new thread %s for a banned player failed", thread.id)

    async def on_ready(self):
        async with self._boot_lock:
            if self._booted:
                return
            guild = self.get_guild(self.config.guild_id)
            if guild is None or guild.me is None:
                logger.error("Configured Discord server not found; invite the bot first.")
                await self.close()
                return
            try:
                # Each piece is set up on its own. One channel the bot cannot
                # touch used to abort the whole sequence, so a single bad
                # permission took the linking panel and onboarding down with it.
                try:
                    await self.prepare_servers(guild)
                except Exception:
                    logger.exception("Servers channel unavailable; the rest of setup continues")
                try:
                    await self.prepare_announcement_channel(guild)
                except Exception:
                    logger.exception("Announcements channel unavailable; alerts fall back to #servers")
                try:
                    from bot.config import onboarding_channel_id
                    # The Start here panel carries the linking button, so a
                    # separate #join-oyb would be a second door to the same room.
                    if onboarding_channel_id() is None:
                        await prepare_join_channel(self, guild, readonly_overwrites(guild, hidden=staging_enabled()))
                except Exception:
                    logger.exception("Join OYB channel unavailable; check Manage Channels")
                try:
                    from bot.config import faction_channel_id
                    from bot.discord.factions import prepare_faction_picker
                    pinned = faction_channel_id()
                    if pinned:
                        target = guild.get_channel(pinned)
                        if not isinstance(target, discord.TextChannel):
                            logger.warning("FACTION_CHANNEL_ID %s is not a text channel I can see", pinned)
                            target = None
                    else:
                        from bot.config import onboarding_channel_id
                        row = self.account_links.db.execute(
                            "SELECT channel FROM join_channel WHERE guild=?", (guild.id,)).fetchone()
                        target = guild.get_channel(row[0]) if row else None
                        if target is None and onboarding_channel_id():
                            target = guild.get_channel(onboarding_channel_id())
                    if isinstance(target, discord.TextChannel):
                        await prepare_faction_picker(self, guild, target)
                except Exception:
                    logger.exception("Faction picker unavailable; check Manage Roles")
                    target = None
                try:
                    # The channel people pick a faction in is also where they
                    # pick which servers are allowed to ping them.
                    if isinstance(target, discord.TextChannel):
                        from bot.discord.notification_roles import prepare_notifications
                        await prepare_notifications(self, guild, target)
                except Exception:
                    logger.exception("Match-notification roles unavailable; check Manage Roles")
                try:
                    from bot.config import onboarding_channel_id
                    from bot.discord.onboarding import prepare_onboarding
                    start = onboarding_channel_id()
                    target = guild.get_channel(start) if start else None
                    if start and not isinstance(target, discord.TextChannel):
                        logger.warning("ONBOARDING_CHANNEL_ID %s is not a text channel I can see", start)
                    elif isinstance(target, discord.TextChannel):
                        await prepare_onboarding(self, guild, target)
                except Exception:
                    logger.exception("Onboarding panel unavailable; check Manage Roles/Channels")
                try:
                    from bot.discord.link_review import prepare_review_channel
                    await prepare_review_channel(self, guild)
                except Exception:
                    logger.exception("Link-request review channel unavailable; check Manage Channels/Roles")
                await self.retire_old_layout(guild)
                try:
                    await self.server_stats.prepare(guild)
                except Exception:
                    logger.exception("Live server-stats channels unavailable; check Manage Channels")
            except Exception:
                logger.exception("Channel setup failed. Check bot permissions.")
                await self.close()
                return
            self._booted = True
            for server in self.config.servers:
                if server.enabled:
                    self._start_monitor(server)
            self.start_features()
            logger.info("Ready: one combined servers card + announcements channel; %s active game monitors",
                        len(self.monitors))

    def _start_monitor(self, server):
        """Follow one game server's logs: match start / end, playtime. Kept per server so OYB Control can
        point a server at another AMP instance without restarting the bot (relink_servers)."""
        async def started(elapsed, server=server):
            age = max(0.0, elapsed)
            self.match_times[server.id] = (time.time() - age, time.monotonic() - age)
            self.live_board.start(server.id, label_for(server),
                                  datetime.fromtimestamp(time.time() - age))
            self._dirty_cards.add(server.id)
            await self.refresh_servers()
            await self.server_stats.tick()  # push the state change immediately
            monitor = next(m for sid, m in self.monitors if sid == server.id)
            # Recovered old matches must not trigger a fresh notification.
            if elapsed >= ANNOUNCEMENT_TTL:
                return
            if server.id in MATCH_PING.get("off", []):
                logger.info("Match alerts for %s are turned off in OYB Control", server.id)
                return
            now = time.time()
            channel = self.announce_channel or self.channels_by_server.get(server.id)
            if channel is None:
                return
            self.store.enqueue(
                server.id, monitor.session_key, channel.id,
                label_for(server), now - elapsed, now,
            )

        async def ended(server=server):
            self.live_board.finish(server.id)
            played = self.match_times.pop(server.id, None)
            if played is not None:
                # Post that match's own board once the ingestor has the
                # closing kills; the window is the match's own span.
                self.match_results.schedule(
                    server.id, label_for(server),
                    datetime.fromtimestamp(played[0]), datetime.now())
            self._dirty_cards.add(server.id)
            await self.refresh_servers()
            await self.server_stats.tick()  # push the state change immediately

        monitor = ReforgerMonitor(
            log_dir=server.log_dir, on_session_start=started,
            on_session_end=ended, stale_seconds=self.config.stale_seconds,
            a2s_host=server.a2s_host, a2s_port=server.a2s_port,
        )
        self.monitors.append((server.id, monitor))
        jobs = [asyncio.create_task(monitor.run())]
        if conf.playtime_enabled():
            from bot.tracking.playtime_tracker import Tracker
            tracker = Tracker(server.log_dir,
                              conf.playtime_db(),
                              server.id)
            self._trackers.append(tracker)
            jobs.append(asyncio.create_task(tracker.run()))
        self._jobs.extend(jobs)
        self._server_jobs[server.id] = jobs

    async def relink_servers(self):
        """OYB Control changed which logs a server follows: stop its old monitor and start one on the new logs."""
        before = {s.id: s for s in self.config.servers}
        server_stats.apply_links(self)
        for server in self.config.servers:
            old = before.get(server.id)
            if old is not None and old.log_dir == server.log_dir and old.enabled == server.enabled:
                continue
            for job in self._server_jobs.pop(server.id, []):
                job.cancel()
            self.monitors = [(sid, m) for sid, m in self.monitors if sid != server.id]
            self._trackers = [tr for tr in self._trackers if getattr(tr, "server", None) != server.id]
            self.match_times.pop(server.id, None)
            if server.enabled:
                self._start_monitor(server)
            logger.info("%s now follows %s (set in OYB Control)", server.id, server.log_dir or "nothing")
            self._dirty_cards.add(server.id)

    async def _servers_channel(self, guild):
        picked = conf.servers_channel_id()
        if picked:
            # A channel picked in OYB Control is used as it is: not renamed or locked.
            channel = guild.get_channel(picked)
            if isinstance(channel, discord.TextChannel):
                return channel
            logger.warning("SERVERS_CHANNEL_ID %s is not a text channel I can see; using #servers", picked)
        matches = [c for c in guild.text_channels if c.topic == SERVERS_MARKER]
        if len(matches) > 1:
            raise RuntimeError("Multiple managed #servers channels; resolve duplicates.")
        channel = matches[0] if matches else None
        if channel is None:
            record = self.store.channel("servers")
            saved = guild.get_channel(record["channel"]) if record else None
            if isinstance(saved, discord.TextChannel) and saved.topic == SERVERS_MARKER:
                channel = saved
        overwrites = readonly_overwrites(guild, hidden=staging_enabled())
        if channel is None:
            channel = await guild.create_text_channel(
                "servers", topic=SERVERS_MARKER, overwrites=overwrites,
                reason="OYB read-only server information and match notifications")
        else:
            await channel.edit(name="servers", overwrites=overwrites, category=None,
                               sync_permissions=False, reason="Restore read-only server channel permissions")
        return channel

    async def prepare_servers(self, guild):
        """One combined #servers card: every server's live status, settings and rules."""
        channel = await self._servers_channel(guild)
        self._server_channel = channel
        for server in self.config.servers:
            self.channels_by_server[server.id] = channel
        record = self.store.channel("servers")
        card = None
        if record and record["channel"] != channel.id and record["info"]:
            before = guild.get_channel(record["channel"])
            if isinstance(before, discord.TextChannel):
                try:
                    old = await before.fetch_message(record["info"])
                    if owns_message(old, self.user.id, SERVERS_CARD_MARKER):
                        await old.delete()
                except discord.HTTPException:
                    pass
        if record and record["channel"] == channel.id and record["info"]:
            try:
                candidate = await channel.fetch_message(record["info"])
                if owns_message(candidate, self.user.id, SERVERS_CARD_MARKER):
                    card = candidate
            except discord.NotFound:
                pass
        if card is None:
            async for candidate in channel.history(limit=50):
                if owns_message(candidate, self.user.id, SERVERS_CARD_MARKER):
                    card = candidate
                    break
        if card is not None and card.embeds:
            # The card in the old embed look can't become the new one; post it again.
            try:
                await card.delete()
            except discord.HTTPException:
                pass
            card = None
        view = servers_card(self)
        if card is None:
            card = await channel.send(view=view, silent=True,
                                      allowed_mentions=discord.AllowedMentions.none())
        elif not look.unchanged(card, view):
            await card.edit(view=view, allowed_mentions=discord.AllowedMentions.none())
        self._servers_card_id = card.id
        self.store.save_channel("servers", channel.id, card.id)
        # Remove the retired per-server cards (each carried an 'In-game rules' embed).
        async for old in channel.history(limit=50):
            if old.id != card.id and old.author.id == self.user.id and any(
                    e.footer and e.footer.text and "In-game rules" in e.footer.text for e in old.embeds):
                try:
                    await old.delete()
                except discord.NotFound:
                    pass

    async def prepare_announcement_channel(self, guild):
        """Resolve where match-start alerts post: MATCH_ALERT_CHANNEL_ID, else the one
        used last time, else the announcements channel, else a created #announcements."""
        channel = None
        configured = conf.match_alert_channel_id()
        if configured:
            candidate = guild.get_channel(configured)
            if isinstance(candidate, discord.TextChannel):
                channel = candidate
        record = self.store.channel("__announce__")
        if channel is None and record:
            candidate = guild.get_channel(record["channel"])
            if isinstance(candidate, discord.TextChannel):
                channel = candidate
        if channel is None:
            channel = next((c for c in guild.text_channels
                            if "announcement" in c.name.casefold()), None)
        if channel is None:
            channel = await guild.create_text_channel(
                "announcements", topic=ANNOUNCE_MARKER, overwrites=readonly_overwrites(guild),
                reason="OYB match-start announcements")
        self.announce_channel = channel
        self.store.save_channel("__announce__", channel.id)
        return channel

    async def retire_old_layout(self, guild):
        """One-off move from the per-server channels and timer categories to #servers and
        SERVER STATS. Runs until a pass finds nothing old left, then never again."""
        if self.store.channel(OLD_LAYOUT_GONE):
            return
        from bot.discord.server_layout import cleanup_legacy_layout, remove_timer_categories
        finished = await cleanup_legacy_layout(self, guild)
        finished = await remove_timer_categories(self, guild) and finished
        if finished:
            self.store.save_channel(OLD_LAYOUT_GONE, 0)
            logger.info("The old channel layout is gone; that clean-up won't run again")

    async def refresh_servers(self):
        record = self.store.channel("servers")
        if not record or not record["info"] or self._server_channel is None:
            return
        try:
            message = self._server_channel.get_partial_message(record["info"])
            await message.edit(view=servers_card(self), allowed_mentions=discord.AllowedMentions.none())
            self._dirty_cards.clear()
        except discord.HTTPException:
            logger.exception("Could not refresh the servers card; retry pending")

    async def delivery_loop(self):
        cleaned = 0
        swept = 0
        while not self.is_closed():
            if self._dirty_cards:
                await self.refresh_servers()
            for row in self.store.pending():
                try:
                    await self.deliver_or_delete(row)
                except Exception:
                    logger.exception("Announcement retry pending for %s", row["server"])
            if time.monotonic() - cleaned >= 300:
                guild = self.get_guild(self.config.guild_id)
                if guild:
                    await self.retire_old_layout(guild)
                cleaned = time.monotonic()
            if time.monotonic() - swept >= 3600:
                from bot.discord.link_review import prune_handled
                guild = self.get_guild(self.config.guild_id)
                if guild:
                    try:
                        gone = await prune_handled(self, guild)
                        if gone:
                            logger.info("Cleared %s handled link-request alerts", gone)
                    except Exception:
                        logger.exception("Link-request channel sweep failed; will retry")
                swept = time.monotonic()
            await asyncio.sleep(5)

    async def deliver_or_delete(self, row):
        channel = self.get_channel(row["channel"])
        if channel is None:
            try:
                channel = await self.fetch_channel(row["channel"])
            except discord.NotFound:
                self.store.finish(row)
                return
        if not isinstance(channel, discord.TextChannel):
            raise RuntimeError("Announcement channel is not a text channel.")
        if row["message"] is not None:
            if time.time() >= row["started"] + ANNOUNCEMENT_TTL:
                try:
                    await channel.get_partial_message(row["message"]).delete()
                except discord.NotFound:
                    pass
                self.store.finish(row)
                logger.info("Deleted expired announcement for %s", row["server"])
            return

        # Recover an accepted send if the process died before saving its message ID.
        after = datetime.fromtimestamp(row["queued"] - 5, timezone.utc)
        message = None
        async for candidate in channel.history(limit=None, after=after):
            if candidate.author.id == self.user.id and (any(
                e.timestamp is not None
                and int(e.timestamp.timestamp()) == int(row["started"])
                and e.title in (ping_title(row["name"]), f"🟢 {row['name']} — match started")
                for e in candidate.embeds
            ) or (look.marked(candidate, PING_MARK)
                  and f"Started <t:{int(row['started'])}:R>" in look.message_text(candidate)
                  and f"## {ping_title(row['name'])}" in look.message_text(candidate))):
                message = candidate
                break
        if message is None:
            if time.time() >= row["started"] + ANNOUNCEMENT_TTL:
                self.store.finish(row)
                return
            text = (MATCH_PING.get("text") or PING_TEXT).replace("{server}", row["name"])
            # Only the people who asked for this server's alerts. With no role
            # to mention the card still goes up, quietly, rather than falling
            # back to pinging the whole guild.
            role = self.roles_by_server.get(row["server"]) if MATCH_PING.get("ping", True) else None
            card = look.card(f"## {ping_title(row['name'])}", f"{text}\nStarted <t:{int(row['started'])}:R>.",
                             look.small(f"Expires <t:{int(row['started'] + ANNOUNCEMENT_TTL)}:R> "
                                        "(30 minutes after match start)", "match notifications"),
                             kind="live", marker=PING_MARK, ping=role.mention if role is not None else None)
            message = await channel.send(
                view=card,
                allowed_mentions=discord.AllowedMentions(
                    everyone=False, users=False, roles=[role] if role else False,
                    replied_user=False))
            logger.info("Discord accepted match announcement for %s", row["server"])
        expires = row["started"] + ANNOUNCEMENT_TTL
        self.store.sent(row, message.id, expires)
        if expires <= time.time():
            try:
                await message.delete()
            except discord.NotFound:
                pass
            self.store.finish(row)

    async def close(self):
        await self.stop_features()
        for task in self._jobs:
            task.cancel()
        if self._jobs:
            await asyncio.gather(*self._jobs, return_exceptions=True)
        await super().close()
        # The database stays open until the surrounding runner finishes callbacks.


async def run_notifications(config):
    import signal
    bot = NotificationBot(config)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    try:
        async with bot:
            run_task = asyncio.create_task(bot.start(config.token))
            stop_task = asyncio.create_task(stop.wait())
            try:
                done, _ = await asyncio.wait(
                    {run_task, stop_task}, return_when=asyncio.FIRST_COMPLETED
                )
                if run_task in done:
                    await run_task
            finally:
                await bot.close()
                run_task.cancel()
                stop_task.cancel()
                await asyncio.gather(run_task, stop_task, return_exceptions=True)
    finally:
        for tracker in bot._trackers:
            tracker.close()
        bot.store.close()
        bot.account_links.close()
