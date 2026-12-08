"""One durable public leaderboard, using the existing combat query and bot state."""
import asyncio
import json
import logging
import math
import time

import discord
from bot.config import staging_enabled, leaderboard_channel_id
from bot.discord import look
from bot.discord.leaderboard_command import MARK, PAGE_SIZE, leaderboard_blocks, side_of, standings
from bot.storage.combat_store import week_start, window_sides
from bot.discord.server_layout import guild_channels

LOG = logging.getLogger('reforger.leaderboard')
CHANNEL_NAME = 'leaderboard'
MARKER = 'OYB-LEADERBOARD'
POLL = 15
DEBOUNCE = 30
RECONCILE = 300


def privileged(target):
    permissions = getattr(target, 'guild_permissions', None) or getattr(target, 'permissions', None)
    return permissions is not None and any(getattr(permissions, flag, False) for flag in
        ('administrator', 'manage_guild', 'manage_channels', 'manage_messages', 'moderate_members'))


def overwrites(guild, existing=None):
    result = dict(existing or {})
    # Explicit ordinary-role/member grants can override @everyone denies.
    for target in set(result) | {guild.default_role, guild.me}:
        overwrite = discord.PermissionOverwrite.from_pair(*result.get(target, discord.PermissionOverwrite()).pair())
        if target == guild.me:
            overwrite.update(view_channel=True, read_message_history=True, send_messages=True,
                             embed_links=True, manage_messages=True, pin_messages=True)
        elif target == guild.default_role or not privileged(target):
            overwrite.update(view_channel=not staging_enabled(), read_message_history=True, send_messages=False,
                create_public_threads=False, create_private_threads=False, send_messages_in_threads=False,
                add_reactions=False, use_external_stickers=False, use_external_apps=False,
                use_application_commands=False, send_polls=False, send_voice_messages=False)
        result[target] = overwrite
    return result


def owned(message, bot_id):
    """Our weekly board: the Components V2 card, or one left from the old embed look."""
    if message.author.id != bot_id:
        return False
    return look.marked(message, MARK) or any(
        e.title == 'OYB LEADERBOARD' and
        (str(e.footer.text).startswith(MARKER) or
         ('Player kills' in str(e.footer.text) and 'All servers' in str(e.footer.text)))
        for e in message.embeds)


def retry_delay(error, failures):
    values = [getattr(error, 'retry_after', None)]
    headers = getattr(getattr(error, 'response', None), 'headers', {}) or {}
    values += [headers.get('Retry-After'), headers.get('X-RateLimit-Reset-After')]
    try:
        values.append(json.loads(getattr(error, 'text', '')).get('retry_after'))
    except (ValueError, TypeError, AttributeError):
        pass
    delays = []
    for value in values:
        try:
            delay = float(value)
            if math.isfinite(delay) and delay >= 0:
                delays.append(delay)
        except (TypeError, ValueError):
            pass
    return max([min(900, 30 * 2 ** min(failures - 1, 5))] + delays)


