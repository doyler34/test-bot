"""The Builds page: what players put down with the build menu, read from the newest autosave."""
import unittest

from panel import builds

A, B = "aaaaaaaa-0000-4000-8000-000000000001", "bbbbbbbb-0000-4000-8000-000000000002"
STATE = {"base": {"b1": {"name": "Le Moule", "x": 1000.0, "z": 1000.0}, "b2": {"name": "", "x": 5000.0, "z": 5000.0}},
         "build": {"s1": {"kind": "structure", "name": "E_SandbagWallSolidBurlap_S_USSR_01", "author": A,
                          "x": 1100.0, "z": 1000.0, "progress": 1.0, "at": 100},
                   "s2": {"kind": "structure", "name": "E_BarbedTapeKnifeRest_S_US_01", "author": B,
                          "x": 3000.0, "z": 3000.0, "progress": 0.4, "at": 300},
                   "s3": {"kind": "structure", "name": "E_GuardTower_S_USSR_01", "author": A,
                          "x": 900.0, "z": 1050.0, "progress": None, "at": 200},
                   "v1": {"kind": "vehicle", "name": "M151A2", "author": B, "x": 1.0, "z": 1.0}}}


def name_of(identity):
    return {A: "Alpha", B: "Bravo"}[identity]


class Builds(unittest.TestCase):
    def test_names_read_like_the_build_menu(self):
        self.assertEqual(builds.pretty("E_SandbagWallSolidBurlap_S_USSR_01"), "Sandbag wall solid burlap")
        self.assertEqual(builds.pretty("E_BarbedTapeKnifeRest_S_US_01"), "Barbed wire knife rest")
        self.assertEqual(builds.pretty("E_Helipad_L_Conflict_US_01"), "Helipad")
        self.assertEqual(builds.side("E_Antenna_S_FIA_01"), "FIA")

    def test_summary_groups_by_base_and_builder(self):
        found = builds.summary(STATE, name_of)
        self.assertEqual((found["pieces"], found["building"]), (3, 1))
        self.assertEqual([p["id"] for p in found["latest"]], ["s2", "s3", "s1"])
        self.assertEqual([(b["name"], b["count"]) for b in found["bases"]], [("Le Moule", 2), ("Out in the field", 1)])
        self.assertEqual([(w["name"], w["count"], w["side"]) for w in found["builders"]],
                         [("Alpha", 2, "USSR"), ("Bravo", 1, "US")])

    def test_one_side_only(self):
        found = builds.summary(STATE, name_of, "US")
        self.assertEqual((found["pieces"], found["sides"]["USSR"]), (1, 2))


if __name__ == "__main__":
    unittest.main()
