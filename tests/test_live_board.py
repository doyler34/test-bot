"""The self-updating board a running match posts: rendering, edits and handover."""
from datetime import datetime, timedelta
import os
import re
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from bot.discord import look
from bot.storage.account_links import AccountLinks
from bot.storage.combat_store import migrate, record_presence, stamp
from bot.discord.live_board import HOUSE, LIVE, MARK, LiveBoard, board_card, ours

OTHER = '99999999-9999-9999-9999-999999999999'
START = datetime(2026, 9, 14, 20, 0)
END = START + timedelta(minutes=95)


def rows(count):
    return [(f'Player {i}', count - i, i) for i in range(count)]


def text(view):
    return look.view_text(view)


def title(view):
    return text(view).split('\n', 1)[0]


class RenderTests(unittest.TestCase):
    def test_a_running_match_is_marked_live(self):
        card = board_card('OYB Classic', rows(3), START)
        self.assertIn('LIVE', title(card))
        self.assertIn('OYB Classic', title(card))
        self.assertIn('updates every 30s', text(card))
        self.assertIn(f'<t:{int(START.timestamp())}:R>', text(card))
        self.assertRegex(text(card), r'Player 0\s+3\s+0')

    def test_a_finished_match_reads_as_the_result(self):
        card = board_card('OYB Classic', rows(3), START, END)
        self.assertIn('Match results', title(card))
        self.assertNotIn('LIVE', title(card))
        self.assertIn('1h 35m', text(card))
        self.assertIn(f'<t:{int(START.timestamp())}:f>', text(card))
        self.assertIn(f'<t:{int(END.timestamp())}:t>', text(card))

    def test_the_board_carries_the_matchs_own_number(self):
        live = board_card('OYB Classic', rows(3), START, tag='#0007B')
        self.assertIn('#0007B', title(live))
        self.assertIn('LIVE', title(live))
        done = board_card('OYB Classic', rows(3), START, END, tag='#0007B')
        self.assertIn('#0007B', title(done))

    def test_a_running_board_is_green_and_a_finished_one_is_not(self):
        self.assertEqual(look.view_colour(board_card('OYB Classic', rows(3), START)), LIVE)
        self.assertEqual(look.view_colour(board_card('OYB Classic', rows(3), START, END)), HOUSE)
        self.assertNotEqual(LIVE, HOUSE)

    def test_a_full_server_fits_one_message_or_says_how_many_are_cut(self):
        full = [(f'Player {i}', 128 - i, i, ('US', 'RU', 'FIA*')[i % 3]) for i in range(128)]
        card = board_card('OYB Classic', full, START, END, war=('US 7 – 0 RU', 'x' * 120))
        self.assertLessEqual(len(text(card)), look.TEXT_LIMIT)
        listed = len(re.findall(r'^\s*\d+ Player', text(card), re.M))
        cut = re.search(r'and (\d+) more', text(card))
        self.assertEqual(listed + (int(cut[1]) if cut else 0), 128)
        self.assertIn('128 players', text(card))

    def test_every_row_fits_a_phone(self):
        card = board_card('OYB Classic', [('A very long player name', 120, 45, 'FIA*')] + rows(120), START)
        table = text(card).split('```')[1]
        self.assertLessEqual(max(len(line) for line in table.splitlines()), 30)

    def test_a_board_with_sides_puts_the_side_last(self):
        card = board_card('OYB Classic', [('Ann', 5, 1, 'US'), ('Bob', 3, 2, 'RU'), ('Cal', 0, 0, '-')], START)
        self.assertRegex(text(card), r'Ann\s+5\s+1 US')
        self.assertRegex(text(card), r'Bob\s+3\s+2 RU')
        self.assertRegex(text(card), r'Cal\s+0\s+0 -')

    def test_the_score_heads_the_board(self):
        card = board_card('OYB Classic', rows(3), START, war=('US 5 – 2 RU', 'no one is winning yet'))
        lines = text(card).splitlines()
        self.assertEqual(lines[1], '### US 5 – 2 RU')
        self.assertEqual(lines[2], 'no one is winning yet')

    def test_an_empty_board_still_renders(self):
        card = board_card('OYB Classic', [], START)
        self.assertIn('No linked players', text(card))
        self.assertIn('0 players', text(card))

    def test_names_cannot_escape_the_table(self):
        card = board_card('OYB', [('```\n@everyone\r\n' + 'X' * 90, 1, 0)], START)
        self.assertEqual(text(card).count('```'), 2)


