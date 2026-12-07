"""Set up a test copy of the panel beside the real one.

Run from the test copy's folder, with the path of the real panel and, if Caddy
puts it behind a domain, that domain:
    /root/oyb-panel/.venv/bin/python dev/test_copy.py /root/oyb-panel test.oybgaming.com

It writes panel.local.json here from the real one (own port, test_copy on, no Discord
webhook or BattleMetrics token) and takes a copy of the real database, so the test
copy has every account, player and ban but never writes to the real panel's data.
"""
import json
import os
import sqlite3
import sys
from pathlib import Path

PORT = 8095
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main(live, domain=""):
    live = Path(live).resolve()
    here = Path.cwd().resolve()
    taken = json.loads((live / "panel.local.json").read_text(encoding="utf-8")).get("port")
    if taken == PORT:
        sys.exit(f"The real panel already uses port {PORT}; change PORT in this script.")
    if here == live:
        sys.exit("Run this from the test copy's folder, not the real panel's.")
    raw = json.loads((live / "panel.local.json").read_text(encoding="utf-8"))

    os.chdir(live)
    from panel.config import bot_log_dirs
    found = bot_log_dirs()
    os.chdir(here)
    for server in raw.get("servers", []):
        if not server.get("log_dir") and found.get(str(server.get("id"))):
            server["log_dir"] = found[str(server["id"])]
    if raw.get("oyb_data") and not Path(raw["oyb_data"]).is_absolute():
        raw["oyb_data"] = str(live / raw["oyb_data"])

    source = Path(raw.get("database") or "data/panel.sqlite3")
    source = source if source.is_absolute() else live / source
    target = here / "data" / "panel.sqlite3"
    target.parent.mkdir(exist_ok=True)
    target.unlink(missing_ok=True)
    with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as real, sqlite3.connect(target) as copy:
        real.backup(copy)
    copy = sqlite3.connect(target)
    copy.execute("DELETE FROM sessions")
    copy.commit()
    copy.close()

    raw.update(listen="127.0.0.1" if domain else "0.0.0.0", port=PORT, cookie_secure=bool(domain),
               database=str(target), test_copy=True, discord_webhook="", battlemetrics_token="", site_hosts=[])
    config = here / "panel.local.json"
    config.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    config.chmod(0o600)
    print(f"Test copy ready: {len(raw.get('servers', []))} servers, database copied from {source}.")
    print(f"Start it with: {sys.executable} -m panel --config {config} serve")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/root/oyb-panel", sys.argv[2] if len(sys.argv) > 2 else "")
