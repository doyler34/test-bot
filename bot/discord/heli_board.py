"""One self-updating message with this week's heli kills, and nothing else.

It edits itself every minute. When the week turns over (Monday 00:00 Boston,
the same as the main board) the old message is left as that week's final
result and a new one is started underneath.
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


def board_card(rows, start, final=False):
    if rows:
        place = max(3, len(str(min(len(rows), SHOWN))))
        lines = [f"{'#':>{place}} {'Name':{look.NAME}}{'Kills':>6}"]
        for position, (name, kills) in enumerate(rows[:SHOWN], 1):
            lines.append(f'{position:>{place}} {look.clean_name(name):{look.NAME}}{kills:>6}')
        body = '```\n' + '\n'.join(lines) + '\n```'
    else:
        body = 'No heli kills yet this week.'
    status = 'final result' if final else 'updates every minute · resets Monday'
    return look.card('## 🚁 Heli kills' + (' · final' if final else ' · this week'), body, '---',
                     look.small(week_line(start), f'{len(rows)} pilots & gunners'),
                     look.small('Kills from a helicopter only', status),
                     kind='house' if final else 'info', marker=MARK)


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
                self.message, self.shown = None, None
            if self.week != start:
                self.week = start
                self.message = await self.adopt(channel, start)
                if self.message is not None and self.message.embeds:
                    # A board in the old embed look can't become a card; post it again.
                    await self.message.delete()
                    self.message = None
            card = board_card(standings(db, guild, ground, start), start)
            shown = look.view_fingerprint(card)
            if self.message is None:
                self.message = await channel.send(view=card, silent=True,
                                                  allowed_mentions=discord.AllowedMentions.none())
                LOG.info('Heli board posted for the week of %s: %s', start.date(), self.message.id)
            elif shown != self.shown:
                await self.show(card)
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
