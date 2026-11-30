"""Single-line log checks: refused requests, floating killers, admin sign-ins, Game Master and RCON."""
import time
import unittest

from bot.discord import welcome_doc
from panel import log_checks
from panel.alerts import Alerts
from panel.config import PanelConfig, ServerConfig
from panel.connections import read_lines
from panel.db import PanelDB, now
from panel.servers import ServerManager

BOB = "57790fd7-8674-4ec2-85e3-9a4403182659"
EVE = "122e483b-0aee-4ceb-90b2-bd4d95259f66"
SETTINGS = welcome_doc.default_staffalerts()


def stamp():
    return time.strftime("%H:%M:%S", time.localtime()) + ".000"


def lines(*texts):
    return [f"{stamp()}   {t}" for t in texts]


def refused(name, identity, what):
    return (f"SCRIPT    (W): SCR_ResourcePlayerControllerInventoryComponent.RpcAsk_ArsenalRequestItem: Player {name} "
            f"(playerID = 3 | UUID = {identity}) tried to {what}")


def floating_kill(killer, identity, damage="KINETIC"):
    return (f"SCRIPT    (W): WARNING: KILL ENEMY: Victim (playerID = 4 | UUID = {EVE}) from USSR faction at "
            f"<10159, 3.4, 1538.7> was killed by {killer} (playerID = 7 | UUID = {identity}) from US faction who was "
            f"at that time at <10148.9, 4.4, 1520.9> [20.4m away from the corpse]. No surface found within 1m under "
            f"that position! With last inflicted damage type {damage} to the 'Head' hit zone")


def events(*texts):
    found = read_lines(lines(*texts), time.time() - 60)
    for e in found:
        e["game"] = 1
    return found


def run(found, staff=(), names=None, trusted=()):
    return log_checks.run(log_checks.new_seen(), found, SETTINGS, set(staff),
                          lambda n: set((names or {}).get(n, ())), lambda ip: ip in trusted, now())


class Parsing(unittest.TestCase):
    def test_refused_arsenal_buy_is_read(self):
        e, = events(refused("Kilroy", BOB, "buy an item from the arsenal which is over 900m away from the target storage."))
        self.assertEqual((e["kind"], e["identity"], e["what"]), ("refused", BOB, "buying from an arsenal too far away"))

    def test_unrefundable_modded_item_is_ignored(self):
        self.assertEqual(events(refused("Stampy", BOB, "sell an item which is not meant to be refunded. Item=X.et")), [])

    def test_squad_change_by_a_non_leader(self):
        line = (f"SCRIPT       : WARNING: SCR_PlayerControllerGroupComponent.RPC_AskSetFrequency: Player Bob "
                f"(playerID = 3 | UUID = {BOB}) tried to change group radio frequency while not being a leader, "
                f"as leader is Eve")
        e, = events(line)
        self.assertEqual(e["what"], "changing a squad they don't lead")

    def test_admin_editor_and_rcon_lines(self):
        found = events("NETWORK   (W): Player 'pathmaker2' FAILED to sign in as server admin.",
                       "NETWORK      : Player 'Salamander1016' signed in as server admin.",
                       f"SCRIPT       : INFO: Editor EDIT: Player Bob (playerID = 1 | UUID = {BOB}) opened the editor "
                       f"while being at <10175.1,2.74,1538.34>.",
                       "BACKEND   (W): [RCON] 167.114.219.10:41234 Authorization DENIED",
                       "BACKEND      : [RCON] 51.222.127.4:5000 Authorized as Client #1 | Connected clients: [1/16]")
        self.assertEqual([(e["kind"], e.get("ok")) for e in found],
                         [("admin", False), ("admin", True), ("editor", None), ("rcon", False), ("rcon", True)])

    def test_floating_flag_on_kills(self):
        e, = events(floating_kill("Flyer", BOB))
        self.assertTrue(e["floating"])
        self.assertEqual(e["killer"], BOB)


