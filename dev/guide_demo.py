"""A made-up OYB Control for the guide's screenshots: two fake servers, a
few dozen players, a cheater, bans, notes and a finished game in History.
Nothing in it is real.

    .venv/bin/python dev/guide_demo.py [port] [public]

Logins: gazlagom (owner), burd (admin), rookie (moderator), all with the
password guide-demo-1. Then run dev/guide_shots.py to retake the pictures.
With "public" it listens on every address and gives each login its own
random password, printed at start, for trying it out on a VPS.
"""

import asyncio
import json
import random
import secrets
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aiohttp import web  # noqa: E402

from bot.storage.account_links import AccountLinks  # noqa: E402
from bot.storage.combat_store import migrate as migrate_combat  # noqa: E402
from dev.fake_rcon import FakeRcon  # noqa: E402
from panel import archive, auth  # noqa: E402
from panel.config import PanelConfig, ServerConfig  # noqa: E402
from panel.db import PanelDB, now  # noqa: E402
from panel.servers import ServerManager  # noqa: E402
from panel.web import create_app  # noqa: E402

PASSWORD = "guide-demo-1"
GB = 1024 ** 3

# name, identity, ip, side
PLAYERS = [
    ("Sgt Havoc", "5f1c2a90-8b1e-4a57-9a3e-2d4b6c8e0f11", "203.0.113.7", "US"),
    ("Pte Rook", "a0b1c2d3-e4f5-4a6b-8c7d-9e0f1a2b3c4d", "198.51.100.4", "US"),
    ("Rook_PS5", "b1c2d3e4-f5a6-4b7c-8d9e-0f1a2b3c4d5e", "198.51.100.4", "US"),
    ("Cpl Fennel", "0e9d8c7b-6a5f-4e3d-8c2b-1a0f9e8d7c6b", "192.0.2.44", "USSR"),
    ("Lt Marsh", "1d2e3f40-5a6b-4c7d-8e9f-0a1b2c3d4e5f", "192.0.2.90", "USSR"),
    ("Kestrel", "2e3f4051-6b7c-4d8e-9f0a-1b2c3d4e5f60", "198.51.100.23", "US"),
    ("Dusty_Boots", "3f405162-7c8d-4e9f-8a1b-2c3d4e5f6071", "203.0.113.61", "USSR"),
    ("Dreadful", "40516273-8d9e-4f0a-9b2c-3d4e5f607182", "100.64.12.9", "USSR"),
]
ON_EU1 = [0, 1, 3, 4, 5, 7]
ON_EU2 = [6, 2]
BANNED = ("Cheater_X", "51627384-9e0f-4a1b-8c3d-4e5f60718293", "100.64.12.9")


def clock(t):
    return time.strftime("%H:%M:%S.000", time.localtime(t))


def person(p):
    return f"{p[0]} (playerID = {PLAYERS.index(p) + 1} | UUID = {p[1]})"


def arrive(t, p, n):
    c = clock(t)
    return (f"{c}  DEFAULT      : BattlEye Server: 'Player #{n} {p[0]} ({p[2]}:2304) connected'\n"
            f"{c}  DEFAULT      : BattlEye Server: 'Player #{n} {p[0]} - BE GUID: {p[1].replace('-', '')}'\n"
            f"{c}   NETWORK      : ### Updating player: PlayerId={n}, Name={p[0]}, rplIdentity=0x{n:x}, IdentityId={p[1]}\n"
            f"{c}   SCRIPT       : INFO: Faction: player {person(p)} has joined faction #AR-Faction_{p[3]} ({p[3]})\n")


def kill(t, killer, victim, metres, zone="Chest", damage="KINETIC", relation="ENEMY", at=(1200, 8800)):
    by = "AI" if killer is None else \
        f"{person(killer)} from {killer[3]} faction who was at that time at <{at[0]}, 30, {at[1]}>"
    return (f"{clock(t)}   SCRIPT       : INFO: KILL {relation}: {person(victim)} from {victim[3]} faction at "
            f"<{4560 + metres}, 30, 5010> was killed by {by} [{metres}m away from the corpse]. "
            f"With last inflicted damage type {damage} to the '{zone}' hit zone\n")


