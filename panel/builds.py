"""What players put down with the build menu this game, from the newest autosave: who built what, where and when."""
import re
from collections import Counter

SIDES = ("US", "USSR", "FIA")
# A piece this close to a base HQ counts as built at that base.
BASE_REACH = 300
DROP = {"S", "M", "L", "Conflict", "painted", "Empty", *SIDES}
WORDS = {"Barbed Tape": "Barbed wire", "Knife Rest": "knife rest", "Czech Hedgehog": "Czech hedgehog"}


def side(name):
    parts = name.split("_")
    return next((s for s in SIDES if s in parts), "")


def pretty(name):
    """E_SandbagWallSolidBurlap_S_USSR_01 -> Sandbag wall solid burlap."""
    parts = [p for p in name.split("_") if p and p != "E" and p not in DROP and not p.isdigit()]
    if not parts:
        return name
    text = " ".join(re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", p) for p in parts)
    for old, new in WORDS.items():
        text = text.replace(old, new)
    words = text.split()
    return " ".join([words[0]] + [w if w.isupper() and len(w) > 1 else w.lower() for w in words[1:]])


def where(piece, bases):
    near, best = "", BASE_REACH ** 2
    for b in bases:
        if b.get("x") is None or not b.get("name"):
            continue
        d = (b["x"] - piece["x"]) ** 2 + (b["z"] - piece["z"]) ** 2
        if d <= best:
            near, best = b["name"], d
    return near


def summary(state, name_of, show=""):
    """Everything the Builds page shows, from save_state(): totals, the newest pieces, each base and each builder.
    `show` limits it to one side."""
    bases = list(state.get("base", {}).values())
    pieces = []
    for key, b in state.get("build", {}).items():
        if b.get("kind") != "structure" or b.get("x") is None:
            continue
        piece = {"id": key, "name": pretty(b["name"]), "side": side(b["name"]), "author": b["author"],
                 "at": b.get("at"), "done": b.get("progress") is None or b["progress"] >= 1,
                 "progress": b.get("progress"), "base": where(b, bases)}
        pieces.append(piece)
    sides = Counter(p["side"] for p in pieces)
    if show:
        pieces = [p for p in pieces if p["side"] == show]
    names = {a: name_of(a) for a in {p["author"] for p in pieces}}
    for p in pieces:
        p["who"] = names[p["author"]]
    by_base, by_player = {}, {}
    for p in pieces:
        base = by_base.setdefault(p["base"], {"name": p["base"] or "Out in the field", "count": 0, "kinds": Counter(),
                                              "builders": Counter(), "sides": Counter(), "latest": 0})
        base["count"] += 1
        base["kinds"][p["name"]] += 1
        base["builders"][p["who"]] += 1
        base["sides"][p["side"]] += 1
        base["latest"] = max(base["latest"], p["at"] or 0)
        who = by_player.setdefault(p["author"], {"identity": p["author"], "name": p["who"], "count": 0,
                                                 "kinds": Counter(), "bases": Counter(), "side": Counter(), "latest": 0})
        who["count"] += 1
        who["kinds"][p["name"]] += 1
        who["bases"][p["base"] or "the field"] += 1
        who["side"][p["side"]] += 1
        who["latest"] = max(who["latest"], p["at"] or 0)
    for who in by_player.values():
        who["side"] = who["side"].most_common(1)[0][0]
    return {"pieces": len(pieces), "building": sum(not p["done"] for p in pieces), "sides": sides,
            "latest": sorted(pieces, key=lambda p: -(p["at"] or 0))[:40],
            "bases": sorted(by_base.values(), key=lambda b: (b["name"] == "Out in the field", -b["count"])),
            "builders": sorted(by_player.values(), key=lambda w: -w["count"])}
