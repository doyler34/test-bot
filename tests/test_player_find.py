import time
import unittest

from panel.db import CLOSE, CONTAINS, EXACT, STARTS, WORDS, PanelDB, loose, typos_inside


class LooseTests(unittest.TestCase):
    def test_case_spaces_symbols_accents_and_look_alikes_go(self):
        self.assertEqual(loose("[OYB] Big Dave"), "oybbigdave")
        self.assertEqual(loose("N1ck_0"), loose("nick o"))
        self.assertEqual(loose("Zoë"), "zoe")
        self.assertEqual(loose("$n!per"), loose("sniper"))
        self.assertEqual(loose(""), "")

    def test_typos_inside(self):
        self.assertEqual(typos_inside("dave", "oybbigdave", 1), 0)
        self.assertEqual(typos_inside("daev", "oybbigdave", 1), 1)      # two letters swapped is one typo
        self.assertEqual(typos_inside("snipr", "xxsniperxx", 1), 1)
        self.assertIsNone(typos_inside("zzzz", "oybbigdave", 1))


class FindTests(unittest.TestCase):
    def setUp(self):
        self.db = PanelDB(":memory:")
        t = int(time.time())
        for n, (identity, name, old) in enumerate((("a" * 32, "[OYB] Big Dave", "Davey"), ("b" * 32, "N1ck_0", ""),
                                                   ("c" * 32, "Zoë Smith", ""), ("d" * 32, "xXSniperXx", ""),
                                                   ("e" * 32, "BigDaddy", ""))):
            self.db.write("INSERT INTO players VALUES (?, ?, ?, ?, '')", identity, name, t, t - n)
            for seen in filter(None, (name, old)):
                self.db.write("INSERT INTO player_names VALUES (?, ?, ?)", identity, seen, t)

    def found(self, text):
        return [(p["name"], how) for p, how, _ in self.db.find_players(text)]

    def test_forgiving_matches_come_best_first(self):
        self.assertEqual(self.found("BIG DAVE")[0], ("[OYB] Big Dave", CONTAINS))
        self.assertEqual(self.found("bigdave")[0], ("[OYB] Big Dave", CONTAINS))
        self.assertEqual(self.found("dave big"), [("[OYB] Big Dave", WORDS)])
        self.assertEqual(self.found("nick o"), [("N1ck_0", EXACT)])
        self.assertEqual(self.found("zoe"), [("Zoë Smith", STARTS)])
        self.assertEqual(self.found("big")[0][1], STARTS)
        self.assertEqual(self.found("bgi dave"), [("[OYB] Big Dave", CLOSE)])
        self.assertEqual(self.found("snipr"), [("xXSniperXx", CLOSE)])
        self.assertEqual(self.found("qqqqqq"), [])

    def test_old_names_and_ids_count(self):
        player, how, matched = self.db.find_players("davey")[0]
        self.assertEqual((player["name"], how, matched), ("[OYB] Big Dave", EXACT, "Davey"))
        self.assertEqual(self.found("cccc")[0][0], "Zoë Smith")

    def test_a_typed_name_still_bans_the_right_player(self):
        self.assertEqual([p["name"] for p in self.db.by_name("oyb big dave")], ["[OYB] Big Dave"])
        self.assertEqual([p["name"] for p in self.db.by_name("NICK O")], ["N1ck_0"])
        self.assertEqual(self.db.by_name("dave"), [])


if __name__ == "__main__":
    unittest.main()
