"""One self-updating message with this week's heli kills, and nothing else.

It edits itself every minute. When the week turns over (Monday 00:00 Boston,
the same as the main board) the old message is left as that week's final
result and a new one is started underneath. Previous and Next page through everyone;
the page is shared, the same as on the main board.
"""
import asyncio
from datetime import timedelta
import logging
import time

import discord

from bot.config import heli_board_channel_id
from bot.discord import look
from bot.discord.leaderboard_display import retry_delay
from bot.mortar import heights
from bot.storage.combat_store import killer_spots, linked_names, week_start
from bot.tracking.combat_ingestor import backfill_spots
from bot.storage.panel_saves import heli_check
from bot.tracking.heli import heli_kills

LOG = logging.getLogger('reforger.heliboard')
POLL = 60
MARKER = 'OYB-HELI'
SHOWN = 25
MARK = 7104


def standings(db, guild, ground, start, end=None):
    """[(name, heli kills)] for linked players, most first. `guild` is the Discord guild, so a member
    with no approved name shows under their Discord name, the same as on the main board."""
    spots = killer_spots(db, start, end)
    counted = heli_kills(spots, ground, heli_check(spots))
    names = linked_names(db, guild.id)
    members = {}
    for identity, kills in counted.items():
        if identity in names:
            member_id, name = names[identity]
            total, known = members.get(member_id, (0, None))
            members[member_id] = (total + kills, known or name)
    rows = []
    for member_id, (kills, name) in members.items():
        member = guild.get_member(member_id) if not name else None
        rows.append((name or (member.display_name if member else f'Member {member_id}'), kills))
    return sorted(rows, key=lambda r: (-r[1], r[0].lower()))


def week_tag(start):
    return f'{MARKER} {start:%Y-%m-%d}'


def week_line(start):
    return f'Week of {start:%d %b %Y}'


