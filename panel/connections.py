"""Who connected from where, and the live feed, read from the console logs.

BattlEye logs the IP when a player connects; the game logs their identity a
moment later under the same name. Pairing the two gives identity, name and IP
for every connection, which is what finds alt accounts sharing an address.
Joins, leaves, kills and side picks along the way make up the live feed.
"""

import re
import time
from pathlib import Path

from bot.tracking.combat_parser import HEADER as KILL, JOINED as SIDE, PERSON, damage_type, distance

STAMP = re.compile(r"^(\d{2}):(\d{2}):(\d{2})")
FOLDER = re.compile(r"logs_(\d{4})-(\d{2})-(\d{2})_(\d{2})-(\d{2})-(\d{2})$")
CONNECT = re.compile(r"BattlEye Server: 'Player #\d+ (.+) \((.+):\d+\) connected'")
LEAVE = re.compile(r"BattlEye Server: 'Player #\d+ (.+) disconnected'")
# "Authenticated player: rplIdentity=0x00000025 identityId=5dd8...": which account a connection is.
AUTH = re.compile(r"Authenticated player: rplIdentity=(0x[0-9a-fA-F]+) identityId=([0-9a-fA-F-]{36})")
# "Setting GUID for player identity=0x00000025, GUID=76561199889955833": a Steam ID for a PC
# player on Steam; console players get "[u8; 64]" instead.
PLATFORM = re.compile(r"BattlEye Server: Setting GUID for player identity=(0x[0-9a-fA-F]+), GUID=(\S+)")
STEAM_ID = re.compile(r"7656119\d{10}")
GUID = re.compile(r"BattlEye Server: 'Player #\d+ (.+) - BE GUID: ([0-9a-fA-F]{32})'")
IDENTITY = re.compile(r"### Updating player: PlayerId=\d+, Name=(.*?), rplIdentity=0x[0-9a-fA-F]+, "
                      r"IdentityId=([0-9a-fA-F-]{36})")
FPS = re.compile(r"\bFPS:\s*([0-9]+(?:\.[0-9]+)?)")
DISCONNECT = re.compile(r"ServerImpl event: disconnected \(.*?\).*?reason=(\d+)")
ZONE = re.compile(r"to the '(\w+)' hit zone")
VICTIM_AT = re.compile(r" at <(-?[\d.]+), -?[\d.]+, (-?[\d.]+)> was killed by ")
KILLER_AT = re.compile(r"who was at that time at <(-?[\d.]+), -?[\d.]+, (-?[\d.]+)>")
# A script exception's reason and class sit on untimestamped lines under it.
VM_ERROR = re.compile(r"SCRIPT\s*\(E\): Virtual Machine Exception")
VM_CLASS = re.compile(r"^Class:\s*'(\w+)'")
SCRIPT_ERROR = re.compile(r"SCRIPT\s*\(E\).*(NULL pointer|INSTIGATOR_OTHER)")
# The game's own lines for a vote to kick: who started it against whom, then whether it passed.
VOTE_START = re.compile(r"VOTING SYSTEM - Player '(.*)' \(with player id = \d+\) started a vote to kick player "
                        r"'(.*)' \(with player id = \d+\)")
GAME_OVER = "SCR_BaseGameMode::OnGameStateChanged = POSTGAME"
VOTE_END = re.compile(r"VOTING SYSTEM - Vote to kick player '(.*)' \(with player id = \d+\) (failed|succeeded)")
PENDING_SECONDS = 600
# Requests the server turned down that the normal game never sends: the arsenal checks and squad leader checks.
# Selling an item the arsenal doesn't refund is left out, since modded items cause it on their own.
REFUSED = re.compile(r"\.(?:RpcAsk|RPC_Ask)\w+: Player (.*?) \(playerID = \d+ \| UUID = ([0-9a-fA-F-]{36})\) "
                     r"tried to (.*)")
