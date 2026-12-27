"""Shared combat-standings query and the weekly board's text."""
from datetime import datetime

from bot.discord import look
from bot.config import linking_channel
from bot.storage.combat_store import week_start, window_present, window_sides, window_standings
from bot.storage.panel_saves import match_summary, outcome

PAGE_SIZE = 25

# Kept for the heli board's own table until it moves onto look.table.
NAME = 14
PLACE = 4
SCORE = 4
MARK = 7103


def standings(db, guild, start=None, end=None):
    """One snapshot for the current week; never write XP or stats."""
    return window_standings(db, guild, week_start() if start is None else start, end)


clean_name = look.clean_name
side_code = look.side_code
table = look.table
bases_line = look.bases_line
SIDES = look.SIDES


def side_of(sides, member_id):
    """A member's tag from window_sides(), or a dash."""
    side = sides.get(member_id)
    return side_code(*side) if side else '-'


def match_rows(links, guild, server_id, start, end=None):
    """One match's board rows: (name, kills, deaths, side)."""
    db = links.db
    sides = window_sides(db, guild.id, start, end, server_id)
    rows = []
    for member_id, kills, deaths, name in window_standings(db, guild.id, start, end, server=server_id):
        member = guild.get_member(member_id)
        rows.append((name or (member.display_name if member else f'Member {member_id}'), kills, deaths,
                     side_of(sides, member_id)))
    return rows


def match_bases(links, server_id, start, end):
    """{side: bases held at the end} from OYB Control's autosaves, and {identity: game XP gained}."""
    gains, bases = match_summary(window_present(links.db, start, end, server_id), start, end)
    return bases, gains


def match_outcome(links, server_id, start, end=None):
    """The match's control points and countdown (and winner, once ended) from OYB Control's autosaves."""
    return outcome(window_present(links.db, start, end or datetime.now(), server_id), start, end)


def leaderboard_blocks(rows, page, start=None):
    """The weekly board's text for one page: heading, table and footer."""
    pages = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    if rows:
        offset = page * PAGE_SIZE
        body = table(rows[offset:offset + PAGE_SIZE], offset)
    else:
        body = (f'No combat recorded this week yet. Link your account in {linking_channel()} '
                'and get stuck in. The board resets every Monday.')
    week = f'Week of {start:%d %b}' if start else 'This week'
    return ['## 🏆 OYB Leaderboard', look.small(week, f'{len(rows)} players', 'all servers'), '---', body,
            look.small(f'Page {page + 1} of {pages}', 'most kills first, fewest deaths breaks a tie',
                       '* switched sides', look.HELI_NOTE, 'resets Monday')]
