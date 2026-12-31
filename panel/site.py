"""The public OYB website: who we are, the servers and how to join, and the
Discord invite. It is served only on the domains listed in site_hosts, and
on those domains nothing of the panel is reachable.

The wording is edited in the panel (Website) and kept with the Discord
messages; which servers show, and what game each is, too.
"""
import re

from .amp_cards import instance_in, linked_instance

DISCORD_INVITE = re.compile(r"^https://(discord\.gg|discord\.com/invite)/[\w-]+/?$")
OYB_DISCORD = "https://discord.gg/oyb"
SERVER_KEY = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MOST_SERVERS = 60


def default_site():
    return {"name": "OYB", "tagline": "Old Young Bastards.",
            "about": "Old heads and young guns, same squad. We play hard, play fair, and don't take "
                     "ourselves too seriously.\n"
                     "OYB started as a group of mates who wanted servers run their way. Some of us have been gaming "
                     "since dial-up, some since they could hold a controller. Doesn't matter: turn up, play fair, "
                     "and you're one of us.\n"
                     "Want to see your kills, deaths and the rest? Link your game account in the Discord. Once "
                     "you're connected you're on the leaderboards: a live one for the game you're in, one for past "
                     "games, and a weekly one to settle who's actually the best.\n"
                     "Our admins actually watch the servers. Cheaters get caught and banned from every OYB server "
                     "at once, so the games stay worth playing.",
            "discord": OYB_DISCORD, "servers": {}}


def check_site(raw, server_ids):
    if not isinstance(raw, dict):
        return default_site(), ["That couldn't be read. Try again."]
    text = lambda key, limit: str(raw.get(key, "") or "").replace("\r\n", "\n").strip()[:limit]
    doc = {"name": text("name", 40) or "OYB", "tagline": text("tagline", 200), "about": text("about", 2000),
           "discord": text("discord", 200) or OYB_DISCORD, "servers": {}}
    problems = []
    if doc["discord"] and not DISCORD_INVITE.match(doc["discord"]):
        problems.append("The Discord invite should look like https://discord.gg/abc123.")
        doc["discord"] = ""
    servers = raw.get("servers") if isinstance(raw.get("servers"), dict) else {}
    saved = [key for key in servers if isinstance(key, str) and SERVER_KEY.match(key)]
    for server_id in list(dict.fromkeys([*server_ids, *saved]))[:MOST_SERVERS]:
        doc["servers"][server_id] = check_server(servers.get(server_id))
    return doc, problems


def check_server(given=None):
    """One server's settings on the site. `follows` is the AMP instance it shows."""
    given = given if isinstance(given, dict) else {}
    return {"show": bool(given.get("show", True)),
            "name": re.sub(r"\s+", " ", str(given.get("name", "") or "")).strip()[:60],
            "game": str(given.get("game", "") or "").strip()[:60] or "Arma Reforger",
            "join": str(given.get("join", "") or "").strip()[:200],
            "follows": str(given.get("follows", "") or "").strip()[:100]}


def entries(doc, servers):
    """[(key, settings, server or None)]: the site's saved servers with the panel server each one
    follows, then any the panel has that the site doesn't know yet, such as a new AMP instance.
    A saved server whose instance is gone has None until it's linked to another."""
    by_id = {s.id: s for s in servers}
    by_instance = {linked_instance(s): s for s in servers if linked_instance(s)}
    claimed = {look["follows"] for look in doc["servers"].values() if look["follows"]}
    found, used = [], set()
    for key, look in doc["servers"].items():
        if look["follows"]:
            server = by_instance.get(look["follows"])
        else:
            server = by_id.get(key)
            if server and linked_instance(server) in claimed:
                server = None
        if server and server.id in used:
            server = None
        if server:
            used.add(server.id)
        found.append((key, look, server))
    keys = set(doc["servers"])
    for server in servers:
        if server.id not in used:
            key, n = server.id, 2
            while key in keys:
                key, n = f"{server.id}-{n}", n + 1
            keys.add(key)
            found.append((key, check_server(), server))
    return found


