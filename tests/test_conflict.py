"""Who holds Conflict's control points, the victory countdown in the save, and who won a match."""
from datetime import datetime
import tempfile
import unittest
import uuid
from pathlib import Path

from bot.discord.look import score


def outcome_lines(found, ended=None):
    return "\n".join(score(found, 6, ended if ended is not None else "winner" in (found or {}))).strip()
from bot.storage import panel_saves
from panel import conflict, save_history
from panel.db import PanelDB
from panel.save_world import Bits

A = "aaaaaaaa-0000-4000-8000-000000000001"
EVERON = [{"id": f"b{n}", "x": float(x + 40), "z": float(z)} for n, (_, x, z) in enumerate(conflict.CONTROL_POINTS["Everon"])]


class Writer:
    """Bits the way the save writes them, LSB first."""
    def __init__(self):
        self.value, self.at = 0, 0

    def put(self, n, bits):
        self.value |= n << self.at
        self.at += bits

    def count(self, n):
        if n < 128:
            self.put(0, 1)
            self.put(n, 7)
        else:
            size = (n.bit_length() + 7) // 8
            self.put(1, 1)
            self.put(size - 1, 3)
            self.put(n, size * 8)

    def int(self, n):
        self.put(1 if n < 0 else 0, 1)
        self.count(abs(n))

    def text(self, s):
        self.count(len(s))
        for byte in s.encode():
            self.put(byte, 8)

    def uuid(self, s):
        self.put(int.from_bytes(uuid.UUID(s).bytes, "little"), 128)


class SaveReading(unittest.TestCase):
    def test_the_countdown_and_commanders_are_read(self):
        w = Writer()
        w.int(1)
        w.int(15)
        w.put(1, 1)
        w.count(1)
        w.text("US")
        w.uuid(A)
        w.put(1, 1)
        w.count(1)
        w.text("USSR")
        w.int(412)
        r = Bits(w.value, 0, w.at)
        self.assertEqual(save_history.game_mode(r), {"commanders": {"US": A}, "countdown": {"USSR": 412}})
        self.assertEqual(r.at, w.at)

    def test_no_countdown(self):
        w = Writer()
        w.int(1)
        w.int(15)
        w.put(1, 1)
        w.count(0)
        w.put(1, 1)
        w.count(0)
        self.assertEqual(save_history.game_mode(Bits(w.value, 0, w.at)), {"commanders": {}, "countdown": {}})

    def test_control_points_are_found_by_where_the_bases_stand(self):
        world, points = conflict.mark(EVERON + [{"id": "far", "x": 100.0, "z": 100.0}])
        self.assertEqual((world, len(points), points["b0"]), ("Everon", 7, "Levie military base"))
        self.assertEqual(conflict.mark(EVERON[:3]), ("", {}))


class Outcome(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "panel.sqlite3"
        self.db = PanelDB(str(self.path))
        self.addCleanup(self.db.close)
        self.start = 1_800_000_000

    def save(self, at, sides, countdown=None):
        bases = {b["id"]: {"faction": side, "x": b["x"], "z": b["z"], "point": "P"} for b, side in zip(EVERON, sides)}
        self.db.add_save("one", self.start, at, 0, {"player": {A: {"xp": 0}}, "base": bases,
                                                    "match": {"now": {"countdown": countdown or {}, "commanders": {}}}})

    def outcome(self, end=None, now=None):
        moment = datetime.fromtimestamp
        return panel_saves.outcome([A], moment(self.start), moment(end) if end else None, self.path, now)

    def test_the_side_whose_countdown_ran_out_won(self):
        self.save(self.start + 600, ["US"] * 6 + ["USSR"], {"US": 400})
        found = self.outcome(end=self.start + 1010)
        self.assertEqual((found["winner"], found["points"]["US"], found["total"]), ("US", 6, 7))
        self.assertIn("US won", outcome_lines(found))

    def test_a_restart_before_the_countdown_ends_has_no_winner(self):
        self.save(self.start + 600, ["US"] * 6 + ["USSR"], {"US": 700})
        self.assertIsNone(self.outcome(end=self.start + 700)["winner"])

    def test_no_countdown_no_winner(self):
        self.save(self.start + 600, ["US"] * 3 + ["USSR"] * 3 + ["FIA"])
        found = self.outcome(end=self.start + 900)
        self.assertIsNone(found["winner"])
        self.assertNotIn("won", outcome_lines(found))

    def test_a_live_board_shows_the_countdown(self):
        self.save(self.start + 600, ["USSR"] * 6 + ["US"], {"USSR": 600})
        found = self.outcome(now=self.start + 780)
        self.assertEqual((found["side"], found["left"]), ("USSR", 420))
        self.assertIn("wins in about 7 min", outcome_lines(found))

    def test_no_save_no_lines(self):
        self.assertIsNone(self.outcome(end=self.start + 900))
        self.assertEqual(outcome_lines(None), "")


if __name__ == "__main__":
    unittest.main()
