"""Exploit checks that compare one autosave with the one before it.

Each check gives staff alerts as (title, once, text): `once` is what it's about (a player, a storage, a base),
so the same thing is reported once a game. run() adds where each one goes: "now" to Discord straight away,
"repeat" to Discord only the second time that player is caught in a game, "panel" to the panel only.
They only alert; nothing here kicks or bans."""
from math import hypot

# A friendly player this close to a structure when it went is "near" it.
GRIEF_REACH = 75
# A new structure this close to one that went is the same one rebuilt or swapped, not griefing.
REPLACED = 5
# A wreck this close to its own side's main base counts as wrecked at home.
HOME_REACH = 300
# A mine this close to a base HQ is inside the base, where its own side walks; further out it may be defending it.
MINE_REACH = 75
# Two supply changes this close in size look like the same supplies moving.
SAME_AMOUNT = 0.15
# Where the ground height isn't known: this far below the sea, swimming can't put anyone.
UNDER_MAP = -15
MINE_SIDES = (("PMN", "USSR"), ("TM62", "USSR"), ("M14", "US"), ("M15", "US"))
# This many players caught by the same check between the same two autosaves is something they did together:
# a helicopter or truck ride, a base capture. Not a cheat, so it stays in the panel as one line.
GROUP = 3
# XP limits are per this many seconds between autosaves, so a long gap doesn't flag normal play.
XP_PER = 600
# Vehicles taken out are counted within this long; over a whole long game anyone gets through plenty.
SPAWN_WINDOW = 3600
# Faster than this between two autosaves (metres a second) nothing in the game moves: a helicopter
# flat out is about 70.
TELEPORT_SPEED = 80
# On foot this far under the ground is under the map; a little below allows for slopes between height points.
UNDER_GROUND = 3


def mine_side(name):
    return next((side for start, side in MINE_SIDES if name.startswith(start)), "")


def far(a, b):
    return hypot(a["x"] - b["x"], a["z"] - b["z"])


def placed(thing):
    return thing.get("x") is not None


def nearest_base(bases, thing, reach):
    near = [b for b in bases if placed(b) and far(b, thing) <= reach]
    return min(near, key=lambda b: far(b, thing)) if near else None


def where(storage, bases):
    if not placed(storage):
        return "a map depot (the save doesn't say where)"
    base = nearest_base(bases, storage, HOME_REACH)
    if base and base.get("name"):
        return f"a storage at {base['name']}"
    return f"a storage at {storage['x']:.0f}, {storage['z']:.0f}"


def minutes(seconds):
    return f"{max(round(seconds / 60), 1)} minute{'' if round(seconds / 60) == 1 else 's'}"


def xp_farming(before, after, gap, kills, s, name):
    for identity, p in after.get("player", {}).items():
        old = before.get("player", {}).get(identity)
        if not old or p.get("xp") is None or old.get("xp") is None:
            continue
        gain = p["xp"] - old["xp"]
        if gain >= s["xp_gain"] * max(1, gap / XP_PER) and not kills.get(identity):
            yield ("XP farming", ("xp", identity),
                   f"**{name(identity)}** gained {gain} game XP in {minutes(gap)} between two autosaves without a "
                   f"kill (from {old['xp']} to {p['xp']}).")


def supplies(before, after, gap, s):
    old, new = before.get("storage", {}), after.get("storage", {})
    both = old.keys() & new.keys()
    changes = {k: new[k]["supplies"] - old[k]["supplies"] for k in both}
    # Only storages in both saves count: one at its starting amount is left out of the save, so one that
    # reappears hasn't jumped from nothing.
    rise = sum(changes.values())
    cargo_same = before.get("cargo", {}) == after.get("cargo", {})
    bases = list(after.get("base", {}).values())
    for key, gain in sorted(changes.items(), key=lambda kv: -kv[1]):
        if gain < s["supply_gain"]:
            break
        here = where({**new[key], "id": key}, bases)
        if rise >= s["supply_gain"]:
            yield ("Supply jump", ("supply", key),
                   f"{here.capitalize()} gained {gain} supplies in {minutes(gap)} between two autosaves, and the "
                   f"supplies on the map went up by {rise} overall, so they didn't come from anywhere else. "
                   "That's more than a base makes on its own.")
            continue
        source = next((k for k, change in changes.items() if k != key and change < 0
                       and abs(-change - gain) <= gain * SAME_AMOUNT), None)
        if source and cargo_same:
            yield ("Supply transfer", ("supply", key),
                   f"{here.capitalize()} gained {gain} supplies while {where({**new[source], 'id': source}, bases)} "
                   f"lost {-changes[source]} in {minutes(gap)} between two autosaves, and no truck's load changed.")