def game_log(start, length, rng, late=()):
    lines = [f"{clock(start)}  ENGINE       : Arma Reforger server\n"]
    for n, p in enumerate(PLAYERS):
        if p not in late:
            lines.append(arrive(start + 60 + n * 45, p, n))
    t = start + 600
    while t < start + length:
        a, b = rng.sample(PLAYERS[:7], 2)
        if a[3] != b[3]:
            lines.append(kill(t, a, b, rng.randint(15, 320), rng.choice(["Chest", "Head", "LThigh", "RArm"])))
        t += rng.randint(40, 160)
        if rng.random() < 0.3:
            lines.append(f"{clock(t)}   ENGINE       : FPS: {rng.uniform(38, 52):.1f}\n")
    for n, p in enumerate(PLAYERS):
        if rng.random() < 0.5:
            lines.append(f"{clock(start + length - 900 + n * 60)}  DEFAULT      : BattlEye Server: "
                         f"'Player #{n} {p[0]} disconnected'\n")
    return lines


def write_game(root, start, lines):
    folder = Path(root, time.strftime("logs_%Y-%m-%d_%H-%M-%S", time.localtime(start)))
    folder.mkdir(parents=True)
    # Lines only carry a clock time, so anything before the start's time of
    # day happened after midnight.
    begun = time.strftime("%H:%M:%S", time.localtime(start))
    ordered = sorted(lines, key=lambda line: (line[:8] < begun, line[:8]))
    (folder / "console.log").write_text("".join(ordered))
    (folder / "script.log").write_text("")


def seed_logs(root, rng):
    t = now()
    old = t - 30 * 3600
    write_game(Path(root, "eu1"), old, game_log(old, 5 * 3600, rng))
    live = t - 2 * 3600
    dread, rook, havoc, kestrel = PLAYERS[7], PLAYERS[1], PLAYERS[0], PLAYERS[5]
    lines = [line for line in game_log(live, 2 * 3600 - 300, rng, late=(dread,)) if "disconnected" not in line]
    lines.append(f"{clock(t - 20)}   ENGINE       : FPS: 47.3\n")
    burst = t - 25 * 60
    lines.append(arrive(burst - 240, dread, 7))
    lines += [kill(burst, None, v, 0, zone, "FRAGMENTATION", "KILLED_BY_NEUTRAL_OR_FACTIONLESS")
              for v, zone in ((rook, "Head"), (havoc, "Head"), (kestrel, "Chest"))]
    lines.append(kill(burst + 50, dread, PLAYERS[2], 70, "Head", at=(4590, 5020)))
    lines += [kill(t - 12 * 60 + n * 60, rook, PLAYERS[4], 30, relation="TK") for n in range(3)]
    write_game(Path(root, "eu1"), live, lines)
    write_game(Path(root, "eu2"), t - 3 * 3600, game_log(t - 3 * 3600, 3 * 3600 - 200, rng))


