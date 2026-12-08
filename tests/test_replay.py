"""The replay's players at each autosave, carried forward from the saves before it."""
import unittest

from panel.db import PanelDB

A, B = "aaaaaaaa-0000-4000-8000-000000000001", "bbbbbbbb-0000-4000-8000-000000000002"


def player(x, side="US"):
    return {"faction": side, "x": x, "y": 10.0, "z": 500.0, "dead": False}


class ReplayPositions(unittest.TestCase):
    def setUp(self):
        self.db = PanelDB(":memory:")
        self.addCleanup(self.db.close)

    def test_each_save_has_everyone_still_there(self):
        self.db.add_save("one", 100, 1000, 0, {"player": {A: player(1), B: player(2)}})
        self.db.add_save("one", 100, 1300, 0, {"player": {A: player(5), B: player(2)}})
        self.db.add_save("one", 100, 1600, 0, {"player": {A: player(9)}})
        frames = self.db.replay_positions("one", 1200, 2000)
        self.assertEqual([at for at, _ in frames], [1300, 1600])
        self.assertEqual({k: p["x"] for k, p in frames[0][1].items()}, {A: 5, B: 2})
        self.assertEqual({k: p["x"] for k, p in frames[1][1].items()}, {A: 9})

    def test_nothing_saved(self):
        self.assertEqual(self.db.replay_positions("one", 0, 10 ** 10), [])