def bots_record(server, reported):
    """What the bot reports about a panel server: the one reading the same AMP instance's logs, else the same ID."""
    mine = linked_instance(server)
    for record in reported:
        if mine and instance_in(record.get("log_dir")) == mine:
            return record
    for record in reported:
        if record.get("id") == server.id and not (mine and instance_in(record.get("log_dir"))):
            return record
    return {}


def is_site_host(host, hosts):
    host = (host or "").split(":")[0].lower().rstrip(".")
    return any(host in (h, "www." + h) for h in hosts)


def plain(text):
    """The bot's server settings are Discord markdown; the site shows them plain."""
    return re.sub(r"[*_`]", "", text or "").strip()


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")


FACT = re.compile(r"^([A-Za-z][A-Za-z ]{1,24}):\s*(.+)$")


def facts(settings):
    """The "Key: value" lines of a server's settings card, lower-cased by key. Lines with no
    key, such as the bot's own note that settings haven't been supplied, never reach visitors."""
    found = {}
    for line in str(settings or "").splitlines():
        match = FACT.match(plain(line))
        if match and match.group(2).strip():
            found.setdefault(match.group(1).strip().lower(), match.group(2).strip())
    return found


def rules(text):
    """The bot's rules card as plain lines for the site: no Discord markdown, no bullet marks."""
    lines = []
    for line in (text or "").splitlines():
        line = re.sub(r"^\s*(?:[•\-*>]+|\d+[.)])\s*", "", plain(line))
        if line:
            lines.append(line)
    return lines


def view(doc, servers, states, bridge, live=None):
    """What the site shows: every shown server, the busiest first. No player names or
    anything else from the panel: just who's online, how many are playing, what the server
    is running and the join address it lists. `live` is what the servers last reported, and
    `watched` gives the panel's own ID for each server shown."""
    reported = bridge.get("servers", [])
    live = live or {}
    shown, online, playing, watched = [], 0, 0, {}
    for key, look, config in entries(doc, servers):
        if not look["show"] or config is None:
            continue
        state = states.get(config.id)
        up = bool(state and state.online)
        count = len(state.players) if up else 0
        online += up
        playing += count
        record = bots_record(config, reported)
        # the bot's own ID where it has one: the recorded kills and games are kept under it
        public_id = record.get("id") or key
        if public_id in watched:
            public_id = key
        watched[public_id] = config.id
        name = look["name"] or record.get("label") or config.name
        card = facts(record.get("settings", ""))
        mine = live.get(config.id) or {}
        shown.append({
            "id": public_id, "name": name, "online": up, "players": count, "game": look["game"],
            "slots": mine.get("slots") or None,
            "map": (mine.get("map") or card.get("map", "")) if up else card.get("map", ""),
            "mode": card.get("mode") or card.get("game mode", ""), "setup": card.get("setup", ""),
            "version": mine.get("version", "") if up else "", "join": look["join"],
            "address": mine.get("address", "")})
    shown.sort(key=lambda s: (not s["online"], -s["players"], s["name"].lower()))
    seen = set()
    for s in shown:
        s["slug"] = slugify(s["name"]) or slugify(s["id"])
        if s["slug"] in seen:
            s["slug"] += "-" + slugify(s["id"])
        seen.add(s["slug"])
    known = [s["slots"] for s in shown if s["slots"]]
    health = ("unknown" if not shown else "healthy" if online == len(shown) else "partial" if online else "down")
    return {"servers": shown, "online": online, "playing": playing, "count": len(shown),
            "slots": sum(known) if known else None, "slots_all_known": len(known) == len(shown) and bool(shown),
            "health": health, "watched": watched}


def status(view_data):
    return {"online": view_data["online"], "playing": view_data["playing"],
            "servers": [{"id": s["id"], "online": s["online"], "players": s["players"], "slots": s["slots"]}
                        for s in view_data["servers"]]}