def seed_bridge(data):
    """What the bot would report back: the Discord's roles and channels."""
    roles = [("Owner", "#e74c3c", "it has permissions; button roles must have none"),
             ("OYB Bot", "#d9a441", "it sits above the bot's role; move the bot's role higher"),
             ("Moderator", "#3498db", "it has permissions; button roles must have none"),
             ("US", "#3b5b8c", None), ("USSR", "#b23a32", None), ("FIA", "#8a7b3f", None),
             ("Event pings", "#a9bc8c", None), ("Squad Alpha", "#95a5a6", None), ("Squad Bravo", "#95a5a6", None),
             ("OYB Member", "#a9bc8c", None)]
    channels = [("start-here", "WELCOME"), ("rules", "WELCOME"), ("announcements", "WELCOME"),
                ("general", "COMMUNITY"), ("looking-for-squad", "COMMUNITY"), ("servers", "SERVERS"),
                ("open-support-ticket", "SUPPORT")]
    (data / "panel_bridge.json").write_text(json.dumps({
        "updated": now(), "guild": "OYB", "member_events": True, "member_role": "OYB Member",
        "start_channel": "900000000000000001",
        "link_requests": {
            "pending": [{"token": "c" * 32, "discord_id": "610000000000000001", "member": "kestrel",
                         "identity": PLAYERS[5][1], "name": "Kestrel", "created": now() - 1500},
                        {"token": "d" * 32, "discord_id": "610000000000000002", "member": "boots",
                         "identity": None, "name": "Dusty Boots", "created": now() - 400}],
            "linked": [{"discord_id": str(610000000000000010 + n), "member": name.lower().replace(" ", ""),
                        "identity": identity, "name": name, "at": now() - 86400 * (n + 1),
                        "how": ("auto:tracker", "admin:1", "panel:gazlagom")[n % 3]}
                       for n, (name, identity, _, _) in enumerate(PLAYERS[:4])]},
        "servers": [{"id": "server-1", "default": "Classic", "label": "Classic", "enabled": True,
                     "settings": "**Map:** Everon · **Players:** 128 · Vanilla, Conflict"},
                    {"id": "server-2", "default": "3x Everon", "label": "3x Everon", "enabled": True,
                     "settings": "**Map:** Everon · **Players:** 128 · 3x supply and XP"},
                    {"id": "server-3", "default": "Classic #2", "label": "Classic #2", "enabled": True,
                     "settings": "**Map:** Everon · **Players:** 128 · Vanilla, Conflict"}],
        "settings_now": {"ONBOARDING_CHANNEL_ID": "900000000000000001", "MATCH_ALERT_CHANNEL_ID": "900000000000000003",
                         "LIVE_BOARD_CHANNEL_ID": "", "GAME_LEADERBOARD_CHANNEL_ID": "", "LEADERBOARD_CHANNEL_ID": "",
                         "FACTION_CHANNEL_ID": "900000000000000001", "RANK_LOG_CHANNEL_ID": "",
                         "MEMBER_ROLE_NAME": "OYB Member", "UNVERIFIED_ROLE_NAME": "Unverified"},
        "categories": [{"id": "700000000000000001", "name": "WELCOME"}, {"id": "700000000000000002", "name": "SUPPORT"},
                       {"id": "700000000000000003", "name": "COMMUNITY"}],
        "ban_settings": {"dm_enabled": True, "dm_title": "", "dm_text": "", "tickets_enabled": True,
                         "appeal": "Open a General Support ticket in <#900000000000000007> to appeal.",
                         "ticket_channel": "900000000000000007", "ticket_categories": ["700000000000000002"],
                         "ticket_title": "", "panel_url": ""},
        "card": {"title": "🎮 OYB Servers", "rules_title": "🎮 OYB · In-game rules",
                 "intro": "Live status for all OYB servers. When a match starts, the announcements channel pings "
                          "whoever opted in to that server's alerts. This channel is read-only.",
                 "rules": "• No cheating, exploits, intentional teamkilling or griefing.\n"
                          "• Do not steal or deliberately destroy friendly vehicles or equipment.\n"
                          "• Stay **400 metres** from the enemy MOB.\n• Maximum **6 supply crates per base**.\n"
                          "• No abusive behaviour or radio spam."},
        "roles": [{"id": str(800000000000000000 + n), "name": name, "colour": colour, "problem": problem}
                  for n, (name, colour, problem) in enumerate(roles)],
        "channels": [{"id": str(900000000000000001 + n), "name": name, "category": category}
                     for n, (name, category) in enumerate(channels)]}))


def seed_bot(data):
    data.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(data / "playtime.sqlite3") as db:
        db.execute("CREATE TABLE totals (server TEXT, identity TEXT, name TEXT, seconds REAL NOT NULL, PRIMARY KEY(server, identity))")
        db.execute("CREATE TABLE global_time(identity TEXT PRIMARY KEY, milliseconds INTEGER NOT NULL)")
        for n, p in enumerate(PLAYERS):
            db.execute("INSERT INTO totals VALUES (?, ?, ?, ?)", ("eu1", p[1], p[0], 36000 + n * 9000))
            db.execute("INSERT INTO global_time VALUES (?, ?)", (p[1], (36000 + n * 9000) * 1000))
    links = AccountLinks(str(data / "account_links.sqlite3"))
    migrate_combat(links.db)
    with links.db:
        for n, p in enumerate(PLAYERS[:5]):
            links.db.execute("INSERT INTO account_links VALUES (?, ?, ?, 0, 'demo')",
                             (n + 1, 391843351495700000 + n, p[1]))
        for n, p in enumerate(PLAYERS[:7]):
            links.db.execute("INSERT INTO combat_totals VALUES (?, ?, ?, ?, '2026-09-26')",
                             (p[1], 140 + n * 37, 120 + n * 21, n % 3))
    links.db.close()