def page_count(rows):
    return max(1, (len(rows) + SHOWN - 1) // SHOWN)


def board_blocks(rows, start, page=0, final=False):
    if rows:
        offset = page * SHOWN
        shown = rows[offset:offset + SHOWN]
        place = max(3, len(str(offset + len(shown))))
        lines = [f"{'#':>{place}} {'Name':{look.NAME}}{'Kills':>6}"]
        for position, (name, kills) in enumerate(shown, offset + 1):
            lines.append(f'{position:>{place}} {look.clean_name(name):{look.NAME}}{kills:>6}')
        body = '```\n' + '\n'.join(lines) + '\n```'
        if final and len(rows) > SHOWN:
            body += f'\n…and {len(rows) - SHOWN} more'
    else:
        body = 'No heli kills yet this week.'
    status = 'final result' if final else 'updates every minute · resets Monday'
    return ['## 🚁 Heli kills' + (' · final' if final else ' · this week'), body, '---',
            look.small(week_line(start), f'{len(rows)} pilots & gunners'),
            look.small('Kills from a helicopter only', status)]


def board_card(rows, start, final=False):
    """The board without page buttons, which is how a finished week is left."""
    return look.card(*board_blocks(rows, start, final=final), kind='house' if final else 'info', marker=MARK)


class HeliView(discord.ui.LayoutView):
    """This week's board and its page buttons, kept working across restarts."""

    def __init__(self, board):
        super().__init__(timeout=None)
        self.board = board
        self.previous = discord.ui.Button(label='◀ Previous', custom_id='oyb:heli:previous:v1')
        self.indicator = discord.ui.Button(label='Page 1 / 1', custom_id='oyb:heli:page:v1', disabled=True)
        self.next = discord.ui.Button(label='Next ▶', custom_id='oyb:heli:next:v1',
                                      style=discord.ButtonStyle.primary)
        self.previous.callback = lambda interaction: self.board.turn_page(interaction, -1)
        self.next.callback = lambda interaction: self.board.turn_page(interaction, 1)
        self.indicator.callback = lambda interaction: interaction.response.defer()
        self.show([], week_start(), 0)

    def show(self, rows, start, page):
        pages = page_count(rows)
        self.previous.disabled = page == 0
        self.next.disabled = page >= pages - 1
        self.indicator.label = f'Page {page + 1} / {pages}'
        self.clear_items()
        container = discord.ui.Container(accent_colour=look.colour('info'), id=MARK)
        for block in board_blocks(rows, start, page):
            container.add_item(discord.ui.Separator() if block == '---' else discord.ui.TextDisplay(block))
        container.add_item(discord.ui.ActionRow(self.previous, self.indicator, self.next))
        self.add_item(container)

    async def interaction_check(self, interaction):
        message = self.board.message
        if message is not None and interaction.message.id == message.id:
            return True
        await interaction.response.send_message('This board is still starting or has been replaced. Try again in a minute.',
                                                ephemeral=True)
        return False

    async def on_error(self, interaction, error, item):
        LOG.error('Heli board button failed', exc_info=(type(error), error, error.__traceback__))
        text = 'The heli board is unavailable right now. Try again shortly.'
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await interaction.response.send_message(text, ephemeral=True)


def ours(message, bot_id, start):
    """This week's board: a card of ours, or one in the old embed look (which gets posted again)."""
    if message.author.id != bot_id:
        return False
    if look.marked(message, MARK):
        return week_line(start) in look.message_text(message)
    return any(str(e.footer.text).startswith(week_tag(start)) for e in message.embeds)


class HeliBoard:
    def __init__(self, bot):
        self.bot = bot
        self.message = None
        self.week = None
        self.shown = None
        self.retry_at = 0
        self.failures = 0
        self.view = HeliView(self)
        self.rows = []
        self.page = 0
        self.lock = asyncio.Lock()
        self.last_click = float('-inf')

    def register(self):
        if heli_board_channel_id() is not None:
            self.bot.add_view(self.view)

    async def channel(self, guild):
        wanted = heli_board_channel_id()
        channel = guild.get_channel(wanted)
        if not isinstance(channel, discord.TextChannel):
            try:
                channel = await guild.fetch_channel(wanted)
            except discord.HTTPException:
                channel = None
        if not isinstance(channel, discord.TextChannel):
            LOG.warning('HELI_BOARD_CHANNEL_ID %s is not a text channel I can see', wanted)
            return None
        return channel

    async def adopt(self, channel, start):
        """After a restart, take this week's board back over instead of posting a second one."""
        async for message in channel.history(limit=50):
            if ours(message, self.bot.user.id, start):
                return message
        return None

    async def tick(self, now=None):
        async with self.lock:
            await self.update(now)

    async def turn_page(self, interaction, step):
        await interaction.response.defer()
        async with self.lock:
            now = time.time()
            if now < self.retry_at or now - self.last_click < 2 or self.message is None:
                await interaction.followup.send('Please wait a moment before changing pages again.', ephemeral=True)
                return
            self.last_click = now
            self.page = max(0, min(self.page + step, page_count(self.rows) - 1))
            self.view.show(self.rows, self.week, self.page)
            # Until the edit lands, what the message shows isn't known, so the next tick puts it right.
            self.shown = None
            await self.show(self.view)
            self.shown = look.view_fingerprint(self.view)

    async def update(self, now=None):
        if time.time() < self.retry_at:
            return
        ground = heights.load()
        if ground is None:
            await asyncio.to_thread(heights.ensure)
            ground = heights.load()
            if ground is None:
                return
        try:
            guild = self.bot.get_guild(self.bot.config.guild_id)
            if guild is None:
                return
            channel = await self.channel(guild)
            if channel is None:
                return
            db = self.bot.account_links.db
            start = week_start(now)
            if self.week is not None and self.week != start and self.message is not None:
                # The week is over: leave the old board as its final result.
                last = standings(db, guild, ground, self.week, start)
                await self.show(board_card(last, self.week, final=True))
                LOG.info('Heli board for the week of %s finalised', self.week.date())
                self.message, self.shown, self.page = None, None, 0
            if self.week != start:
                self.week = start
                self.message = await self.adopt(channel, start)
                if self.message is not None and self.message.embeds:
                    # A board in the old embed look can't become a card; post it again.
                    await self.message.delete()
                    self.message = None
            self.rows = standings(db, guild, ground, start)
            self.page = min(self.page, page_count(self.rows) - 1)
            self.view.show(self.rows, start, self.page)
            shown = look.view_fingerprint(self.view)
            if self.message is None:
                self.message = await channel.send(view=self.view, silent=True,
                                                  allowed_mentions=discord.AllowedMentions.none())
                LOG.info('Heli board posted for the week of %s: %s', start.date(), self.message.id)
            elif shown != self.shown:
                await self.show(self.view)
            self.shown = shown
            self.failures, self.retry_at = 0, 0
        except discord.NotFound:
            # Someone deleted the board; post a fresh one next time.
            self.message, self.shown, self.week = None, None, None
        except Exception as error:
            self.failures += 1
            self.retry_at = time.time() + retry_delay(error, self.failures)
            LOG.warning('Heli board update failed; retrying later',
                        exc_info=(type(error), error, error.__traceback__))

    async def show(self, card):
        if self.message.embeds:
            await self.message.delete()
            self.message = await self.message.channel.send(view=card, silent=True,
                                                           allowed_mentions=discord.AllowedMentions.none())
        else:
            await self.message.edit(view=card, allowed_mentions=discord.AllowedMentions.none())

    async def run(self):
        if heli_board_channel_id() is None:
            return
        await self.bot.wait_until_ready()
        await asyncio.to_thread(heights.ensure)
        try:
            since = (week_start() - timedelta(days=1)).date()
            database = self.bot.account_links.db.execute('PRAGMA database_list').fetchone()[2]
            filled = await asyncio.to_thread(backfill_spots, database, self.bot.config.servers, since)
            if filled:
                LOG.info('Added killer positions to %s kills from this week\'s logs', filled)
        except Exception:
            LOG.exception('Could not add positions to this week\'s earlier kills; carrying on')
        while not self.bot.is_closed():
            await self.tick()
            await asyncio.sleep(POLL)
