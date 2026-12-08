"""How a vanilla Reforger console.log reads: one set of rules for the bot and
the panel, so both see the same games, players and kills.

Kills and side picks have their own parser in combat_parser; everything else
both of them read from the log is here.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

# "14:03:22.517 ..." at the start of every timed line.
CLOCK = re.compile(r"^(\d{2}):(\d{2}):(\d{2})\.(\d{3})")
CLOCK_TEXT = re.compile(r"^(\d{2}:\d{2}:\d{2}\.\d{3})")
# One folder per server run: logs_2026-12-08_14-03-22.
FOLDER = re.compile(r"^logs_(\d{4})-(\d{2})-(\d{2})[_-](\d{2})[-_](\d{2})[-_](\d{2})$")

GAME_START = re.compile(r"^(\d{2}:\d{2}:\d{2}\.\d{3})\s+SCRIPT\s+:\s+SCR_BaseGameMode::OnGameStateChanged\s+=\s+GAME")
GAME_END = re.compile(r"^(\d{2}:\d{2}:\d{2}\.\d{3})\s+SCRIPT\s+:\s+SCR_BaseGameMode::OnGameStateChanged\s+=\s+POSTGAME")
# The server's heartbeat: "FPS: 59.9, frame time ..., Mem: ... kB, ... Player: 41, ..."
FPS = re.compile(r"\bFPS:\s*([0-9]+(?:\.[0-9]+)?)")
PLAYERS = re.compile(r"FPS:.*?\bPlayer:\s*(\d+)")

# "### Updating player: PlayerId=3, Name=Rook, rplIdentity=0x00000025, IdentityId=5dd8..."
UPDATING_PLAYER = re.compile(r"### Updating player: PlayerId=\d+, Name=(.*?), rplIdentity=(0x[0-9a-fA-F]+), "
                             r"IdentityId=([0-9a-fA-F-]{36})")
# "Authenticated player: rplIdentity=0x00000025 identityId=5dd8...": which account a connection is.
AUTHENTICATED = re.compile(r"Authenticated player: rplIdentity=(0x[0-9a-fA-F]+) identityId=([0-9a-fA-F-]{36})")
LEFT = re.compile(r"ServerImpl event: disconnected \(identity=(0x[0-9a-fA-F]+)")
DISCONNECT_REASON = re.compile(r"ServerImpl event: disconnected \(.*?\).*?reason=(\d+)")

# BattlEye's side of a connection: the IP, the BE GUID, and a Steam ID for PC players on Steam
# (console players get "[u8; 64]" instead).
BE_CONNECTED = re.compile(r"BattlEye Server: 'Player #\d+ (.+) \((.+):\d+\) connected'")
BE_DISCONNECTED = re.compile(r"BattlEye Server: 'Player #\d+ (.+) disconnected'")
BE_GUID = re.compile(r"BattlEye Server: 'Player #\d+ (.+) - BE GUID: ([0-9a-fA-F]{32})'")
BE_PLATFORM = re.compile(r"BattlEye Server: Setting GUID for player identity=(0x[0-9a-fA-F]+), GUID=(\S+)")
STEAM_ID = re.compile(r"7656119\d{10}")


def folder_date(name: str) -> str | None:
    """The day a log folder was started, as YYYY-MM-DD."""
    match = FOLDER.fullmatch(name)
    return f"{match[1]}-{match[2]}-{match[3]}" if match else None


def folder_start(folder: Path | str) -> float | None:
    """When a log folder was started, in the box's local time."""
    match = FOLDER.fullmatch(Path(folder).name)
    if not match:
        return None
    return time.mktime(tuple(int(x) for x in match.groups()) + (0, 0, -1))


def players_online(line: str) -> int | None:
    match = PLAYERS.search(line)
    return int(match[1]) if match else None


def heartbeat(line: str) -> int | None:
    """The player count on a timed heartbeat line, or None if it isn't one."""
    return players_online(line) if CLOCK.match(line) else None