REFUSED_WHAT = (("buy an item to a storage container which belongs to a different character",
                 "buying into another player's kit"),
                ("buy an item to a storage container which is over", "buying into a container too far away"),
                ("buy an item from the arsenal which is over", "buying from an arsenal too far away"),
                ("buy an item which is not avialable", "buying an item that arsenal doesn't have"),
                ("sell an item which is in the inventory of a different character", "selling another player's item"),
                ("sell an item which is over", "selling an item too far away"),
                ("sell an item in the arsenal which", "selling to an arsenal too far away"),
                ("remove group", "deleting a squad they don't lead"),
                ("while not being", "changing a squad they don't lead"))
ADMIN_SIGN_IN = re.compile(r"NETWORK\s*(?:\(W\))?\s*: Player '(.*)' (signed in|FAILED to sign in) as server admin\.")
EDITOR = re.compile(r"INFO: Editor (EDIT|ADMIN): Player (.*?) \(playerID = \d+ \| UUID = ([0-9a-fA-F-]{36})\) "
                    r"opened the editor")
RCON_DENIED = re.compile(r"\[RCON\] (\d{1,3}(?:\.\d{1,3}){3}):\d+ Authorization DENIED")
RCON_OK = re.compile(r"\[RCON\] (\d{1,3}(?:\.\d{1,3}){3}):\d+ Authorized as Client")


def folder_start(folder: Path) -> float | None:
    match = FOLDER.search(folder.name)
    if not match:
        return None
    return time.mktime(tuple(int(x) for x in match.groups()) + (0, 0, -1))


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
            return kill_event(match[2], match[3], at)
        elif "tried to" in line and (match := REFUSED.search(line)):
            what = next((label for start, label in REFUSED_WHAT if match[3].startswith(start) or start in match[3]), None)
            if not what:
                return None
            return {"kind": "refused", "at": at, "name": match[1], "identity": match[2].lower(), "what": what}
        elif "server admin" in line and (match := ADMIN_SIGN_IN.search(line)):
            return {"kind": "admin", "at": at, "name": match[1], "ok": match[2] == "signed in"}
        elif "opened the editor" in line and (match := EDITOR.search(line)):
            return {"kind": "editor", "at": at, "mode": match[1], "name": match[2], "identity": match[3].lower()}
        elif "[RCON]" in line and (match := RCON_DENIED.search(line) or RCON_OK.search(line)):
            return {"kind": "rcon", "at": at, "ip": match[1], "ok": "Authorized as" in line}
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
        elif GAME_OVER in line:
            return {"kind": "gameover", "at": at}
        elif match := FPS.search(line):
            return {"kind": "fps", "at": at, "fps": float(match[1])}
        elif match := DISCONNECT.search(line):
            return {"kind": "disconnect", "at": at, "reason": int(match[1])}
        elif match := GUID.search(line):
            if match[1] in pending:
                pending[match[1]]["guid"] = match[2].lower()
        elif match := IDENTITY.search(line):
            name, identity = match[1], match[2].lower()
            seen = pending.pop(name, None)
            if seen and at - seen["at"] > PENDING_SECONDS:
                seen = None
            return {"kind": "identity", "identity": identity, "name": name, "at": at,
                    "ip": seen["ip"] if seen else "", "guid": seen["guid"] if seen else ""}
        return None


def kill_event(relation, body, at):
    victim = PERSON.match(body)
    if not victim:
        return None
    parts = body.split(" was killed by ", 1)
    metres, zone, where = distance(body), ZONE.search(body), VICTIM_AT.search(body)
    event = {"at": at, "ip": "", "relation": relation, "victim": victim[2].lower(), "victim_name": victim[1],
             "distance": metres,
             "damage": damage_type(body), "zone": zone[1] if zone else None,
             "victim_at": (float(where[1]), float(where[2])) if where else None,
             "killer": None, "killer_name": None, "killer_at": None, "by_ai": False,
             "floating": "No surface found" in body}
    if len(parts) == 1:
        event.update(kind="kill", text=f"{victim[1]} killed themselves", killer=event["victim"], killer_name=victim[1])
        return event
    killer = PERSON.match(parts[1])
    event["by_ai"] = not killer and re.match(r"AI(\s|$)", parts[1]) is not None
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
        spot = KILLER_AT.search(parts[1])
        event.update(killer=killer[2].lower(), killer_name=name,
                     killer_at=(float(spot[1]), float(spot[2])) if spot else None)
    event.update(kind=kind, text=text)
    return event