def build_name(name):
    """'E_SandbagWallSolidBurlap_S_USSR_01' -> 'SandbagWallSolidBurlap'."""
    name = name[2:] if name.startswith("E_") else name
    return name.split("_S_")[0] or "a structure"


def griefing(before, after, s, name):
    """Finished structures built by their own side that are gone, with a teammate other than the builder
    nearby: one alert for the lot. Left out, because the game does these by itself or the owner did:
    a structure only placed and never finished (the game clears it), one swapped for a new one in the
    same spot, one with an enemy nearby (blown up), one whose builder was there (taken down by its owner),
    and one at a base that changed hands. A teammate who was building there himself is rearranging the
    base, not griefing it."""
    old, new = before.get("build", {}), after.get("build", {})
    appeared = [b for k, b in new.items() if b.get("kind") == "structure" and k not in old and placed(b)]
    gone = [b for k, b in old.items()
            if b.get("kind") == "structure" and k not in new and placed(b) and (b.get("progress") or 0) >= 1
            and not any(far(a, b) <= REPLACED for a in appeared)]
    if not gone:
        return
    people = {}
    for snap in (before, after):
        for identity, p in snap.get("player", {}).items():
            if placed(p) and not p.get("dead"):
                people.setdefault(identity, []).append(p)
    sides = {i: p.get("faction") for snap in (after, before) for i, p in snap.get("player", {}).items()}
    taken = [b for k, b in before.get("base", {}).items() if placed(b)
             and (after.get("base", {}).get(k) or {}).get("faction", b.get("faction")) != b.get("faction")]

    def near(identity, b, reach=GRIEF_REACH):
        return any(far(p, b) <= reach for p in people.get(identity, ()))

    hit, suspects = [], set()
    for b in gone:
        side = sides.get(b["author"])
        if not side or near(b["author"], b) or any(far(base, b) <= HOME_REACH for base in taken):
            continue
        if any(sides.get(i) and sides.get(i) != side and near(i, b, GRIEF_REACH * 2) for i in people):
            continue
        here = {i for i in people if i != b["author"] and sides.get(i) == side and near(i, b)
                and not any(a.get("author") == i and far(a, b) <= GRIEF_REACH for a in appeared)}
        if here:
            hit.append(b)
            suspects |= here
    if len(hit) >= s["grief_count"]:
        listed = ", ".join(f"{build_name(b['name'])} by {name(b['author'])}" for b in hit[:8])
        more = f" and {len(hit) - 8} more" if len(hit) > 8 else ""
        who = ", ".join(f"**{name(i)}**" for i in sorted(suspects, key=name)[:10])
        yield ("Base griefing", ("grief", min(b["author"] + str(b["x"]) for b in hit)),
               f"{len(hit)} finished structures built by their own side went between two autosaves, with no enemy "
               f"near and the builder away: {listed}{more}. Their own side nearby: {who}. "
               "The game doesn't log who takes structures down, so check with them.")


def vehicles(before, after, s, name, game_vehicles, roadkills, home_wrecks):
    for identity, count in roadkills.items():
        if count >= s["vehicle_roadkills"]:
            yield ("Vehicle griefing", ("roadkill", identity),
                   f"**{name(identity)}** has run over {count} teammates with a vehicle this game.")
    for identity, ids in game_vehicles.items():
        times = sorted(ids.values()) if isinstance(ids, dict) else []
        busiest = max((sum(1 for t in times if start <= t < start + SPAWN_WINDOW) for start in times), default=0)
        if busiest >= s["vehicle_spawns"]:
            yield ("Vehicle griefing", ("spawns", identity),
                   f"**{name(identity)}** took {busiest} vehicles out within an hour ({len(times)} this game).")
    homes = [b for b in after.get("base", {}).values() if b.get("hq") and placed(b)]
    for key, v in after.get("build", {}).items():
        old = before.get("build", {}).get(key)
        if v.get("kind") != "vehicle" or not v.get("wreck") or (old and old.get("wreck")) or not placed(v):
            continue
        home = nearest_base(homes, v, HOME_REACH)
        if home and home.get("faction") and home["faction"] == v.get("faction"):
            home_wrecks.append((v["name"], v["author"]))
    if len(home_wrecks) >= s["vehicle_wrecks"]:
        listed = ", ".join(f"{n or 'a vehicle'} (taken out by {name(a)})" for n, a in home_wrecks[:8])
        yield ("Vehicle griefing", ("wrecks", ""),
               f"{len(home_wrecks)} vehicles have been wrecked at their own side's main base this game: {listed}.")


