"""Incidents on the Watch inbox go only on the cards of the players they point at."""
import unittest

from panel import inbox

TEXT = ("Three players died in one second. Joined shortly before: Sneaky, Buford. "
        "Getting kills close by at the time: Buford.")


class Incidents(unittest.TestCase):
    def test_names_after_the_labels(self):
        self.assertEqual(inbox.named_in(TEXT), {"Sneaky", "Buford"})
        self.assertEqual(inbox.named_in("Three players died in one second."), set())

    def test_only_the_named_players_get_a_card(self):
        incident = {"at": 1, "server": "one", "text": TEXT,
                    "players": [{"identity": "a", "name": "Sneaky"}, {"identity": "b", "name": "Buford"},
                                {"identity": "c", "name": "Bystander"}]}
        cases, loose = inbox.build([], [incident], [], lambda n: None, [], {}, {})
        self.assertEqual(sorted(c["name"] for c in cases), ["Buford", "Sneaky"])
        self.assertEqual(loose, [])