def seed_panel(db, config, passwords=None):
    for name, role in (("gazlagom", "owner"), ("burd", "admin"), ("rookie", "moderator")):
        db.add_user(name, auth.hash_password((passwords or {}).get(name, PASSWORD)), role)
    t = now()
    for server in ("eu1", "eu2"):
        for n in range(24 * 12):
            at = t - n * 300
            rss = int((1.3 + 0.25 * (1 - (n % 72) / 72)) * GB)
            db.db.execute("INSERT OR REPLACE INTO memory_samples (server, at, rss) VALUES (?, ?, ?)", (server, at, rss))
        db.db.execute("INSERT INTO baselines (server, pid, started, rss) VALUES (?, ?, ?, ?)",
                      (server, 4242 if server == "eu1" else 4343, t - 2 * 3600, int(1.2 * GB)))
        db.add_event(server, "started", "", at=t - 2 * 3600)
        db.add_event(server, "stopped", "by an admin", at=t - 2 * 3600 - 20)
    db.add_event("eu1", "crashed", "", at=t - 4 * 86400)
    db.db.commit()
    name, identity, ip = BANNED
    db.saw_player(identity, name, "eu1", at=t - 3 * 86400)
    db.db.execute("INSERT INTO connections (identity, ip, guid, name, server, first_seen, last_seen) VALUES (?, ?, ?, ?, ?, ?, ?)",
                  (identity, ip, "0" * 32, name, "eu1", t - 3 * 86400, t - 3 * 86400))
    ban = db.add_ban(identity, name, "Spawning explosions", "burd", None)
    db.add_ip_bans(ban, [ip])
    db.log("burd", "ban", "", name, "Permanent — Spawning explosions")
    db.add_ban(PLAYERS[6][1], PLAYERS[6][0], "Teamkilling at main base", "gazlagom", t + 20 * 3600)
    db.log("gazlagom", "ban", "", PLAYERS[6][0], "1 day — Teamkilling at main base")
    db.add_note(PLAYERS[1][1], "burd", "Warned for teamkilling at the airfield. Next time is a 1 day ban.")
    db.add_note(PLAYERS[7][1], "gazlagom", "Named in two explosion flags. Spectate when he's on.")
    db.log("rookie", "kick", "eu1", "Pte Rook", "")
    db.log("gazlagom", "restart mission", "eu1", "", "")
    for n, at in enumerate((t - 5 * 86400, t - 2 * 86400)):
        db.add_incident("eu1" if n else "eu2", at, "3 players killed by explosions credited to AI in the same second",
                        [{"identity": PLAYERS[7][1], "name": PLAYERS[7][0]}, {"identity": PLAYERS[0][1], "name": "Sgt Havoc"}])
    for server, ago, title, text in (
            ("eu1", 600, "Stacked loadout on OYB #1 Everon", "**Kestrel** is carrying 9 scopes on OYB #1 Everon (limits 4 scopes, 6 morphine). Most likely the supplies refund glitch."),
            ("eu1", 900, "Auto-kicked on OYB #1 Everon", "**Kestrel** was kicked for carrying 9 scopes."),
            ("eu2", 3 * 3600, "Mass teamkill on OYB #2 Arland", "**Dusty_Boots** teamkilled 4 players in 20 seconds: Rook_PS5, Lt Marsh, Kestrel, Cpl Fennel."),
            ("eu1", 26 * 3600, "AP mine spam on OYB #1 Everon", "**Pte Rook** has 6 mine kills this game, 3 of them teammates."),
            ("eu1", 2 * 86400, "Supply jump on OYB #1 Everon", "**Dreadful** took 1,800 supplies out of Morton in one save."),
            ("eu1", 4 * 86400, "Server crash on OYB #1 Everon", "The server stopped without a shutdown in the log."),
            ("", 5 * 3600, "Network: packets being lost on the way out", "The box dropped 312 packets in the last minute.")):
        db.add_staff_alert(server, t - ago, title, text)
    for ago, title, text, quiet in (
            (400, "Teleport on OYB #1 Everon", "4 players at once between two autosaves (Sgt Havoc, Kestrel, Lt Marsh, "
             "Cpl Fennel): they moved together, most likely one helicopter or truck ride.", True),
            (1500, "XP farming on OYB #1 Everon", "**Dreadful** gained 900 game XP in 10 min between two autosaves "
             "without a kill (from 2100 to 3000).", True),
            (300, "XP farming on OYB #1 Everon", "**Dreadful** gained 1100 game XP in 10 min between two autosaves "
             "without a kill (from 3000 to 4100). Second time this game.", False)):
        db.add_staff_alert("eu1", t - ago, title, text, quiet=quiet)


