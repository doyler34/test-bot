"""Who connected from where, and the live feed, read from the console logs.

BattlEye logs the IP when a player connects; the game logs their identity a
moment later under the same name. Pairing the two gives identity, name and IP
for every connection, which is what finds alt accounts sharing an address.
Joins, leaves, kills and side picks along the way make up the live feed.
"""

import re
import time
from pathlib import Path

from bot.tracking import log_rules as rules
from bot.tracking.combat_parser import HEADER as KILL, JOINED as SIDE, PERSON, damage_type, distance, parse_kill, person
from bot.tracking.log_rules import folder_start

STAMP, FOLDER = rules.CLOCK, rules.FOLDER
CONNECT, LEAVE, GUID, PLATFORM = rules.BE_CONNECTED, rules.BE_DISCONNECTED, rules.BE_GUID, rules.BE_PLATFORM
AUTH, IDENTITY, STEAM_ID = rules.AUTHENTICATED, rules.UPDATING_PLAYER, rules.STEAM_ID
FPS, DISCONNECT = rules.FPS, rules.DISCONNECT_REASON
ZONE = re.compile(r"to the '(\w+)' hit zone")
# How the game writes a killer who has left: an empty UUID.
LEFT_KILLER = re.compile(r" \(playerID = \d+ \| UUID = \)")
VICTIM_AT = re.compile(r" at <(-?[\d.]+), -?[\d.]+, (-?[\d.]+)> was killed by ")
# A script exception's reason and class sit on untimestamped lines under it.
VM_ERROR = re.compile(r"SCRIPT\s*\(E\): Virtual Machine Exception")
VM_CLASS = re.compile(r"^Class:\s*'(\w+)'")
SCRIPT_ERROR = re.compile(r"SCRIPT\s*\(E\).*(NULL pointer|INSTIGATOR_OTHER)")
# The game's own lines for a vote to kick: who started it against whom, then whether it passed.
VOTE_START = re.compile(r"VOTING SYSTEM - Player '(.*)' \(with player id = \d+\) started a vote to kick player "
                        r"'(.*)' \(with player id = \d+\)")
VOTE_END = re.compile(r"VOTING SYSTEM - Vote to kick player '(.*)' \(with player id = \d+\) (failed|succeeded)")
PENDING_SECONDS = 600


def new_state(base: float) -> dict:
    return {"base": base, "clock": None, "day": 0, "pending": {}, "rpl": {}}


def read_lines(lines, started: float) -> list[dict]:
    """Every event in one whole log, for going back over a past game."""
    reader, state = LogReader(""), new_state(started)
    return [e for e in map(lambda line: reader._line(line.rstrip("\n"), state), lines) if e]


