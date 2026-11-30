"""Cheat and abuse checks on single console log lines: requests the server refused, kills from mid-air,
admin sign-ins, the Game Master editor and RCON logins. They only alert; nothing here kicks or bans."""

import ipaddress
from collections import Counter

# Older lines than this are still counted but never alerted on, so reading a log again doesn't flood the channel.
ALERT_SECONDS = 900
# Failed admin sign-ins by one name within this long count together.
ADMIN_FAIL_WINDOW = 600


def new_seen() -> dict:
    return {"game": None, "refused": {}, "floating": Counter(), "fails": {}, "sent": set()}


def local(ip) -> bool:
    try:
        return ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return False


def run(seen: dict, events, settings: dict, staff: set, identities_named, trusted, at_now: int):
    """Feeds new log events through the checks. `identities_named(name)` gives every identity known by a
    name, `trusted(ip)` says whether an address is on the panel's trusted list. Returns
    (alerts as [(title, once key, text)], failed RCON logins for the login attack list)."""
    alerts, attempts = [], []

    def alert(title, once, text, at):
        if at_now - at < ALERT_SECONDS and once not in seen["sent"]:
            seen["sent"].add(once)
            alerts.append((title, once, text))

    for e in events:
        if e.get("game") and e["game"] != seen["game"]:
            seen.update(new_seen(), game=e["game"])
        kind, at = e.get("kind"), e.get("at", 0)
        if kind == "refused" and settings["refused_on"]:
            name, tally = e["name"], seen["refused"].setdefault(e["identity"], Counter())
            tally[e["what"]] += 1
            if sum(tally.values()) >= settings["refused_count"]:
                listed = ", ".join(f"{n}× {what}" for what, n in tally.most_common())
                alert("Refused requests", ("refused", e["identity"]),
                      f"**{name}** sent {sum(tally.values())} requests this game that the server refused: {listed}. "
                      f"The normal game doesn't send these, so it's most likely a modded client. Bad lag can cause "
                      f"one or two.", at)
        elif kind == "kill" and e.get("floating") and settings["floating_on"]:
            killer = e.get("killer")
            if not killer or killer == e.get("victim") or e.get("damage") != "KINETIC":
                continue
            seen["floating"][killer] += 1
            count = seen["floating"][killer]
            if count >= settings["floating_kills"]:
                alert("Floating killer", ("floating", killer),
                      f"**{e.get('killer_name') or killer}** has shot {count} players this game with no ground "
                      f"under them (the game logs it on the kill). A helicopter door gunner looks the same; "
                      f"on foot it's a fly hack.", at)
        elif kind == "admin" and settings["admin_on"]:
            name = e["name"]
            if not e["ok"]:
                fails = [t for t in seen["fails"].get(name, []) if at - t < ADMIN_FAIL_WINDOW] + [at]
                seen["fails"][name] = fails
                if len(fails) >= settings["admin_fails"]:
                    alert("Admin password guessing", ("fails", name),
                          f"**{name}** failed to sign in as server admin {len(fails)} times in "
                          f"{ADMIN_FAIL_WINDOW // 60} minutes.", at)
            elif not identities_named(name) & staff:
                alert("Admin sign-in", ("admin", name),
                      f"**{name}** signed in as server admin, and isn't on the staff list. If that's wrong, "
                      f"change the admin password.", at)
        elif kind == "editor" and settings["admin_on"] and e["identity"] not in staff:
            what = "Game Master" if e["mode"] == "EDIT" else "the admin editor"
            alert("Game Master opened", ("editor", e["identity"]),
                  f"**{e['name']}** opened {what} and isn't on the staff list.", at)
        elif kind == "rcon" and settings["admin_on"]:
            if local(e["ip"]) or trusted(e["ip"]):
                continue
            if not e["ok"]:
                attempts.append({"at": at, "ip": e["ip"], "source": "Reforger RCON", "user": ""})
            else:
                alert("RCON login", ("rcon", e["ip"]),
                      f"Someone logged in to RCON from {e['ip']}, which isn't a trusted address. RCON can kick, "
                      f"ban and shut the server down. If it isn't yours, change the RCON password.", at)
    return alerts, attempts