def seed_builds(db, rng):
    """One game's worth of build menu pieces on OYB #1, so the Builds page has something to show."""
    t = now()
    game = t - 2 * 3600
    bases = {"b1": ("Le Moule", "USSR", 6000.0, 5200.0), "b2": ("Entre-Deux", "US", 5100.0, 6900.0),
             "b3": ("Figari", "USSR", 4400.0, 9700.0), "b4": ("Provins", "US", 3200.0, 7600.0)}
    kinds = {"US": ("E_Barricade_S_US_01", "E_BarbedTapeKnifeRest_S_US_01", "E_SandbagWallSolidPlastic_S_US_01",
                    "E_SupplyCache_S_US_01", "E_AmmoStorage_S_US_01", "E_Helipad_L_Conflict_US_01"),
             "USSR": ("E_SandbagWallSolidBurlap_S_USSR_01", "E_BarbedTapeTriple_S_USSR_01", "E_GuardTower_S_USSR_01",
                      "E_SupplyCache_S_USSR_01", "E_FloodlightGenerator_S_USSR_01", "E_VehicleMaintenance_S_Conflict_USSR_01")}
    builders = {"US": PLAYERS[:4], "USSR": PLAYERS[4:9]}
    build = {}
    for n in range(140):
        key = rng.choice(list(bases))
        name, side, x, z = bases[key]
        if rng.random() < 0.15:
            x, z = x + rng.uniform(800, 1500), z + rng.uniform(-900, 900)
        who = rng.choice(builders[side])
        build[f"p{n}"] = {"kind": "structure", "name": rng.choice(kinds[side]), "author": who[1],
                          "x": round(x + rng.uniform(-120, 120), 1), "z": round(z + rng.uniform(-120, 120), 1),
                          "progress": 1.0 if rng.random() > 0.05 else round(rng.uniform(0.2, 0.9), 2),
                          "at": int(game + rng.uniform(0, t - game))}
    db.add_save("eu1", game, t - 120, 0, {"base": {k: {"name": v[0], "faction": v[1], "x": v[2], "z": v[3]}
                                                  for k, v in bases.items()}, "build": build})


def seed_numbers(db, rng):
    """A month of games, so Unusual players has a crowd to compare against."""
    crowd = [(name, identity) for name, identity, _, _ in PLAYERS]
    crowd += [(f"Rifleman{n}", f"6{n:07d}-0000-4000-8000-000000000000") for n in range(10)]
    for game in range(24):
        started = now() - (game + 1) * 86400
        players = []
        for name, identity in rng.sample(crowd, 12):
            cheat = name == "Dreadful"
            kills = rng.randint(14, 22) if cheat else rng.randint(3, 12)
            players.append({"identity": identity, "name": name, "first": 0, "last": rng.randint(3000, 7000),
                            "kills": kills, "deaths": rng.randint(2, 4) if cheat else rng.randint(4, 12),
                            "rifle": kills, "heads": int(kills * (0.7 if cheat else rng.uniform(0.15, 0.35))),
                            "long": int(kills * (0.3 if cheat else rng.uniform(0, 0.1))),
                            "metres": kills * 180.0, "measured": kills})
        db.add_game_players("eu1", f"logs_demo_{game}", started, players)


def seed_charts(db, rng):
    """A day of readings, so the charts and the Monitor have lines on them."""
    t = now()
    for at in range(t - 86400, t, 60):
        hour = (at % 86400) / 3600
        busy = max(0.0, min(1.0, (hour - 14) / 6)) if hour < 22 else 0.4
        db.add_box_sample({"cpu": 30 + 35 * busy + rng.uniform(-4, 4), "load1": 2 + 3 * busy, "mem_used": int((9 + 4 * busy) * GB),
                           "mem_total": 32 * GB, "rx_mbps": 8 + 30 * busy + rng.uniform(0, 4), "tx_mbps": 12 + 50 * busy,
                           "udp_sndbuf": 0}, at=at)
        for server, scale in (("eu1", 1.0), ("eu2", 0.4)):
            db.add_server_sample(server, {"players": round(40 * busy * scale + rng.uniform(0, 3)), "proc_cpu": 40 + 50 * busy * scale,
                                          "rss": int((1.3 + 0.4 * busy * scale) * GB), "fps": 58 - 14 * busy * scale + rng.uniform(-2, 2),
                                          "query_ok": 1, "query_ms": 35 + rng.uniform(0, 8)}, at=at)