class LogReader:
    """Follows every logs_*/console.log under one server's log directory."""

    def __init__(self, log_dir: str):
        self.root = Path(log_dir)
        self.files: dict[str, dict] = {}

    def folders(self) -> list[Path]:
        try:
            found = [p for p in self.root.iterdir() if p.is_dir() and folder_start(p) is not None]
        except OSError:
            return []
        return sorted(found, key=folder_start)

    def scan(self, positions: dict[str, int]) -> tuple[list[dict], dict[str, int]]:
        events, moved = [], {}
        for folder in self.folders():
            path = folder / "console.log"
            key = str(path)
            try:
                size = path.stat().st_size
            except OSError:
                continue
            start = positions.get(key, 0)
            if size < start:
                start = 0
            if size == start:
                continue
            state = self.files.setdefault(key, new_state(folder_start(folder)))
            with open(path, "rb") as fh:
                fh.seek(start)
                data = fh.read(size - start)
            end = data.rfind(b"\n") + 1
            if not end:
                continue
            for line in data[:end].decode("utf-8", errors="replace").splitlines():
                event = self._line(line, state)
                if event:
                    event["game"] = state["base"]
                    events.append(event)
            moved[key] = start + end
        return events, moved

    def _line(self, line: str, state: dict) -> dict | None:
        stamp = STAMP.match(line)
        if not stamp:
            if state.get("vm") and (match := VM_CLASS.match(line)):
                at, state["vm"] = state["vm"], None
                return {"kind": "error", "at": at, "where": match[1]}
            return None
        clock = int(stamp[1]) * 3600 + int(stamp[2]) * 60 + int(stamp[3])
        if state["clock"] is None:
            base = time.localtime(state["base"])
            state["start_clock"] = base.tm_hour * 3600 + base.tm_min * 60 + base.tm_sec
            if clock < state["start_clock"] - 60:
                state["day"] += 1
        elif clock < state["clock"] - 3600:
            state["day"] += 1
        state["clock"] = clock
        at = int(state["base"] - state["start_clock"] + clock + state["day"] * 86400)
        pending = state["pending"]
        if match := AUTH.search(line):
            state.setdefault("rpl", {})[match[1].lower()] = match[2].lower()
            return None
        elif match := PLATFORM.search(line):
            identity = state.setdefault("rpl", {}).get(match[1].lower())
            if not identity:
                return None
            steam = match[2] if STEAM_ID.fullmatch(match[2]) else ""
            return {"kind": "platform", "at": at, "identity": identity, "steam": steam,
                    "platform": "steam" if steam else "console"}
        elif match := CONNECT.search(line):
            ip = match[2].strip("[]")
            pending[match[1]] = {"ip": ip, "guid": "", "at": at}
            return {"kind": "join", "at": at, "text": f"{match[1]} connected", "ip": ip}
        elif match := LEAVE.search(line):
            return {"kind": "leave", "at": at, "text": f"{match[1]} disconnected", "ip": "", "name": match[1]}
        elif " KILL " in line and (match := KILL.fullmatch(line.rstrip())):
            return kill_event(line.rstrip(), match[2], match[3], at)
        elif VM_ERROR.search(line):
            state["vm"] = at
        elif match := SCRIPT_ERROR.search(line):
            return {"kind": "error", "at": at, "where": match[1]}
        elif match := SIDE.match(line.rstrip()):
            return {"kind": "side", "at": at, "text": f"{match[2]} joined {match[4]}", "ip": "",
                    "identity": match[3].lower(), "faction": match[4]}
        elif "VOTING SYSTEM" in line and (match := VOTE_START.search(line)):
            return {"kind": "vote", "at": at, "text": f"{match[1]} started a vote to kick {match[2]}", "ip": ""}
        elif "VOTING SYSTEM" in line and (match := VOTE_END.search(line)):
            outcome = "passed: they were kicked" if match[2] == "succeeded" else "failed"
            return {"kind": "vote", "at": at, "text": f"Vote to kick {match[1]} {outcome}", "ip": ""}
        elif rules.GAME_END.match(line):
            return {"kind": "gameover", "at": at}
        elif match := FPS.search(line):
            return {"kind": "fps", "at": at, "fps": float(match[1])}
        elif match := DISCONNECT.search(line):
            return {"kind": "disconnect", "at": at, "reason": int(match[1])}
        elif match := GUID.search(line):
            if match[1] in pending:
                pending[match[1]]["guid"] = match[2].lower()
        elif match := IDENTITY.search(line):
            name, identity = match[1], match[3].lower()
            seen = pending.pop(name, None)
            if seen and at - seen["at"] > PENDING_SECONDS:
                seen = None
            return {"kind": "identity", "identity": identity, "name": name, "at": at,
                    "ip": seen["ip"] if seen else "", "guid": seen["guid"] if seen else ""}
        return None


def kill_event(line, relation, body, at):
    """A kill for the feed. Who killed whom is decided by the bot's own parser, so the panel and the
    bot always agree; a name that fakes an ID gets neither credit nor blame."""
    parsed = parse_kill(line)
    victim = PERSON.match(body)
    parts = body.split(" was killed by ", 1)
    if not victim:
        return None
    if parsed is None:
        # The one line the bot skips but the feed still shows: a killer who had left by then
        # (no ID), so a mine still names its owner. Never when any name carries an ID.
        gone = LEFT_KILLER.sub("", parts[1], count=1) if len(parts) == 2 else ""
        if len(parts) != 2 or "UUID =" in gone or not person(body) or "UUID =" in parts[0][victim.end():]:
            return None
    metres, zone, where = distance(body), ZONE.search(body), VICTIM_AT.search(body)
    event = {"at": at, "ip": "", "relation": relation, "victim": parsed.victim if parsed else victim[2].lower(),
             "victim_name": victim[1], "distance": metres,
             "damage": damage_type(body), "zone": zone[1] if zone else None,
             "victim_at": (float(where[1]), float(where[2])) if where else None,
             "killer": None, "killer_name": None, "killer_at": None, "by_ai": False}
    if len(parts) == 1:
        event.update(kind="kill", text=f"{victim[1]} killed themselves", killer=event["victim"], killer_name=victim[1])
        return event
    killer = PERSON.match(parts[1]) if parsed and parsed.killer else None
    event["by_ai"] = bool(parsed) and parsed.killer is None
    name = killer[1] if killer else ("AI" if event["by_ai"] else parts[1].split(" (playerID")[0].split(" from ")[0])
    # Kept even when the line has no UUID for the killer (they'd left), so mines still name their owner.
    event["killer_label"] = name
    kind = "teamkill" if relation == "TK" else "kill"
    text = f"{name} {'teamkilled' if relation == 'TK' else 'killed'} {victim[1]}"
    if metres:
        text += f" ({metres:.0f} m)"
    if event["damage"] and event["damage"] != "KINETIC":
        text += f" · {event['damage'].lower()}"
    if killer:
        spot = parsed.killer_at
        event.update(killer=parsed.killer, killer_name=name,
                     killer_at=(spot[0], spot[2]) if spot else None)
    event.update(kind=kind, text=text)
    return event
