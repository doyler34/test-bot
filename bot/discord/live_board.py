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
from bot.discord import look
from bot.discord.leaderboard_command import match_bases, match_outcome, match_rows
from bot.discord.leaderboard_display import retry_delay
from bot.discord.match_results import duration, match_tag, server_letter, titled
from bot.storage.combat_store import match_number
from bot.storage.server_files import points_to_win

LOG = logging.getLogger('reforger.liveboard')
POLL = 30
# A running match is green so it reads as on air at a glance; a finished one
# goes back to the house colour every other OYB board uses.
LIVE = look.colour('live')
HOUSE = look.colour('house')
# Wait for the ingestor's closing pass before the board is called final.
SETTLE = 45
# Kept on the board's container so a restart can find it again.
MARK = 7101
FOOTNOTE = 'Player kills only · * switched sides'


def board_card(server_name, rows, start, end=None, tag=None, bases=None, war=('', '')):
    """The board as one message: live while `end` is None. Everyone is listed while
    they fit one message; past that the bottom of the table is cut with a count."""
    headline, detail = war or ('', '')
    top = [f"## {titled('🏁 Match results' if end else '🔴 LIVE', tag, server_name)}",
           f'### {headline}' if headline else None,
           detail or None,
           look.bases_line(bases) if end else None]
    if end:
        foot = look.small(f'{len(rows)} players', duration(start, end),
                          f"{look.stamp(start, 'f')} – {look.stamp(end, 't')}") + '\n' + \
            look.small(FOOTNOTE, look.HELI_NOTE, 'counts toward the weekly board')
    else:
        foot = look.small(f'{len(rows)} players', f"started {look.stamp(start, 'R')}",
                          'updates every 30s') + '\n' + look.small(FOOTNOTE, look.HELI_NOTE)
    budget = look.TEXT_LIMIT - look.text_of(top) - len(foot) - 40
    shown, cut = list(rows), 0
    while shown and len(look.table(shown)) > budget:
        shown.pop()
        cut += 1
    body = look.table(shown) if shown else 'No linked players on the field yet.'
    if cut:
        body += f'\n…and {cut} more on the results board'
    return look.card(*top, '---', body, foot, kind='house' if end else 'live', marker=MARK)


def ours(message, bot_id, server_name):
    """Our running board for this server, left behind by a restart. A board from before the
    Components V2 look (embeds with the OYB-LIVE footer) counts too, so it gets replaced."""
    if message.author.id != bot_id:
        return False
    if look.marked(message, MARK):
        text = look.message_text(message)
        return 'LIVE' in text.split('\n', 1)[0] and server_name in text
    return any(str(e.footer.text).startswith('OYB-LIVE') and 'LIVE' in str(e.title) and server_name in str(e.title)
               for e in message.embeds)


class LiveBoard:
    def __init__(self, bot):
        self.bot = bot
        self.matches = {}
        self.lock = asyncio.Lock()
        self.retry_at = 0
        self.failures = 0
        self._tasks = set()
        self.seen = set()

    def start(self, server_id, server_name, started):
        """A match opened. The board itself is posted on the next tick, once a
        linked player has actually taken the field."""
        if live_board_channel_id() is None:
            return
        # Only the first game per server since the bot started can have a board left behind by a
        # restart; a later one would find the game before it, still finishing, and take it over.
        self.matches[server_id] = dict(name=server_name, started=started, message=None,
                                       rows=None, searched=server_id in self.seen,
                                       tag=self.tag(server_id, started))
        self.seen.add(server_id)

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
        # Taken off the list now, not after the settle wait: the next game can start inside it,
        # and that game needs its own board rather than having this one's cleared away.
        match = self.matches.pop(server_id, None)
        if match is None:
            return
        task = asyncio.create_task(self._finalise(match, time.time(), server_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _finalise(self, match, ended, server_id):
        try:
            await asyncio.sleep(SETTLE)
            if match['message'] is None:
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
                await self.show(match, board_card(match['name'], rows, match['started'],
                                                  datetime.fromtimestamp(ended), match['tag'], bases, war))
            LOG.info('Live board finalised for %s (%s players)', match['name'], len(rows))
        except asyncio.CancelledError:
            raise
        except Exception:
            LOG.exception('Could not finalise the live board for %s', server_id)

    def war(self, server_id, started, ended=None):
        """The control point score and who is winning; blank when the autosaves can't say."""
        try:
            return look.score(match_outcome(self.bot.account_links, server_id, started, ended),
                              self.cap(server_id), ended is not None)
        except Exception:
            LOG.exception('Could not read the control points for %s', server_id)
            return ('', '')

    def cap(self, server_id):
        """The control points a side needs to win on this server, from its own serverconfig.json."""
        server = next((s for s in getattr(self.bot.config, 'servers', ()) if s.id == server_id), None)
        try:
            return points_to_win(server.log_dir) if server else None
        except Exception:
            LOG.exception('Could not read the points to win for %s', server_id)
            return None

    async def show(self, match, card, channel=None):
        """Edit the board in place. A board posted in the old embed look can't be turned into a
        Components V2 message, so it is replaced with a new one."""
        message = match['message']
        if message.embeds:
            channel = channel or message.channel
            try:
                await message.delete()
            except discord.HTTPException:
                pass
            match['message'] = await channel.send(view=card, silent=True,
                                                  allowed_mentions=discord.AllowedMentions.none())
        else:
            await message.edit(view=card, allowed_mentions=discord.AllowedMentions.none())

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
                view=board_card(other['name'], rows, other['started'], tag=other['tag'],
                                war=other.get('war') or ('', '')),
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
                    card = board_card(match['name'], rows, match['started'],
                                      tag=match['tag'], war=war)
                    if match['message'] is None and not match['searched']:
                        match['message'] = await self.adopt(channel, match)
                    if match['message'] is None:
                        match['message'] = await channel.send(
                            view=card, silent=True,
                            allowed_mentions=discord.AllowedMentions.none())
                        LOG.info('Live board opened for %s: %s', match['name'], match['message'].id)
                        await self.reorder(channel, guild, server_id)
                    else:
                        await self.show(match, card, channel)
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