def stand_in_map(root):
    """The real Everon tiles are a big download; the guide's pictures use a plain island instead."""
    from PIL import Image, ImageDraw
    size = 2048
    im = Image.new("RGB", (size, size), (28, 52, 70))
    d = ImageDraw.Draw(im)
    d.polygon([(420, 300), (900, 180), (1500, 330), (1760, 760), (1700, 1350), (1380, 1800), (800, 1850), (380, 1500),
               (260, 900)], fill=(62, 84, 48))
    d.polygon([(700, 600), (1100, 520), (1350, 800), (1250, 1150), (850, 1200), (640, 950)], fill=(78, 98, 56))
    for a, b in (((500, 700), (1600, 900)), ((900, 300), (1000, 1800)), ((420, 1400), (1500, 1500))):
        d.line([a, b], fill=(150, 140, 110), width=6)
    for n in range(0, size, 160):
        d.line([(n, 0), (n, size)], fill=(255, 255, 255, 30), width=1)
        d.line([(0, n), (size, n)], fill=(255, 255, 255, 30), width=1)
    path = root / "stand-in-map.png"
    im.save(path)
    return path


def demo_kills(db, rng):
    """A week of kills with places, for the kill map: a busy town, a contested hill and scattered fights."""
    t = now()
    hot = [(5300, 6200), (7200, 7700), (6100, 4350)]
    # Hit zones in the proportions a real night on our servers had.
    zones = ["Chest"] * 16 + ["Head"] * 15 + ["Abdomen"] * 5 + ["Neck"] * 3 + ["Hips"] * 3 + ["LThigh", "RThigh", "LThigh",
             "LCalf", "RCalf", "LArm", "RArm", "LForearm", "RForearm", "LFoot", "RHand"]
    events = []
    for n in range(420):
        at = t - int(rng.random() ** 2 * 7 * 86400) - 60
        cx, cy = rng.choice(hot) if rng.random() < .7 else (rng.uniform(3000, 9000), rng.uniform(3000, 9500))
        went = (cx + rng.gauss(0, 180), cy + rng.gauss(0, 180))
        killer, victim = rng.sample(PLAYERS, 2)
        ai = rng.random() < .12
        came = None if ai else (went[0] + rng.uniform(-300, 300), went[1] + rng.uniform(-300, 300))
        events.append({"at": at, "kind": "teamkill" if not ai and rng.random() < .08 else "kill",
                       "killer": "" if ai else killer[1], "killer_name": None if ai else killer[0], "by_ai": ai,
                       "victim": victim[1], "victim_name": victim[0], "damage": "EXPLOSIVE" if ai else "KINETIC",
                       "distance": None if ai else ((came[0] - went[0]) ** 2 + (came[1] - went[1]) ** 2) ** .5,
                       "zone": "Hips" if ai else ("Head" if killer[0] == "Dreadful" and rng.random() < .5 else rng.choice(zones)),
                       "victim_at": went, "killer_at": came})
    db.add_kills("eu1", archive.kill_rows(events))


def seed_instances(folder):
    """Stand-in AMP server folders, so the Servers pages have something to show off Linux."""
    from panel import files
    mods = ",".join(json.dumps({"modId": f"{n:016X}", "name": f"Mod {n}", "version": ""}) for n in range(1, 31))
    for name, title, players, on in (("OYB01", "OYB #1 | Everon Conflict | EU", 64, True),
                                      ("OYB02", "OYB #2 | Arland Conflict | EU", 48, True),
                                      ("OYB03", "OYB #3 | Training", 16, False)):
        (folder / name).mkdir(parents=True)
        settings = {"name": title, "$MaxUsers": players, "mods": mods if on else "", "admins": '"a","b","c"'}
        (folder / name / files.KVP).write_text(files.SETTINGS_LINE + json.dumps(settings) + "\n", encoding="utf-8")
        game = folder / name / "arma-reforger" / "1874900"
        (game / "Configs").mkdir(parents=True)
        (game / "Configs" / "serverconfig.json").write_text(json.dumps({"game": {"name": title}}, indent=2), encoding="utf-8")
        profile = game / "AReforgerMaster" / "profile"
        for day in range(3):
            logs = profile.parent / "logs" / f"logs_2026-12-0{5 + day}_06-00-00"
            logs.mkdir(parents=True)
            (logs / "console.log").write_text("Demo log line\n" * (200 * (day + 1)), encoding="utf-8")
        (profile / ".save").mkdir(parents=True)
        (profile / ".save" / "game.blob").write_bytes(b"\0" * 4096)
    return folder


