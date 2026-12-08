"""When the weekly leaderboard resets, post last week's top 3."""
import asyncio
import logging
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import discord

from bot.discord import look
from bot.config import leaderboard_channel_id, member_role_name, weekly_winners_channel_id
from bot.discord.onboarding import by_name
from bot.storage.combat_store import week_start, window_standings

LOG = logging.getLogger('reforger.weekly_winners')
POLL = 60
# The week still ends Monday 00:00 Boston; the post goes out that evening, Irish time.
DUBLIN = ZoneInfo('Europe/Dublin')
ANNOUNCE_AT = time(18, 0)
MEDALS = ('🥇', '🥈', '🥉')
TITLE = '🏆 WEEKLY LEADERBOARD — RESET'
INTRO = "That's the end of this week's leaderboard.\nBig shoutout to the top 3:"
OUTRO = ('Fair play lads. 👏\n\nThe leaderboard is now resetting for the new week.\n'
         'Everyone starts back at zero — time to see who takes the top spot this week. 🔥')
# The wording as published from OYB Control; blank keeps the above.
WEEKLY: dict = {}


def announce_due(start, now=None):
    """True once it is 6pm in Ireland on the Monday the new week began."""
    moment = datetime.now().astimezone() if now is None else now
    if moment.tzinfo is None:
        moment = moment.astimezone()
    day = start.astimezone(DUBLIN).date()
    return moment >= datetime.combine(day, ANNOUNCE_AT, tzinfo=DUBLIN)


def winners_card(rows, guild, start, ping=None):
    lines = []
    for medal, (member_id, kills, deaths, name) in zip(MEDALS, rows):
        member = guild.get_member(member_id)
        who = name or (member.display_name if member else f'Member {member_id}')
        lines.append(f'{medal} {who} — {kills} kills')
    week = f'{start:%d %b}'
    title = (WEEKLY.get('title') or TITLE).replace('{week}', week)[:256]
    intro = (WEEKLY.get('intro') or INTRO).replace('{week}', week)
    outro = (WEEKLY.get('outro') or OUTRO).replace('{week}', week)
    return look.card(f'## {title}', intro, '\n'.join(lines), outro[:3000], '---',
                     look.small(f'Week of {week}', 'player kills only'), kind='good', ping=ping)


class WeeklyWinners:
    def __init__(self, bot):
        self.bot = bot

    def channel(self, guild):
        for channel_id in (weekly_winners_channel_id(), leaderboard_channel_id(),
                           self.bot.store.leaderboard(guild.id)['channel']):
            channel = guild.get_channel(channel_id) if channel_id else None
            if isinstance(channel, discord.TextChannel):
                return channel
        return None

    async def tick(self, now=None):
        guild = self.bot.get_guild(self.bot.config.guild_id)
        if guild is None:
            return
        start = week_start(now)
        week = start.date().isoformat()
        last = self.bot.store.weekly_announced(guild.id)
        if last is None:
            # First run: start counting from here rather than announcing a week nobody expected.
            self.bot.store.save_weekly_announced(guild.id, week)
            return
        if last >= week:
            return
        if not WEEKLY.get('on', True):
            self.bot.store.save_weekly_announced(guild.id, week)
            return
        if not announce_due(start, now):
            return
        previous = start - timedelta(days=7)
        rows = [r for r in window_standings(self.bot.account_links.db, guild.id, previous, start) if r[1] > 0][:3]
        if rows:
            channel = self.channel(guild)
            if channel is None:
                LOG.warning('No channel for the weekly top 3; set WEEKLY_WINNERS_CHANNEL_ID')
                return
            role = by_name(guild, member_role_name())
            if role is None:
                LOG.warning('No %r role to ping with the weekly top 3', member_role_name())
            await channel.send(view=winners_card(rows, guild, previous, role.mention if role else None),
                               allowed_mentions=discord.AllowedMentions(roles=[role] if role else False,
                                                                        everyone=False, users=False))
            LOG.info('Posted the weekly top 3 for %s in %s', previous.date(), channel.id)
        self.bot.store.save_weekly_announced(guild.id, week)

    async def run(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            try:
                await self.tick()
            except Exception:
                LOG.exception('Weekly top 3 failed; trying again shortly')
            await asyncio.sleep(POLL)
