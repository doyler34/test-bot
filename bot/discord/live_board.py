"""One self-updating results board per running match.

The board is posted when a match starts, edits itself while the match runs and
stands as the final result once it ends - one message per match, not a live
message followed by a second results post.
"""
import asyncio
from datetime import datetime
import logging
import time

import discord

from bot.config import game_leaderboard_channel_id, live_board_channel_id
from bot.discord.leaderboard_command import match_bases, match_outcome, match_rows, outcome_lines, table
from bot.discord.leaderboard_display import retry_delay
from bot.discord.match_results import CHUNK, duration, heading, match_tag, server_letter, titled
from bot.storage.combat_store import match_number

LOG = logging.getLogger('reforger.liveboard')
POLL = 30
# A running match is green so it reads as on air at a glance; a finished one
# goes back to the house colour every other OYB board uses.
LIVE = 0x3BA55D
HOUSE = 0xA9BC8C
# Wait for the ingestor's closing pass before the board is called final.
SETTLE = 45
MARKER = 'OYB-LIVE'
# A Discord message allows 6000 characters across its embeds. A board row is 38
# characters and a Reforger server tops out at 128 slots, so even a full server
# fits inside two embeds in a single message with room to spare.


def board_embeds(server_name, rows, start, end=None, tag=None, bases=None, war=''):
    """The board as embeds for one message: live while `end` is None."""
    blocks, position = [], 0
    while position < len(rows):
        size = len(rows) - position
        while size > 1 and len(table(rows[position:position + size], position)) > CHUNK:
            size -= 1
        blocks.append(table(rows[position:position + size], position))
        position += size
    embeds = []
    for index, block in enumerate(blocks or ['```text\nNo linked players yet\n```']):
        embed = discord.Embed(colour=HOUSE if end else LIVE, description=block)
        if index == 0:
            embed.title = titled('🏁 Match results' if end else '🔴 LIVE',
                                 tag, server_name)
            head = heading(war, bases if end else None)
            if head:
                embed.description = head + '\n' + block
        embeds.append(embed)
    closed = end or start
    span = duration(start, end or datetime.now())
    embeds[-1].set_footer(text=(
        f'{MARKER}\n{len(rows)} players • {span} • '
        f'{start:%d %b %H:%M}' + (f'–{closed:%H:%M}' if end else ' • updates every 30s') + '\n'
        'Player kills only • * switched sides • Counts toward the weekly board'))
    return embeds


def ours(message, bot_id, server_name):
    return message.author.id == bot_id and any(
        str(e.footer.text).startswith(MARKER) and server_name in str(e.title)
        for e in message.embeds)


