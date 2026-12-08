import time
import unittest

from bot.tracking import log_rules as rules
from bot.tracking.combat_parser import parse_kill
from bot.tracking.reforger_monitor import LineEvent, parse_line
from panel.connections import read_lines

A, B, C = ("aaaaaaaa-0000-0000-0000-00000000000%d" % n for n in (1, 2, 3))


def kill(clock, victim, vid, by, relation="ENEMY"):
    return (f"{clock}   SCRIPT       : INFO: KILL {relation}: {victim} (playerID = 9 | UUID = {vid}) from US faction "
            f"at <1, 2, 3> was killed by {by} With last inflicted damage type KINETIC to the 'Head' hit zone")


LOG = [
    "12:00:00.000 SCRIPT       : SCR_BaseGameMode::OnGameStateChanged = GAME",
    "12:00:05.000 DEFAULT      : FPS: 59.9, frame time (avg: 16.7 ms), Mem: 2589841 kB, Player: 2, AI: 30",
    kill("12:01:00.000", "Able", A, f"Baker (playerID = 4 | UUID = {B}) from USSR faction who was at that time at "
                                   f"<10, 5, 20> [40.5m away from the corpse]."),
    kill("12:02:00.000", "Baker", B, "AI from USSR faction"),
    kill("12:03:00.000", "Able", A, "Gone (playerID = 7 | UUID = )"),                 # killer had left
    kill("12:04:00.000", f"Fake (playerID = 1 | UUID = {C}) x", A,                    # a name faking an ID
         f"Baker (playerID = 4 | UUID = {B}) from USSR faction"),
    kill("12:05:00.000", "Able", A, f"Sneaky (playerID = 1 | UUID = {C}) (playerID = 4 | UUID = {B}) from USSR faction"),
    "12:30:00.000 SCRIPT       : SCR_BaseGameMode::OnGameStateChanged = POSTGAME",
]


class SharedRulesTests(unittest.TestCase):
    def test_bot_and_panel_agree_on_every_kill(self):
        bot = [(k.victim, k.killer) for k in map(parse_kill, LOG) if k]
        panel = [(e["victim"], e["killer"]) for e in read_lines(LOG, time.time()) if e["kind"] in ("kill", "teamkill")]
        self.assertEqual(bot, [(A, B), (B, None)])
        # The feed also shows the kill by a player who had left, with nobody credited.
        self.assertEqual(panel, bot[:2] + [(A, None)])
        spot = next(e for e in read_lines(LOG, time.time()) if e.get("killer") == B)["killer_at"]
        self.assertEqual(spot, (10.0, 20.0))                  # east and north, as the maps use

    def test_bot_and_panel_agree_on_the_match(self):
        events = [parse_line(line) for line in LOG]
        self.assertEqual([e.event for e in events if e], [LineEvent.GAME_START, LineEvent.HEARTBEAT, LineEvent.GAME_END])
        self.assertEqual(events[1].players, 2)
        self.assertIn("gameover", [e["kind"] for e in read_lines(LOG, time.time())])

    def test_log_folders(self):
        self.assertEqual(rules.folder_date("logs_2026-12-08_14-03-22"), "2026-12-08")
        self.assertIsNone(rules.folder_date("logs_latest"))
        self.assertEqual(time.localtime(rules.folder_start("/x/logs_2026-12-08_14-03-22"))[:6], (2026, 12, 8, 14, 3, 22))


if __name__ == "__main__":
    unittest.main()