class DemoAmp:
    """A pretend AMP for the demo: power buttons go through the same steps a real one
    reports (Starting, Ready, Stopping...), a few seconds each, and settings are kept in memory."""

    STEPS = {"start": [(5, 4), (10, 6), (20, 0)], "stop": [(40, 4), (0, 0)], "restart": [(30, 3), (10, 5), (20, 0)],
             "update": [(75, 8), (20, 0)]}

    def __init__(self, folder):
        from panel import files
        self.folder = folder
        self.amp_on = {"OYB01": True, "OYB02": True, "OYB03": False}
        self.since = {"OYB01": time.time() - 2 * 3600, "OYB02": time.time() - 5 * 3600}
        self.plan = {name: [(20 if name in self.since else 0, 0)] for name in self.amp_on}
        self.started = {name: time.time() for name in self.amp_on}
        self.values = {}
        files.amp_running = lambda base, proc="/proc": self.amp_on.get(base.name, False)
        files.game_process = lambda base, proc="/proc": (
            {"pid": 1, "memory": int(1.4 * GB), "up": int(time.time() - self.since[base.name])}
            if self.state(base.name) == 20 and base.name in self.since else None)

    def state(self, name):
        left = time.time() - self.started[name]
        for state, seconds in self.plan[name]:
            if not seconds or left < seconds:
                if state == 20:
                    self.since.setdefault(name, time.time())
                else:
                    self.since.pop(name, None)
                return state
            left -= seconds
        return self.plan[name][-1][0]

    def go(self, name, action):
        self.plan[name], self.started[name] = self.STEPS[action], time.time()
        if action == "update" and self.state(name) == 0:
            self.plan[name] = [(75, 8), (0, 0)]

    async def instances(self):
        return {name: {"InstanceID": name.lower(), "InstanceName": name, "FriendlyName": name, "Running": on,
                       "Module": "GenericModule"} for name, on in self.amp_on.items()}

    def forget_instances(self):
        pass

    def _need(self, inst):
        from panel.amp import AmpError
        if not self.amp_on.get(inst["InstanceName"]):
            raise AmpError(f"{inst['InstanceName']}'s AMP is off.")
        return inst["InstanceName"]

    async def status(self, inst):
        name = self._need(inst)
        state = self.state(name)
        up = int(time.time() - self.since[name]) if state == 20 and name in self.since else 0
        users = {"OYB01": 41, "OYB02": 18}.get(name, 0) if state == 20 else 0
        return {"State": state, "Uptime": f"{up // 3600:02d}:{up % 3600 // 60:02d}:{up % 60:02d}",
                "Metrics": {"CPU Usage": {"RawValue": 38 if state == 20 else 2, "MaxValue": 100, "Units": "%"},
                            "Memory Usage": {"RawValue": 5200 if state == 20 else 300, "MaxValue": 16000, "Units": "MB"},
                            "Active Users": {"RawValue": users, "MaxValue": 64}}}

    async def power(self, inst, action, wait=90, pause=3, step=None):
        name = inst["InstanceName"]
        if not self.amp_on.get(name):
            if action != "start":
                self._need(inst)
            if step:
                step("Switching its AMP on first")
            await asyncio.sleep(3)
            self.amp_on[name] = True
        self.go(name, action)

    async def restart(self, inst):
        await self.power(inst, "restart")

    async def instance_power(self, name, action):
        await asyncio.sleep(2)
        self.amp_on[name] = action == "start"
        if action == "stop":
            self.plan[name], self.started[name] = [(0, 0)], time.time()

    def _kvp(self, name):
        from panel import files
        line = (self.folder / name / files.KVP).read_text(encoding="utf-8").splitlines()[0]
        return json.loads(line[len(files.SETTINGS_LINE):])

    async def setting(self, inst, key):
        return str(self.values.get((self._need(inst), key), self._kvp(inst["InstanceName"]).get(key, "")))

    async def change_setting(self, inst, key, change):
        value = change(await self.setting(inst, key))
        self.values[(inst["InstanceName"], key)] = value
        return value

    async def admins(self, inst):
        from panel.amp import parse_ids
        return parse_ids(await self.setting(inst, "admins"))

    async def change_admins(self, inst, add=(), remove=()):
        from panel.amp import format_ids
        ids = [i for i in await self.admins(inst) if i not in remove]
        ids += [i for i in add if i not in ids]
        self.values[(inst["InstanceName"], "admins")] = format_ids(ids)
        return ids

    async def configs(self, inst, nodes):
        name = self._need(inst)
        return [{"Name": node.rsplit(".", 1)[-1], "Node": node, "InputType": "text", "Subcategory": "Server:dns:1",
                 "CurrentValue": self.values.get((name, node), "")} for node in nodes]

    async def settings_spec(self, inst):
        self._need(inst)
        return {}

    async def set_config(self, inst, node, value):
        self.values[(self._need(inst), node)] = value

    async def set_configs(self, inst, values):
        for node, value in values.items():
            await self.set_config(inst, node, value)
        return {}

    async def send_console(self, inst, message):
        self._need(inst)