def message_with(name, live=True, author_id=7):
    """A message as Discord gives one back: our card, parsed into its components."""
    card = board_card(name, rows(2), START, None if live else END)
    components = [discord.components._component_factory(c, None) for c in card.to_components()]
    return SimpleNamespace(author=SimpleNamespace(id=author_id), embeds=[], components=components,
                           id=1234, edit=AsyncMock(), delete=AsyncMock(), channel=None)


def old_embed_board(name):
    embed = discord.Embed(title=f'🔴 LIVE — {name}', description='x')
    embed.set_footer(text='OYB-LIVE\n2 players')
    return SimpleNamespace(author=SimpleNamespace(id=7), embeds=[embed], components=[],
                           id=99, edit=AsyncMock(), delete=AsyncMock())


class OwnershipTests(unittest.TestCase):
    def test_only_our_own_running_board_for_that_server_is_adopted(self):
        mine = message_with('OYB Classic')
        self.assertTrue(ours(mine, 7, 'OYB Classic'))
        self.assertFalse(ours(mine, 7, 'OYB Arland'))
        self.assertFalse(ours(mine, 8, 'OYB Classic'))
        # A finished board of the game before is left standing.
        self.assertFalse(ours(message_with('OYB Classic', live=False), 7, 'OYB Classic'))

    def test_a_board_in_the_old_embed_look_is_found_too(self):
        self.assertTrue(ours(old_embed_board('OYB Classic'), 7, 'OYB Classic'))
        self.assertFalse(ours(old_embed_board('OYB Arland'), 7, 'OYB Classic'))


class TickTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.links = AccountLinks(Path(self.tmp.name) / 'links.db')
        self.addCleanup(self.links.close)
        migrate(self.links.db)
        self.identity = '11111111-2222-3333-4444-555555555555'
        token = self.links.submit(1, 10, self.identity, 'Test Player')
        self.links.review(1, token, 99, True)
        self.channel = MagicMock(spec=discord.TextChannel)
        self.sent = message_with('OYB Classic')
        self.channel.send = AsyncMock(return_value=self.sent)
        self.history = []
        self.channel.history = lambda limit=None: _aiter(self.history)
        self.guild = SimpleNamespace(id=1, get_channel={555: self.channel}.get,
                                     get_member=lambda _id: None)
        self.bot = SimpleNamespace(config=SimpleNamespace(guild_id=1), account_links=self.links,
                                   get_guild=lambda _id: self.guild, user=SimpleNamespace(id=7))
        self.board = LiveBoard(self.bot)

    def kill(self, tag, when, victim, killer, server='s'):
        with self.links.db:
            self.links.db.execute(
                "INSERT INTO combat_events (server,event_key,occurred,victim,killer,relation)"
                " VALUES (?,?,?,?,?,'ENEMY')", (server, tag, stamp(when), victim, killer))

    def enable(self, channel_id='555'):
        return patch.dict(os.environ, {'LIVE_BOARD_CHANNEL_ID': channel_id})

    async def test_nothing_is_posted_until_a_linked_player_takes_the_field(self):
        with self.enable():
            self.board.start('s', 'OYB Classic', START)
            await self.board.tick()
        self.channel.send.assert_not_awaited()

    async def test_the_board_opens_then_edits_the_same_message(self):
        with self.enable():
            self.board.start('s', 'OYB Classic', START)
            self.kill('one', START + timedelta(minutes=5), OTHER, self.identity)
            await self.board.tick()
            self.assertEqual(self.channel.send.await_count, 1)
            self.assertRegex(text(self.channel.send.await_args.kwargs['view']), r'Test Player\s+1\s+0')
            # A second kill edits, never posts again.
            self.kill('two', START + timedelta(minutes=6), OTHER, self.identity)
            await self.board.tick()
        self.assertEqual(self.channel.send.await_count, 1)
        self.assertEqual(self.sent.edit.await_count, 1)
        self.assertRegex(text(self.sent.edit.await_args.kwargs['view']),
                         r'Test Player\s+2\s+0')

    async def test_a_board_that_opens_after_a_later_servers_goes_above_it(self):
        two, one, two_again = (message_with(name) for name in ('Two', 'One', 'Two'))
        self.channel.send = AsyncMock(side_effect=[two, one, two_again])
        with self.enable():
            self.board.start('server-2', 'Two', START)
            self.kill('b', START + timedelta(minutes=5), OTHER, self.identity, server='server-2')
            await self.board.tick()
            self.board.start('server-1', 'One', START)
            self.kill('a', START + timedelta(minutes=6), OTHER, self.identity, server='server-1')
            await self.board.tick()
        titles = [title(call.kwargs['view']) for call in self.channel.send.await_args_list]
        self.assertEqual([t.split('— ')[-1] for t in titles], ['Two', 'One', 'Two'])
        two.delete.assert_awaited_once()
        self.assertIs(self.board.matches['server-2']['message'], two_again)

    async def test_boards_that_open_in_order_are_left_alone(self):
        one, two = (message_with(name) for name in ('One', 'Two'))
        self.channel.send = AsyncMock(side_effect=[one, two])
        with self.enable():
            self.board.start('server-1', 'One', START)
            self.kill('a', START + timedelta(minutes=5), OTHER, self.identity, server='server-1')
            await self.board.tick()
            self.board.start('server-2', 'Two', START)
            self.kill('b', START + timedelta(minutes=6), OTHER, self.identity, server='server-2')
            await self.board.tick()
        self.assertEqual(self.channel.send.await_count, 2)
        one.delete.assert_not_awaited()

    async def test_an_unchanged_board_is_not_edited(self):
        with self.enable():
            self.board.start('s', 'OYB Classic', START)
            self.kill('one', START + timedelta(minutes=5), OTHER, self.identity)
            await self.board.tick()
            await self.board.tick()
        self.sent.edit.assert_not_awaited()

    async def test_a_quiet_player_who_only_took_the_field_is_listed(self):
        with self.links.db:
            record_presence(self.links.db, 's', stamp(START + timedelta(minutes=2)), self.identity)
        with self.enable():
            self.board.start('s', 'OYB Classic', START)
            await self.board.tick()
        self.assertRegex(text(self.channel.send.await_args.kwargs['view']),
                         r'Test Player\s+0\s+0')

    async def test_the_side_a_player_picked_is_shown(self):
        with self.links.db:
            record_presence(self.links.db, 's', stamp(START + timedelta(minutes=2)), self.identity, 'USSR')
        with self.enable():
            self.board.start('s', 'OYB Classic', START)
            await self.board.tick()
        self.assertRegex(text(self.channel.send.await_args.kwargs['view']),
                         r'Test Player\s+0\s+0\s+RU')

    async def test_the_latest_pick_wins_and_no_pick_is_a_dash(self):
        with self.links.db:
            record_presence(self.links.db, 's', stamp(START + timedelta(minutes=2)), self.identity, 'US')
            record_presence(self.links.db, 's', stamp(START + timedelta(minutes=9)), self.identity, 'FIA')
        with self.enable():
            self.board.start('s', 'OYB Classic', START)
            await self.board.tick()
        self.assertRegex(text(self.channel.send.await_args.kwargs['view']),
                         r'Test Player\s+0\s+0\s+FIA')
        with self.links.db:
            self.links.db.execute('UPDATE combat_presence SET faction=NULL')
        self.board.matches['s']['rows'] = None
        with self.enable():
            await self.board.tick()
        self.assertRegex(text(self.sent.edit.await_args.kwargs['view']),
                         r'Test Player\s+0\s+0\s+-')

    async def test_another_servers_picks_stay_off_this_board(self):
        with self.links.db:
            record_presence(self.links.db, 'arland', stamp(START + timedelta(minutes=2)), self.identity, 'US')
            record_presence(self.links.db, 's', stamp(START + timedelta(minutes=3)), self.identity, 'FIA')
        with self.enable():
            self.board.start('s', 'OYB Classic', START)
            await self.board.tick()
        self.assertRegex(text(self.channel.send.await_args.kwargs['view']),
                         r'Test Player\s+0\s+0\s+FIA')

    async def test_an_older_database_gains_the_side_column_and_keeps_its_rows(self):
        with self.links.db:
            record_presence(self.links.db, 's', stamp(START + timedelta(minutes=2)), self.identity)
            self.links.db.execute('ALTER TABLE combat_presence DROP COLUMN faction')
        migrate(self.links.db)
        columns = {row[1] for row in self.links.db.execute('PRAGMA table_info(combat_presence)')}
        self.assertIn('faction', columns)
        self.assertEqual(self.links.db.execute('SELECT COUNT(*) FROM combat_presence').fetchone()[0], 1)

    async def test_another_servers_kills_stay_off_this_board(self):
        with self.enable():
            self.board.start('s', 'OYB Classic', START)
            self.kill('mine', START + timedelta(minutes=5), OTHER, self.identity)
            self.kill('elsewhere', START + timedelta(minutes=6), OTHER, self.identity, server='arland')
            await self.board.tick()
        self.assertRegex(text(self.channel.send.await_args.kwargs['view']),
                         r'Test Player\s+1\s+0')

    async def test_when_results_share_the_live_channel_the_live_message_becomes_the_final_board(self):
        with self.enable(), patch.dict(os.environ, {'GAME_LEADERBOARD_CHANNEL_ID': '555'}), \
                patch('bot.discord.live_board.SETTLE', 0):
            self.board.start('s', 'OYB Classic', START)
            self.kill('one', START + timedelta(minutes=5), OTHER, self.identity)
            await self.board.tick()
            self.board.finish('s')
            await _drain(self.board)
        self.assertEqual(self.channel.send.await_count, 1)  # still one message
        self.assertIn('Match results', title(self.sent.edit.await_args.kwargs['view']))
        self.assertNotIn('s', self.board.matches)

    async def test_with_a_past_games_channel_the_finished_board_is_removed(self):
        with self.enable(), patch.dict(os.environ, {'GAME_LEADERBOARD_CHANNEL_ID': '777'}), \
                patch('bot.discord.live_board.SETTLE', 0):
            self.board.start('s', 'OYB Classic', START)
            self.kill('one', START + timedelta(minutes=5), OTHER, self.identity)
            await self.board.tick()
            self.board.finish('s')
            await _drain(self.board)
        self.sent.delete.assert_awaited_once()
        self.sent.edit.assert_not_awaited()
        self.assertNotIn('s', self.board.matches)

    async def test_a_game_that_starts_while_the_last_one_settles_keeps_its_board(self):
        # A quick postgame: the next game starts inside the settle wait. The finished game
        # must not take the new one off the list, or the board stops until a restart.
        old, new = message_with('OYB Classic'), message_with('OYB Classic')
        self.channel.send = AsyncMock(side_effect=[old, new])
        with self.enable(), patch.dict(os.environ, {'GAME_LEADERBOARD_CHANNEL_ID': '555'}), \
                patch('bot.discord.live_board.SETTLE', 0.05):
            self.board.start('s', 'OYB Classic', START)
            self.kill('one', START + timedelta(minutes=5), OTHER, self.identity)
            await self.board.tick()
            self.board.finish('s')
            self.board.start('s', 'OYB Classic', END + timedelta(minutes=1))
            self.kill('two', END + timedelta(minutes=2), OTHER, self.identity)
            await self.board.tick()
            await _drain(self.board)
        self.assertIn('s', self.board.matches)
        self.assertIs(self.board.matches['s']['message'], new)
        self.assertIn('Match results', title(old.edit.await_args.kwargs['view']))
        self.assertEqual(self.channel.send.await_count, 2)

    async def test_a_board_in_the_old_embed_look_is_replaced(self):
        self.history = [old_embed_board('OYB Classic')]
        with self.enable():
            self.board.start('s', 'OYB Classic', START)
            self.kill('one', START + timedelta(minutes=5), OTHER, self.identity)
            await self.board.tick()
        self.assertEqual(self.channel.send.await_count, 1)
        self.assertIn('view', self.channel.send.await_args.kwargs)

    async def test_the_score_uses_the_servers_points_to_win(self):
        server = Path(self.tmp.name) / 'inst' / 'a' / 'b'
        (server / 'Configs').mkdir(parents=True)
        (server / 'Configs' / 'serverconfig.json').write_text(
            '{"game": {"gameProperties": {"missionHeader": {"m_iControlPointsCap": 5}}}}')
        self.bot.config.servers = [SimpleNamespace(id='s', log_dir=str(server / 'c' / 'logs'))]
        found = {'points': {'US': 3, 'USSR': 1}, 'total': 7, 'side': None, 'left': None}
        with patch('bot.discord.live_board.match_outcome', return_value=found):
            headline, detail = self.board.war('s', START)
        self.assertEqual(headline, 'US 3 – 1 RU')
        self.assertIn('5 to win', detail)
        self.assertIn('US needs 2 more', detail)

    async def test_a_restart_takes_the_old_board_back_over(self):
        self.history = [message_with('OYB Classic')]
        with self.enable():
            self.board.start('s', 'OYB Classic', START)
            self.kill('one', START + timedelta(minutes=5), OTHER, self.identity)
            await self.board.tick()
        # The board left behind is edited, not abandoned with a second posted.
        self.channel.send.assert_not_awaited()
        self.history[0].edit.assert_awaited()

    async def test_the_board_stays_off_until_a_channel_is_set(self):
        self.board.start('s', 'OYB Classic', START)
        self.kill('one', START + timedelta(minutes=5), OTHER, self.identity)
        await self.board.tick()
        self.channel.send.assert_not_awaited()
        self.assertEqual(self.board.matches, {})


