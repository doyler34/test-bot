"""Post one results board per finished match to a pinned channel."""
import asyncio
import logging

import discord

from bot.config import game_leaderboard_channel_id, live_board_channel_id
from bot.discord import look
from bot.discord.leaderboard_command import match_bases, match_outcome, match_rows
from bot.storage.combat_store import match_number, record_match
from bot.storage.server_files import points_to_win

LOG = logging.getLogger('reforger.match')
# The log ingestor polls every 15s, so wait a few cycles for the closing kills
# to land before counting the match.
SETTLE = 45
# A Components V2 message holds 4000 characters of text; a full 128-slot match
# is past that, so the board runs on across as many messages as it needs.
CHUNK = 3600
MARK = 7102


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


def match_cards(server_name, rows, start, end, tag=None, bases=None, war=('', '')):
    """The finished match as one or more messages: who won and the table, running on
    across messages for a full server. Everyone who fought is listed."""
    headline, detail = war or ('', '')
    top = [f"## {titled('🏁 Match results', tag, server_name)}",
           f'### {headline}' if headline else None, detail or None, look.bases_line(bases)]
    foot = look.small(f'{len(rows)} players', duration(start, end),
                      f"{look.stamp(start, 'f')} – {look.stamp(end, 't')}")
    foot += '\n' + look.small('Player kills only · * switched sides', look.HELI_NOTE, 'counts toward the weekly board')
    blocks = look.tables(rows, CHUNK - look.text_of(top)) if rows else []
    if len(blocks) > 1:
        # Only the first message carries the heading, so the rest can hold more rows.
        held = blocks[0].count('\n') - 2
        blocks = [blocks[0]] + look.tables_from(rows, held, CHUNK - len(foot))
    cards = []
    for index, block in enumerate(blocks or ['No linked players.']):
        last = index == len(blocks) - 1 or not blocks
        parts = (top + ['---'] if index == 0 else [f'-# {tag or server_name} · continued']) + [block]
        cards.append(look.card(*parts, foot if last else None, kind='house', marker=MARK))
    return cards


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

    def cap(self, server_id):
        server = next((s for s in getattr(self.bot.config, 'servers', ()) if s.id == server_id), None)
        try:
            return points_to_win(server.log_dir) if server else None
        except Exception:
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
            bases, war = {}, ('', '')
            try:
                bases, _ = match_bases(self.bot.account_links, server_id, start, end)
                war = look.score(match_outcome(self.bot.account_links, server_id, start, end),
                                 self.cap(server_id), ended=True)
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
            for card in match_cards(server_name, rows, start, end, self.tag(server_id, start), bases, war):
                await channel.send(view=card, silent=True,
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