def own_mines(after, s):
    mines = list(after.get("mine", {}).values())
    for key, base in after.get("base", {}).items():
        if not placed(base) or not base.get("faction"):
            continue
        inside = [m for m in mines if placed(m) and mine_side(m["name"]) == base["faction"] and far(m, base) <= MINE_REACH]
        if len(inside) >= s["ownmines"]:
            yield ("Mines in own base", ("mines", key),
                   f"{len(inside)} {base['faction']} mines are inside {base.get('name') or 'a base'}, which "
                   f"{base['faction']} holds. Their own side walks there.")


def ground_at(after):
    """The ground height at a point, for the maps we have heights for; None for the rest."""
    world = ((after.get("match") or {}).get("now") or {}).get("map", "")
    if world != "Everon":
        return None
    from bot.mortar import heights
    grid = heights.load()
    return (lambda x, z: grid.at(x, z)) if grid else None


def movement(before, after, gap, s, name, ground=None):
    for identity, p in after.get("player", {}).items():
        if not placed(p) or p.get("dead"):
            continue
        if p.get("y") is not None and not p.get("seat"):
            floor = ground(p["x"], p["z"]) if ground else None
            under = p["y"] < floor - UNDER_GROUND if floor is not None else p["y"] < UNDER_MAP
            if under:
                depth = f"{floor - p['y']:.0f} m under the ground" if floor is not None else f"{-p['y']:.0f} m below sea level"
                yield ("Under the map", ("under", identity),
                       f"**{name(identity)}** is under the map, {depth} and not in a vehicle.")
        old = before.get("player", {}).get(identity)
        if (not old or not placed(old) or old.get("dead") or old.get("body") != p.get("body")
                or old.get("seat") or p.get("seat")):
            continue
        moved = far(old, p)
        if moved >= s["teleport_km"] * 1000 and moved / max(gap, 1) > TELEPORT_SPEED:
            yield ("Teleport", ("teleport", identity),
                   f"**{name(identity)}** moved {moved / 1000:.1f} km in {max(round(gap), 1)} seconds between two "
                   "autosaves, on foot in both, without dying. Not even a helicopter is that fast.")


def together(found, title, what, name_of):
    """Several players caught by one check in the same pair of saves: one panel line instead of one each."""
    hit = [f for f in found if f[0] == title]
    if len(hit) < GROUP:
        return found
    who = ", ".join(name_of(f[1][1]) for f in hit[:10]) + (f" and {len(hit) - 10} more" if len(hit) > 10 else "")
    rest = [f for f in found if f[0] != title]
    return rest + [(title, ("group", title, tuple(sorted(f[1][1] for f in hit))),
                    f"{len(hit)} players at once between two autosaves ({who}): {what}")]


def route(title, once, s):
    """Where a finding goes: "now", "repeat" or "panel" (see the top of this file)."""
    if once[0] == "group":
        return "panel"
    if title == "XP farming":
        return s.get("xp_discord", "repeat")
    if title == "Teleport":
        return s.get("teleport_discord", "repeat")
    if title == "Mines in own base":
        return s.get("ownmines_discord", "panel")
    if once[0] == "spawns":
        return s.get("spawns_discord", "panel")
    return "now"


def run(before, after, gap, s, name, kills, game_vehicles, roadkills, home_wrecks):
    """Every alert this pair of autosaves gives, for the checks switched on, as (title, once, text, route)."""
    found = []
    if s["xp_on"]:
        found += xp_farming(before, after, gap, kills, s, name)
    if s["supply_on"]:
        found += supplies(before, after, gap, s)
    if s["grief_on"]:
        found += griefing(before, after, s, name)
    if s["vehicle_on"]:
        found += vehicles(before, after, s, name, game_vehicles, roadkills, home_wrecks)
    if s["ownmines_on"]:
        found += own_mines(after, s)
    if s["teleport_on"]:
        found += movement(before, after, gap, s, name, ground_at(after))
    found = together(found, "Teleport", "they moved together, most likely one helicopter or truck ride.", name)
    found = together(found, "XP farming", "they gained XP together, most likely capturing or defending a base.", name)
    return [(title, once, text, route(title, once, s)) for title, once, text in found]