class Checks(unittest.TestCase):
    def test_refused_requests_alert_at_the_count(self):
        what = "buy an item which is not avialable in the arsenal that he used. Item=Mag.et"
        alerts, _ = run(events(*[refused("Kilroy", BOB, what)] * 2))
        self.assertEqual(alerts, [])
        alerts, _ = run(events(*[refused("Kilroy", BOB, what)] * 4))
        self.assertEqual(len(alerts), 1)
        self.assertIn("3× buying an item that arsenal doesn't have", alerts[0][2])

    def test_floating_killer_counts_gunfire_only(self):
        alerts, _ = run(events(*[floating_kill("Flyer", BOB, "FRAGMENTATION")] * 5))
        self.assertEqual(alerts, [])
        alerts, _ = run(events(*[floating_kill("Flyer", BOB)] * 3))
        self.assertEqual([a[0] for a in alerts], ["Floating killer"])

    def test_admin_password_guessing(self):
        alerts, _ = run(events(*["NETWORK   (W): Player 'pathmaker2' FAILED to sign in as server admin."] * 3))
        self.assertEqual([a[0] for a in alerts], ["Admin password guessing"])

    def test_admin_sign_in_by_staff_is_quiet(self):
        line = "NETWORK      : Player 'Salamander1016' signed in as server admin."
        self.assertEqual(run(events(line), staff=[BOB], names={"Salamander1016": [BOB]})[0], [])
        self.assertEqual([a[0] for a in run(events(line), staff=[BOB])[0]], ["Admin sign-in"])

    def test_game_master_by_non_staff(self):
        line = (f"SCRIPT       : INFO: Editor EDIT: Player Bob (playerID = 1 | UUID = {BOB}) opened the editor "
                f"while being at <1,2,3>.")
        self.assertEqual(run(events(line), staff=[BOB])[0], [])
        self.assertEqual([a[0] for a in run(events(line, line))[0]], ["Game Master opened"])

    def test_rcon(self):
        found = events("BACKEND   (W): [RCON] 167.114.219.10:41234 Authorization DENIED",
                       "BACKEND   (W): [RCON] 127.0.0.1:41234 Authorization DENIED",
                       "BACKEND      : [RCON] 127.0.0.1:5000 Authorized as Client #1 | Connected clients: [1/16]",
                       "BACKEND      : [RCON] 51.222.127.4:5000 Authorized as Client #2 | Connected clients: [2/16]")
        alerts, attempts = run(found)
        self.assertEqual([a["ip"] for a in attempts], ["167.114.219.10"])
        self.assertEqual([a[0] for a in alerts], ["RCON login"])
        self.assertEqual(run(found, trusted={"51.222.127.4", "167.114.219.10"}), ([], []))

    def test_old_lines_count_but_do_not_alert(self):
        found = events(*[floating_kill("Flyer", BOB)] * 3)
        for e in found:
            e["at"] -= 3600
        self.assertEqual(run(found)[0], [])

    def test_old_settings_get_the_new_checks_on(self):
        doc, problems = welcome_doc.check_staffalerts({"on": True, "count": 3, "seconds": 60})
        self.assertEqual(problems, [])
        self.assertEqual((doc["refused_on"], doc["floating_on"], doc["admin_on"], doc["admin_fails"]),
                         (True, True, True, 3))


class Manager(unittest.TestCase):
    def test_alerts_reach_the_staff_list_and_rcon_fails_the_attack_list(self):
        db = PanelDB(":memory:")
        self.addCleanup(db.close)
        manager = ServerManager(PanelConfig(servers=[ServerConfig("one", "Server 1")]), db, alerts=Alerts(""))
        found = events(*[floating_kill("Flyer", BOB)] * 3,
                       "BACKEND   (W): [RCON] 167.114.219.10:41234 Authorization DENIED")
        manager.log_alerts(manager.states["one"], found)
        self.assertEqual([r["title"] for r in db.staff_alerts(10)], ["Floating killer on Server 1"])
        self.assertEqual(db.attempts_from("167.114.219.10", 0)["n"], 1)