async def main(port, public=False):
    rng = random.Random(7)
    root = Path(tempfile.mkdtemp(prefix="oyb-guide-"))
    seed_logs(root / "logs", rng)
    seed_bot(root / "bot")
    seed_bridge(root / "bot")
    loop = asyncio.get_running_loop()
    rcons = {}
    for server, picks, rcon_port in (("eu1", ON_EU1, 19991), ("eu2", ON_EU2, 19992)):
        players = [(str(n), PLAYERS[i][0], PLAYERS[i][1]) for n, i in enumerate(picks)]
        rcons[server] = FakeRcon("demo", players)
        await loop.create_datagram_endpoint(lambda s=server: rcons[s], local_addr=("127.0.0.1", rcon_port))
    servers = [
        ServerConfig("eu1", "OYB #1 Everon", rcon_port=19991, rcon_password="demo", service="reforger-eu1",
                     log_dir=str(root / "logs" / "eu1"), amp_instance="OYB01"),
        ServerConfig("eu2", "OYB #2 Arland", rcon_port=19992, rcon_password="demo", service="reforger-eu2",
                     log_dir=str(root / "logs" / "eu2"), amp_instance="OYB02"),
        ServerConfig("eu3", "OYB #3 Training", rcon_port=19993, rcon_password="demo", amp_instance="OYB03"),
    ]
    config = PanelConfig(database=str(root / "data" / "panel.sqlite3"), cookie_secure=False, poll_seconds=2, site_hosts=["site.localhost"],
                         oyb_data=str(root / "bot"), servers=servers)
    db = PanelDB(config.database)
    passwords = {name: secrets.token_urlsafe(9) for name in ("gazlagom", "burd", "rookie")} if public else None
    seed_panel(db, config, passwords)
    seed_numbers(db, rng)
    seed_charts(db, rng)
    seed_builds(db, rng)
    demo_kills(db, rng)
    db.publish_discord_doc("cards", json.dumps({
        "eu1": {"description": "Conflict · Everon", "address": "203.0.113.10:2001"},
        "eu2": {"description": "Conflict · Arland", "address": "203.0.113.10:2002"},
        "eu3": {"description": "Training ground", "address": "203.0.113.10:2003"}}), "gazlagom")
    from bot.mortar import calibration
    import panel.web
    entry = json.loads(Path(calibration.CONFIG).read_text(encoding="utf-8"))
    entry.pop("tiles")
    entry["max_zoom"] = 3
    entry["image"] = {"path": str(stand_in_map(root))}
    demo_map = calibration.read(entry)
    panel.web.mortar_map = lambda: demo_map

    async def sampler(unit):
        pid = 4242 if unit == "reforger-eu1" else 4343
        return {"pid": pid, "rss": int(1.45 * GB), "age": now() - (now() - 2 * 3600)}

    manager = ServerManager(config, db, sampler=sampler)
    app = create_app(config, db, manager)
    app[panel.web.FILES_ROOT] = seed_instances(root / "instances")
    app[panel.web.AMP] = DemoAmp(app[panel.web.FILES_ROOT])
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0" if public else "127.0.0.1", port).start()
    print(f"Demo panel on port {port} (data in {root})", flush=True)
    for name, password in (passwords or {}).items():
        print(f"  {name}: {password}", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 8099, "public" in sys.argv[2:]))