class LeaderboardView(discord.ui.LayoutView):
    """The board and its page buttons as one persistent Components V2 card."""

    def __init__(self, display):
        super().__init__(timeout=None)
        self.display = display
        self.previous = discord.ui.Button(label='◀ Previous', custom_id='oyb:leaderboard:previous:v1')
        self.indicator = discord.ui.Button(label='Page 1 / 1', custom_id='oyb:leaderboard:page:v1', disabled=True)
        self.next = discord.ui.Button(label='Next ▶', custom_id='oyb:leaderboard:next:v1',
                                      style=discord.ButtonStyle.primary)
        self.previous.callback = lambda interaction: self.display.turn_page(interaction, -1)
        self.next.callback = lambda interaction: self.display.turn_page(interaction, 1)
        self.indicator.callback = lambda interaction: interaction.response.defer()
        self.show(leaderboard_blocks([], 0), 0, 0)

    def show(self, blocks, page, count):
        pages = max(1, (count + PAGE_SIZE - 1) // PAGE_SIZE)
        self.previous.disabled = page == 0
        self.next.disabled = page >= pages - 1
        self.indicator.label = f'Page {page + 1} / {pages}'
        self.clear_items()
        container = discord.ui.Container(accent_colour=look.colour('house'), id=MARK)
        for block in blocks:
            container.add_item(discord.ui.Separator() if block == '---' else discord.ui.TextDisplay(block))
        container.add_item(discord.ui.ActionRow(self.previous, self.indicator, self.next))
        self.add_item(container)

    async def interaction_check(self, interaction):
        if (interaction.guild_id == self.display.bot.config.guild_id and
                self.display.message_id == interaction.message.id):
            return True
        await interaction.response.send_message('This leaderboard has been replaced or is still starting. Please use the pinned message.', ephemeral=True)
        return False

    async def on_error(self, interaction, error, item):
        LOG.error('Leaderboard control failed', exc_info=(type(error), error, error.__traceback__))
        text = 'The leaderboard is temporarily unavailable. Please try again shortly.'
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await interaction.response.send_message(text, ephemeral=True)


class LeaderboardDisplay:
    def __init__(self, bot):
        self.bot = bot
        self.view = LeaderboardView(self)
        self.lock = asyncio.Lock()
        self.message_id = None
        self.last_rows = None
        self.dirty_at = None
        self.reconcile_at = 0
        self.retry_at = 0
        self.failures = 0
        self.last_click = float('-inf')
        self.registered = False

    def register(self):
        if not self.registered:
            self.bot.add_view(self.view)
            self.registered = True
            LOG.info('Leaderboard persistent controls registered')

    def rows(self, guild):
        result = []
        db = self.bot.account_links.db
        sides = window_sides(db, guild.id, week_start())
        for member_id, kills, deaths, name in standings(db, guild.id):
            member = guild.get_member(member_id)
            result.append((name or (member.display_name if member else f'Member {member_id}'), kills, deaths,
                           side_of(sides, member_id)))
        return result

    async def _lock(self, channel, guild, set_topic=False):
        """Best-effort keep the channel display-only. Never block posting the
        board if we lack Manage Channels/Roles here — the board matters more."""
        desired = overwrites(guild, channel.overwrites)
        change_topic = set_topic and channel.topic != MARKER
        if desired == channel.overwrites and not change_topic:
            return channel
        kwargs = dict(overwrites=desired, reason='Keep OYB leaderboard display-only')
        if change_topic:
            kwargs['topic'] = MARKER
        try:
            return await channel.edit(**kwargs)
        except discord.HTTPException:
            LOG.warning("Could not lock the leaderboard channel (needs Manage Channels/Roles); posting anyway")
            return channel

    async def channel(self, guild, state):
        # An admin can pin the board to one channel by id; then we never create
        # or search, which sidesteps Discord's channel-create rate limit.
        pinned = leaderboard_channel_id()
        if pinned:
            channel = guild.get_channel(pinned)
            if not isinstance(channel, discord.TextChannel):
                try:
                    fetched = await guild.fetch_channel(pinned)
                except discord.HTTPException:
                    fetched = None
                channel = fetched if isinstance(fetched, discord.TextChannel) else None
            if channel is None:
                raise RuntimeError(f"LEADERBOARD_CHANNEL_ID {pinned} is not a text channel I can see")
            channel = await self._lock(channel, guild, set_topic=True)
            if state['channel'] != channel.id:
                await self._take_down(guild, state)
                state.update(channel=channel.id, message=None)
                self.bot.store.save_leaderboard(state)
            return channel
        # Steady state: the saved channel is in the gateway cache, so resolve it
        # without a REST channel-list call every refresh.
        channel = None
        if state['channel']:
            cached = guild.get_channel(state['channel'])
            if isinstance(cached, discord.TextChannel):
                channel = cached
        if channel is None:
            # Cache miss/first run: REST inventory avoids duplicate creation when
            # the gateway cache lags.
            channels = [c for c in await guild_channels(guild) if isinstance(c, discord.TextChannel)]
            channel = next((c for c in channels if c.id == state['channel']), None)
            if channel is None:
                matches = [c for c in channels if c.topic == MARKER or c.name.casefold() == CHANNEL_NAME.casefold()]
                channel = min(matches, key=lambda c: c.id) if matches else None
                if channel:
                    LOG.info('Leaderboard channel found: %s', channel.id)
        if channel is None:
            channel = await guild.create_text_channel(CHANNEL_NAME, topic=MARKER,
                overwrites=overwrites(guild), reason='OYB permanent leaderboard')
            LOG.info('Leaderboard channel created: %s', channel.id)
        else:
            channel = await self._lock(channel, guild)
        if state['channel'] != channel.id:
            await self._take_down(guild, state)
            state.update(channel=channel.id, message=None)
            self.bot.store.save_leaderboard(state)
        return channel

    async def _take_down(self, guild, state):
        """The board moved channel: remove it from the old one."""
        old = guild.get_channel(state['channel']) if state['channel'] else None
        if not isinstance(old, discord.TextChannel) or not state['message']:
            return
        try:
            message = await old.fetch_message(state['message'])
            if owned(message, self.bot.user.id):
                await message.delete()
        except discord.HTTPException:
            pass

    async def refresh(self, guild, state, rows, reconcile=False):
        channel = await self.channel(guild, state)
        message = None
        if state['message']:
            try:
                candidate = await channel.fetch_message(state['message'])
                if owned(candidate, self.bot.user.id):
                    message = candidate
            except discord.NotFound:
                LOG.info('Leaderboard recovery after deleted message %s', state['message'])
        # Full-channel scan is recovery only (the known message is missing);
        # a routine reconcile with a live message re-asserts it without the scan.
        history = []
        if message is None:
            history = [m async for m in channel.history(limit=None)]
        old_boards = [m for m in history if owned(m, self.bot.user.id)]
        if message is None and old_boards:
            message = min(old_boards, key=lambda m: (not m.pinned, m.id))
            LOG.info('Leaderboard message found: %s', message.id)
        page = max(0, min(state['page'], max(0, (len(rows) - 1) // PAGE_SIZE)))
        state['page'] = page
        self.view.show(leaderboard_blocks(rows, page, week_start()), page, len(rows))
        replaced = set()
        if message is not None and (message.embeds or message.content):
            # A board from the old embed look can't become a Components V2 message; post it anew.
            replaced.add(message.id)
            try:
                await message.delete()
            except discord.NotFound:
                pass
            message = None
        if message is None:
            message = await channel.send(view=self.view, silent=True,
                                         allowed_mentions=discord.AllowedMentions.none())
            LOG.info('Leaderboard message created: %s', message.id)
        elif not look.unchanged(message, self.view):
            message = await message.edit(view=self.view, allowed_mentions=discord.AllowedMentions.none())
            LOG.info('Leaderboard refreshed: message %s, page %s', message.id, page + 1)
        else:
            LOG.debug('Leaderboard unchanged; edit skipped')
        state['message'] = message.id
        self.bot.store.save_leaderboard(state)
        self.message_id = message.id
        if message.reactions:
            await message.clear_reactions()
        if not message.pinned:
            await message.pin(reason='OYB permanent leaderboard')
            # Includes the pin system notice; remove only notices this bot generated.
            history = [m async for m in channel.history(limit=None)]
            old_boards = [m for m in history if owned(m, self.bot.user.id)]
        board_ids = {m.id for m in old_boards} | {message.id} | replaced
        cleanup = [m for m in history if
            (m.id != message.id and owned(m, self.bot.user.id)) or
            (m.author.id == self.bot.user.id and m.type == discord.MessageType.pins_add and
             m.reference and m.reference.message_id in board_ids)]
        for old in cleanup[:20]:
            try:
                await old.delete()
            except discord.NotFound:
                pass
        if cleanup:
            LOG.info('Cleaned %s old bot leaderboard messages/notices', min(20, len(cleanup)))

    def failed(self, error, state=None):
        self.failures += 1
        delay = retry_delay(error, self.failures)
        self.retry_at = time.time() + delay
        self.reconcile_at = 0
        if state is not None:
            try:
                state['retry_at'] = self.retry_at
                self.bot.store.save_leaderboard(state)
            except Exception:
                LOG.warning('Could not persist leaderboard retry; keeping in memory')
        LOG.warning('Leaderboard refresh failed%s; retry scheduled in %.0fs',
                    ' (rate limited)' if getattr(error, 'status', None) == 429 or isinstance(error, discord.RateLimited) else '',
                    delay, exc_info=(type(error), error, error.__traceback__))

    async def tick(self):
        async with self.lock:
            now = time.time()
            if now < self.retry_at:
                return
            state = None
            try:
                state = self.bot.store.leaderboard(self.bot.config.guild_id)
                self.retry_at = max(self.retry_at, state['retry_at'])
                if now < self.retry_at:
                    return
                guild = self.bot.get_guild(self.bot.config.guild_id)
                if guild is None:
                    raise RuntimeError('Leaderboard guild unavailable')
                rows = self.rows(guild)
                if rows != self.last_rows:
                    self.last_rows = rows
                    if self.dirty_at is None:
                        self.dirty_at = now + DEBOUNCE
                reconcile = now >= self.reconcile_at
                if not reconcile and (self.dirty_at is None or now < self.dirty_at):
                    return
                await self.refresh(guild, state, rows, reconcile=reconcile)
                self.dirty_at = None
                if reconcile:
                    self.reconcile_at = time.time() + RECONCILE
                self.failures = 0
                self.retry_at = 0
                if state['retry_at']:
                    state['retry_at'] = 0
                    self.bot.store.save_leaderboard(state)
            except Exception as error:
                self.failed(error, state)

    async def turn_page(self, interaction, step):
        # Acknowledge before network/SQLite work; everybody shares this page.
        await interaction.response.defer()
        if self.lock.locked():
            await interaction.followup.send('The leaderboard is updating; try again shortly.', ephemeral=True)
            return
        async with self.lock:
            state = None
            try:
                now = time.time()
                state = self.bot.store.leaderboard(self.bot.config.guild_id)
                if interaction.message.id != state['message']:
                    await interaction.followup.send('Please use the current pinned leaderboard.', ephemeral=True)
                    return
                if now < max(self.retry_at, state['retry_at']) or now - self.last_click < 2:
                    await interaction.followup.send('Please wait a moment before changing pages again.', ephemeral=True)
                    return
                self.last_click = now
                guild = interaction.guild
                rows = self.rows(guild)
                state['page'] = max(0, min(state['page'] + step, max(0, (len(rows) - 1) // PAGE_SIZE)))
                # Persist the selected page before Discord, so an interrupted edit retries it.
                self.bot.store.save_leaderboard(state)
                await self.refresh(guild, state, rows)
                self.last_rows = rows
                self.dirty_at = None
            except Exception as error:
                self.failed(error, state)
                await interaction.followup.send('The leaderboard is temporarily unavailable; an automatic retry is scheduled.', ephemeral=True)

    async def run(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            await self.tick()
            await asyncio.sleep(POLL)