class LiveBoard:
    def __init__(self, bot):
        self.bot = bot
        self.matches = {}
        self.lock = asyncio.Lock()
        self.retry_at = 0
        self.failures = 0
        self._tasks = set()

    def start(self, server_id, server_name, started):
        """A match opened. The board itself is posted on the next tick, once a
        linked player has actually taken the field."""
        if live_board_channel_id() is None:
            return
        self.matches[server_id] = dict(name=server_name, started=started, message=None,
                                       rows=None, searched=False,
                                       tag=self.tag(server_id, started))

    def tag(self, server_id, started):
        """This match's own name, #0001A upwards per server. A match that cannot
        be numbered still gets a board - it just goes out without the number."""
        try:
            return match_tag(server_id, match_number(self.bot.account_links.db,
                                                     server_id, started))
        except Exception:
            LOG.exception('Could not number the %s match', server_id)
            return None

    def finish(self, server_id):
        if server_id not in self.matches:
            return
        task = asyncio.create_task(self._finalise(server_id, time.time()))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _finalise(self, server_id, ended):
        try:
            await asyncio.sleep(SETTLE)
            match = self.matches.pop(server_id, None)
            if match is None or match['message'] is None:
                return
            async with self.lock:
                results = game_leaderboard_channel_id()
                if results and results != live_board_channel_id():
                    # The finished game is posted to the past games channel, so the live
                    # channel doesn't keep a second copy.
                    try:
                        await match['message'].delete()
                    except discord.HTTPException:
                        pass
                    LOG.info('Live board removed for %s; its results go to the past games channel',
                             match['name'])
                    return
                guild = self.bot.get_guild(self.bot.config.guild_id)
                if guild is None:
                    return
                rows = self.rows(guild, server_id, match['started'], datetime.fromtimestamp(ended))
                bases, _ = match_bases(self.bot.account_links, server_id, match['started'],
                                       datetime.fromtimestamp(ended))
                war = self.war(server_id, match['started'], datetime.fromtimestamp(ended))
                await match['message'].edit(
                    embeds=board_embeds(match['name'], rows, match['started'],
                                        datetime.fromtimestamp(ended), match['tag'], bases, war),
                    allowed_mentions=discord.AllowedMentions.none())
            LOG.info('Live board finalised for %s (%s players)', match['name'], len(rows))
        except asyncio.CancelledError:
            raise
        except Exception:
            LOG.exception('Could not finalise the live board for %s', server_id)

    def war(self, server_id, started, ended=None):
        """The control points and countdown (or winner) lines; blank when the autosaves can't say."""
        try:
            return outcome_lines(match_outcome(self.bot.account_links, server_id, started, ended))
        except Exception:
            LOG.exception('Could not read the control points for %s', server_id)
            return ''

    def rows(self, guild, server_id, started, ended=None):
        return match_rows(self.bot.account_links, guild, server_id, started, ended)

    async def channel(self, guild):
        pinned = live_board_channel_id()
        if not pinned:
            return None
        channel = guild.get_channel(pinned)
        if not isinstance(channel, discord.TextChannel):
            try:
                channel = await guild.fetch_channel(pinned)
            except discord.HTTPException:
                channel = None
        if not isinstance(channel, discord.TextChannel):
            LOG.warning('LIVE_BOARD_CHANNEL_ID %s is not a text channel I can see', pinned)
            return None
        return channel

    async def adopt(self, channel, match):
        """After a restart the message id is gone; take the board back over
        rather than leaving one stuck on LIVE and posting a second."""
        match['searched'] = True
        async for message in channel.history(limit=50):
            if ours(message, self.bot.user.id, match['name']):
                LOG.info('Live board adopted after restart: %s', message.id)
                return message
        return None

    async def reorder(self, channel, guild, server_id):
        """A new board lands at the bottom. Any running board of a later server (B
        after A) is posted again beneath it, so the live boards stay in letter order."""
        for other_id, other in list(self.matches.items()):
            if other['message'] is None or server_letter(other_id) <= server_letter(server_id):
                continue
            rows = other['rows'] or self.rows(guild, other_id, other['started'])
            try:
                await other['message'].delete()
            except discord.HTTPException:
                pass
            other['message'] = await channel.send(
                embeds=board_embeds(other['name'], rows, other['started'], tag=other['tag'], war=other.get('war', '')),
                silent=True, allowed_mentions=discord.AllowedMentions.none())
            other['rows'] = rows

    async def tick(self):
        async with self.lock:
            now = time.time()
            if now < self.retry_at or not self.matches:
                return
            try:
                guild = self.bot.get_guild(self.bot.config.guild_id)
                if guild is None:
                    return
                channel = await self.channel(guild)
                if channel is None:
                    return
                for server_id, match in list(self.matches.items()):
                    rows = self.rows(guild, server_id, match['started'])
                    war = self.war(server_id, match['started'])
                    if not rows or (rows, war) == (match['rows'], match.get('war')):
                        continue
                    embeds = board_embeds(match['name'], rows, match['started'],
                                          tag=match['tag'], war=war)
                    if match['message'] is None and not match['searched']:
                        match['message'] = await self.adopt(channel, match)
                    if match['message'] is None:
                        match['message'] = await channel.send(
                            embeds=embeds, silent=True,
                            allowed_mentions=discord.AllowedMentions.none())
                        LOG.info('Live board opened for %s: %s', match['name'], match['message'].id)
                        await self.reorder(channel, guild, server_id)
                    else:
                        await match['message'].edit(
                            embeds=embeds, allowed_mentions=discord.AllowedMentions.none())
                    match['rows'], match['war'] = rows, war
                self.failures = 0
                self.retry_at = 0
            except Exception as error:
                self.failures += 1
                self.retry_at = time.time() + retry_delay(error, self.failures)
                LOG.warning('Live board update failed; retrying later',
                            exc_info=(type(error), error, error.__traceback__))

    async def run(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            await self.tick()
            await asyncio.sleep(POLL)

    async def close(self):
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
