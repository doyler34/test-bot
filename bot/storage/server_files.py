"""Settings read from a game server's own serverconfig.json, next to the logs the bot follows.

AMP keeps an instance as <instance>/<a>/<b>/Configs/serverconfig.json with the logs at
<instance>/<a>/<b>/<c>/logs, the same place OYB Control reads it from.
"""
from __future__ import annotations

import json
from pathlib import Path

_cache: dict[str, tuple[float, dict]] = {}


def config_path(log_dir) -> Path | None:
    if not log_dir:
        return None
    logs = Path(log_dir)
    for root in (logs.parent.parent, logs.parent, logs.parent.parent.parent):
        found = root / "Configs" / "serverconfig.json"
        if found.is_file():
            return found
    return None


def server_config(log_dir) -> dict:
    """The parsed serverconfig.json, read again only when it changes; {} when there isn't one."""
    path = config_path(log_dir)
    if path is None:
        return {}
    try:
        changed = path.stat().st_mtime
        cached = _cache.get(str(path))
        if cached and cached[0] == changed:
            return cached[1]
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    found = found if isinstance(found, dict) else {}
    _cache[str(path)] = (changed, found)
    return found


def find(found, key):
    """The first value stored under `key` anywhere in the config."""
    if isinstance(found, dict):
        if key in found:
            return found[key]
        values = found.values()
    elif isinstance(found, list):
        values = found
    else:
        return None
    for value in values:
        hit = find(value, key)
        if hit is not None:
            return hit
    return None


def points_to_win(log_dir) -> int | None:
    """How many control points a side has to hold to start its victory countdown
    (the mission header's m_iControlPointsCap), or None when the server doesn't say."""
    cap = find(server_config(log_dir), "m_iControlPointsCap")
    if isinstance(cap, str) and cap.strip().isdigit():
        cap = int(cap)
    return cap if isinstance(cap, int) and not isinstance(cap, bool) and cap > 0 else None
