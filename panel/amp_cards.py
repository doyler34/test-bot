"""Keeps the panel's servers (the home page cards) in step with AMP.

A Reforger instance created in AMP gets a server of its own: RCON, logs and the join
address come from the instance's serverconfig.json, so nothing has to be typed into
panel.local.json. A server whose AMP instance is gone is dropped. panel.local.json is
never changed; a server it lists and AMP no longer has just isn't shown.
"""
import json
import re
from pathlib import Path

from .config import ServerConfig

SERVERCONFIG = "*/*/Configs/serverconfig.json"


def linked_instance(config: ServerConfig) -> str:
    """The AMP instance a server belongs to: amp_instance, or the instances/<name>/ folder its logs are in."""
    return getattr(config, "amp_instance", "") or instance_in(getattr(config, "log_dir", ""))


def instance_in(log_dir) -> str:
    parts = [p for p in str(log_dir or "").split("/") if p]
    if "instances" in parts and parts.index("instances") + 1 < len(parts):
        return parts[parts.index("instances") + 1]
    return ""


def server_id(name: str, taken) -> str:
    base = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-") or "server"
    found, n = base, 2
    while found in taken:
        found, n = f"{base}-{n}", n + 1
    return found


def config_from_instance(root: Path, name: str, friendly: str, taken) -> ServerConfig | None:
    """A server for one AMP Reforger instance, or None until it has a serverconfig.json
    (AMP writes it the first time the server starts)."""
    hits = sorted((Path(root) / name).glob(SERVERCONFIG))
    if not hits:
        return None
    try:
        found = json.loads(hits[0].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rcon = found.get("rcon") if isinstance(found.get("rcon"), dict) else {}
    a2s = found.get("a2s") if isinstance(found.get("a2s"), dict) else {}
    logs = sorted((Path(root) / name).glob("*/*/*/logs"))
    log_dir = logs[0] if logs else hits[0].parent.parent / "AReforgerMaster" / "logs"
    port = rcon.get("port")
    query_port = a2s.get("port")
    return ServerConfig(
        id=server_id(name, taken),
        name=str(friendly or name),
        rcon_port=port if isinstance(port, int) else 0,
        rcon_password=str(rcon.get("password") or ""),
        log_dir=str(log_dir).replace("\\", "/"),
        amp_instance=name,
        query_host="127.0.0.1" if isinstance(query_port, int) and query_port > 0 else "",
        query_port=query_port if isinstance(query_port, int) else 0,
    )


def plan(states: dict, instances: dict, root: Path):
    """(servers to add, server ids to drop) so the panel matches AMP's instance list.
    instances: {instance name: AMP's instance record}, as Amp.instances() returns."""
    linked = {}
    for sid, state in states.items():
        name = linked_instance(state.config)
        if name:
            linked[name] = sid
    drop = []
    for sid, state in states.items():
        name = linked_instance(state.config)
        if name and name not in instances:
            drop.append(sid)
        elif not name and not state.config.service:
            drop.append(sid)            # tied to no AMP instance and no systemd service: nothing to show
    taken = set(states) - set(drop)
    add = []
    for name, inst in sorted(instances.items()):
        if name in linked:
            continue
        config = config_from_instance(root, name, inst.get("FriendlyName") or name, taken)
        if config:
            taken.add(config.id)
            add.append(config)
    return add, drop