class NumberTests(unittest.TestCase):
    """Each match is named #0001 upwards on its own server, with the server's
    letter on the end, so two boards side by side can be told apart."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.links = AccountLinks(Path(self.tmp.name) / 'links.db')
        self.addCleanup(self.links.close)
        migrate(self.links.db)
        self.board = LiveBoard(SimpleNamespace(account_links=self.links))

    def tag(self, server_id, started):
        with patch.dict(os.environ, {'LIVE_BOARD_CHANNEL_ID': '555'}):
            self.board.start(server_id, 'OYB Classic', started)
        return self.board.matches[server_id]['tag']

    def test_each_match_on_a_server_takes_the_next_number(self):
        self.assertEqual(self.tag('server-1', START), '#0001A')
        self.assertEqual(self.tag('server-1', START + timedelta(hours=3)), '#0002A')
        self.assertEqual(self.tag('server-1', START + timedelta(hours=6)), '#0003A')

    def test_every_server_counts_on_its_own_and_keeps_its_letter(self):
        self.assertEqual(self.tag('server-1', START), '#0001A')
        self.assertEqual(self.tag('server-2', START), '#0001B')
        self.assertEqual(self.tag('server-3', START + timedelta(minutes=20)), '#0001C')
        self.assertEqual(self.tag('server-2', START + timedelta(hours=3)), '#0002B')

    def test_a_restart_carries_on_with_the_same_number(self):
        # Coming back up mid-match, the start is recovered from the log a few
        # seconds off; that is the same game, not the next one.
        self.assertEqual(self.tag('server-1', START), '#0001A')
        self.assertEqual(self.tag('server-1', START + timedelta(seconds=4)), '#0001A')

    def test_a_match_that_cannot_be_numbered_still_gets_a_board(self):
        self.links.db.execute('DROP TABLE combat_match_numbers')
        self.assertIsNone(self.tag('server-1', START))


async def _drain(board):
    import asyncio
    await asyncio.gather(*list(board._tasks), return_exceptions=True)


class _aiter:
    def __init__(self, items):
        self.items = list(items)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.items:
            raise StopAsyncIteration
        return self.items.pop(0)
