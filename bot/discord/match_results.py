"""Post one results board per finished match to a pinned channel."""
import asyncio
import logging

import discord

from bot.config import game_leaderboard_channel_id, live_board_channel_id
from bot.discord.leaderboard_command import bases_line, match_bases, match_outcome, match_rows, outcome_lines, table
from bot.storage.combat_store import match_number, record_match

LOG = logging.getLogger('reforger.match')
# The log ingestor polls every 15s, so wait a few cycles for the closing kills
# to land before counting the match.
SETTLE = 45
# A Discord embed description tops out at 4096 characters; a full 128-slot
# match is past that, so the board runs on across as many embeds as it needs.
CHUNK = 3800


def duration(start, end):
    minutes = max(0, int((end - start).total_seconds() // 60))
    hours, minutes = divmod(minutes, 60)
    return f'{hours}h {minutes}m' if hours else f'{minutes}m'


def server_letter(server_id):
    """One fixed letter per server. server-1 is A, server-2 is B, and so on."""
    digits = ''.join(c for c in server_id if c.isdigit())
    return chr(ord('A') + (int(digits) - 1) % 26) if digits else (server_id[:1] or '?').upper()


def match_tag(server_id, number):
    """How a match is named on its board: the count on that server, then its
    letter, so #0007B is the seventh game on server 2."""
    return f'#{number:04d}{server_letter(server_id)}'


def titled(heading, tag, server_name):
    return (f'{heading} {tag} — {server_name}' if tag else f'{heading} — {server_name}')[:256]


def pages(rows):
    """Split the board so each block fits one embed. Everyone who fought is
    listed - an end-of-game board that stops at the top 25 is half a board."""
    result, start = [], 0
    while start < len(rows):
        size = len(rows) - start
        while size > 1 and len(table(rows[start:start + size], start)) > CHUNK:
            size -= 1
        result.append(table(rows[start:start + size], start))
        start += size
    return result


def heading(war, bases):
    """The lines above the table: who won and the control points, then the bases held."""
    return '\n'.join(line for line in (war, bases_line(bases)) if line)


def match_embeds(server_name, rows, start, end, tag=None, bases=None, war=''):
    blocks = pages(rows)
    closed = f'{end:%H:%M}' if start.date() == end.date() else f'{end:%d %b %H:%M}'
    embeds = []
    for index, block in enumerate(blocks):
        embed = discord.Embed(colour=0xA9BC8C, description=block)
        if index == 0:
            embed.title = titled('🏁 Match results', tag, server_name)
            if heading(war, bases):
                embed.description = heading(war, bases) + '\n' + block
        if index == len(blocks) - 1:
            embed.set_footer(text=f'{len(rows)} players • {duration(start, end)} • '
                                  f'{start:%d %b %H:%M}–{closed}\n'
                                  'Player kills only • * switched sides • Counts toward the weekly board')
        embeds.append(embed)
    return embeds


class MatchResults:
    def __init__(self, bot):
        self.bot = bot
        self._tasks = set()

    def schedule(self, server_id, server_name, start, end):
        """Called from the match-end callback; never blocks it. The match span is
        stored straight away so /stats can break it out even if posting fails."""
        try:
            record_match(self.bot.account_links.db, server_id, server_name, start, end)
        except Exception:
            LOG.exception('Could not record the %s match span', server_name)
        task = asyncio.create_task(self.publish(server_id, server_name, start, end))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def tag(self, server_id, start):
        """The match's number, read back the same way the live board wrote it so
        one game carries the same name in both channels."""
        try:
            return match_tag(server_id, match_number(self.bot.account_links.db, server_id, start))
        except Exception:
            LOG.exception('Could not number the %s match', server_id)
            return None

    def rows(self, guild, start, end, server_id):
        return match_rows(self.bot.account_links, guild, start=start, end=end, server_id=server_id)

    async def channel(self, guild):
        pinned = game_leaderboard_channel_id()
        if not pinned:
            return None
        channel = guild.get_channel(pinned)
        if not isinstance(channel, discord.TextChannel):
            try:
                channel = await guild.fetch_channel(pinned)
            except discord.HTTPException:
                channel = None
        if not isinstance(channel, discord.TextChannel):
            LOG.warning('Match results channel %s is not a text channel I can see', pinned)
            return None
        return channel

    async def publish(self, server_id, server_name, start, end):
        try:
            await asyncio.sleep(SETTLE)
            bases, war = {}, ''
            try:
                bases, _ = match_bases(self.bot.account_links, server_id, start, end)
                war = outcome_lines(match_outcome(self.bot.account_links, server_id, start, end))
            except Exception:
                LOG.exception('Could not read the autosaves for the %s match', server_name)
            guild = self.bot.get_guild(self.bot.config.guild_id)
            if guild is None:
                return
            channel = await self.channel(guild)
            if channel is None:
                return
            if live_board_channel_id() == channel.id:
                # The live board already stands in this channel as the final
                # result; a second post would just repeat it.
                LOG.info('Live board owns %s; skipping the results post', channel.id)
                return
            rows = self.rows(guild, start, end, server_id)
            if not rows:
                # An empty board after every quiet match would just be noise.
                LOG.info('No linked-player kills in the %s match; nothing to post', server_name)
                return
            # One message per block: several embeds in a single message share a
            # 6000-character budget that a full server would blow through.
            for embed in match_embeds(server_name, rows, start, end, self.tag(server_id, start), bases, war):
                await channel.send(embed=embed, silent=True,
                                   allowed_mentions=discord.AllowedMentions.none())
            LOG.info('Posted match results for %s (%s players)', server_name, len(rows))
        except asyncio.CancelledError:
            raise
        except Exception:
            LOG.exception('Could not post match results for %s', server_name)

    async def close(self):
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
