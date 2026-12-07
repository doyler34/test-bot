"""The Watch inbox: staff alerts, incidents and unusual numbers gathered into one card per player."""
import re

BOLD = re.compile(r"\*\*(.+?)\*\*")
LABELS = ("Joined shortly before: ", "Getting kills close by at the time: ")


def named_in(text):
    """The players an incident points at: who joined just before it and who was getting kills close by.
    Everyone else who happened to be on stays in the incident's own list, not on their card."""
    text, found = text or "", set()
    for label in LABELS:
        at = text.find(label)
        if at < 0:
            continue
        part = text[at + len(label):]
        stops = [part.find(other) for other in LABELS if part.find(other) >= 0]
        part = part[:min(stops)] if stops else part
        found |= {n.strip() for n in part.strip().rstrip(".").split(", ") if n.strip()}
    return found


def alert_kind(title, groups):
    for key, _, prefixes in groups:
        if prefixes and title.startswith(prefixes):
            return key
    return "other"


def build(alerts, incidents, unusual, resolve, groups, server_names, labels):
    """alerts and incidents newest first. resolve(name) gives an identity or None.
    Returns (cases, loose): cases keyed by player, loose for alerts that name nobody we know."""
    cases, loose = {}, []

    def case(identity, name):
        c = cases.get(identity)
        if c is None:
            c = cases[identity] = {"identity": identity, "name": name, "flags": [], "kinds": {}, "latest": 0, "aim": None}
        return c

    def add(c, kind, at, title, text, server, quiet=False):
        c["flags"].append({"kind": kind, "label": labels.get(kind, kind), "at": at, "title": title, "text": text,
                           "server": server, "quiet": quiet})
        c["kinds"][kind] = c["kinds"].get(kind, 0) + 1
        c["latest"] = max(c["latest"], at or 0)

    for a in alerts:
        title, server = a["title"], server_names.get(a["server"], "")
        if server and title.endswith(f" on {server}"):
            title = title[:-len(f" on {server}")]
        kind = alert_kind(a["title"], groups)
        text = a["text"].replace("**", "")
        found = BOLD.search(a["text"])
        identity = resolve(found.group(1)) if found else None
        quiet = bool(dict(a).get("quiet"))
        if identity:
            add(case(identity, found.group(1)), kind, a["at"], title, text, server, quiet)
        else:
            loose.append({"kind": kind, "label": labels.get(kind, kind), "at": a["at"], "title": title, "text": text,
                          "server": server, "quiet": quiet})

    for i in incidents:
        named = named_in(i["text"])
        for p in i["players"]:
            if p["name"] not in named:
                continue
            add(case(p["identity"], p["name"]), "incidents", i["at"], "On at an incident", i["text"],
                server_names.get(i["server"]) or i["server"])

    for u in unusual:
        if not u["stands_out"]:
            continue
        c = case(u["identity"], u["name"])
        c["aim"] = u
        c["kinds"]["aim"] = 1
    return list(cases.values()), loose
