"""The servers' folders for the file manager and the mods page.

Every path a person sends is resolved and checked to sit inside one AMP
instance's folder before anything is read or written, so "..", absolute
paths and symlinks can't reach anywhere else. The panel runs as root and AMP
as amp, so anything new is handed to whoever owns the folder it lands in.
"""

import json
import os
import re
import shutil
import time
from pathlib import Path

DEFAULT_ROOT = "/home/amp/.ampdata/instances"
MAX_EDIT = 2 * 1024 * 1024
MAX_UPLOAD = 500 * 1024 * 1024
MOD_FOLDER = re.compile(r"^(.+)_([0-9A-F]{16})$")
MOD_ID = re.compile(r"^[0-9A-F]{16}$")


class FileError(Exception):
    pass


def instances_root(servers):
    """The folder AMP keeps every instance in, read off any server's log folder."""
    for server in servers:
        parts = [p for p in str(server.log_dir).split("/") if p]
        if "instances" in parts:
            return Path("/" + "/".join(parts[:parts.index("instances") + 1]))
    return Path(DEFAULT_ROOT)


def is_game(folder):
    """A game server's instance, not AMP's own controller (ADS), which has no game settings."""
    return (folder / KVP).is_file()


def instances(root):
    try:
        return sorted(p.name for p in Path(root).iterdir() if p.is_dir() and not p.name.startswith(".") and is_game(p))
    except OSError:
        return []


def resolve(root, instance, rel=""):
    """(instance folder, the path asked for) once it's known to be inside that folder."""
    if not instance or "/" in instance or instance.startswith("."):
        raise FileError("No such server folder.")
    base = (Path(root) / instance).resolve()
    if base.parent != Path(root).resolve() or not base.is_dir() or not is_game(base):
        raise FileError("No such server folder.")
    target = (base / rel.strip("/")).resolve()
    if target != base and not target.is_relative_to(base):
        raise FileError("That's outside this server's folder.")
    return base, target


def relative(base, path):
    return "" if path == base else path.relative_to(base).as_posix()


def listing(path):
    entries = []
    for child in path.iterdir():
        try:
            info = child.stat()
        except OSError:
            continue
        entries.append({"name": child.name, "dir": child.is_dir(), "size": info.st_size, "modified": int(info.st_mtime)})
    entries.sort(key=lambda e: (not e["dir"], e["name"].lower()))
    return entries


def read_text(path):
    """The file as text, or None when it's too big or not text."""
    if path.stat().st_size > MAX_EDIT:
        return None
    data = path.read_bytes()
    if b"\0" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def hand_over(path):
    """Give a new file or folder to whoever owns the folder it's in."""
    parent = path.parent.stat()
    try:
        os.chown(path, parent.st_uid, parent.st_gid)
    except PermissionError:
        pass


def write_text(path, text):
    new = not path.exists()
    # Written in place so an existing file keeps its owner and permissions.
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    if new:
        hand_over(path)


def write_whole(path, text):
    """Write a file another program reads while it may be changing: the new text goes
    to a file beside it that then replaces it, so a reader never sees half of it."""
    new = not path.exists()
    mode = None if new else path.stat()
    temp = path.with_name(path.name + ".new")
    with open(temp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    if mode is not None:
        os.chmod(temp, mode.st_mode & 0o7777)
        try:
            os.chown(temp, mode.st_uid, mode.st_gid)
        except PermissionError:
            pass
    os.replace(temp, path)
    if new:
        hand_over(path)


def make_folder(path):
    if path.exists():
        raise FileError(f"{path.name} already exists.")
    path.mkdir()
    hand_over(path)


def rename(path, name):
    if not name or "/" in name or name in (".", ".."):
        raise FileError("Pick a name without slashes.")
    target = path.with_name(name)
    if target.exists():
        raise FileError(f"{name} already exists.")
    path.rename(target)
    return target


def delete(base, path):
    if path == base:
        raise FileError("The server's own folder can't be deleted here.")
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


async def save_upload(folder, name, chunks):
    """Stream an upload into the folder; returns its size."""
    if not name or "/" in name or name in (".", ".."):
        raise FileError("That upload has no usable file name.")
    target = folder / name
    partial = folder / f".{name}.uploading-{int(time.time())}"
    size = 0
    try:
        with open(partial, "wb") as f:
            async for chunk in chunks:
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise FileError(f"Uploads stop at {MAX_UPLOAD // 1024 // 1024} MB.")
                f.write(chunk)
        existed = target.exists()
        if existed:
            # Keep the old file's owner on the new one.
            info = target.stat()
            os.replace(partial, target)
            try:
                os.chown(target, info.st_uid, info.st_gid)
            except PermissionError:
                pass
        else:
            os.replace(partial, target)
            hand_over(target)
    finally:
        if partial.exists():
            partial.unlink()
    return size


# mods

def parse_mods(value):
    """AMP keeps the mod list as the JSON objects that go between the brackets of
    serverconfig.json's "mods": [ ... ]; anything that isn't one is skipped."""
    mods = []
    for raw in re.findall(r"\{[^{}]*\}", value or ""):
        try:
            mod = json.loads(raw)
        except ValueError:
            continue
        if isinstance(mod, dict) and mod.get("modId"):
            mods.append({k: str(v) for k, v in mod.items()})
    return mods


def format_mods(mods):
    return ",\n".join(json.dumps(m) for m in mods)


def amp_running(base, proc="/proc"):
    """Whether this instance's own AMP is running: a program started from inside its folder."""
    for entry in Path(proc).iterdir():
        if not entry.name.isdigit():
            continue
        try:
            exe = os.readlink(entry / "exe")
        except OSError:
            continue
        if exe.startswith(f"{base}/") and Path(exe).name.startswith("AMP_"):
            return True
    return False


def provision_from(base):
    """How a server was made (its game template), read from its settings file, so a
    new one can be made the same way."""
    keep = ("ConfigManifest", "MetaConfigManifest", "ConfigRoot", "AppConfigId", "DisplayName",
            "DisplayImageSource", "OriginalSource")
    found = {}
    for line in (base / KVP).read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key.startswith("Meta.") and key[5:] in keep and value:
            found[f"GenericModule.{key}"] = value
    if "GenericModule.Meta.ConfigManifest" not in found:
        raise FileError(f"{base.name} doesn't say which game template it uses.")
    return found


def used_ports(root):
    """AMP web ports the instances already have, from each one's AMPConfig.conf."""
    ports = set()
    for conf in Path(root).glob("*/AMPConfig.conf"):
        try:
            for line in conf.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("Webserver.Port="):
                    ports.add(int(line.split("=", 1)[1]))
        except (OSError, ValueError):
            continue
    return ports


INSTANCE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9]{2,30}$")
BACKUPS = "deleted-servers"
# What a deleted server's backup leaves out: the game itself and downloaded mods,
# which come back by downloading them again.
SKIP_IN_BACKUP = ("arma-reforger/1874900/addons", "AReforgerMaster/addons", "steamapps")


def backup(root, base):
    """Pack up everything worth keeping from a server before it's deleted.
    Returns the backup's path and size."""
    import tarfile
    folder = Path(root).parent / BACKUPS
    folder.mkdir(exist_ok=True)
    target = folder / f"{base.name}-{time.strftime('%Y-%m-%d_%H-%M-%S')}.tar.gz"

    def keep(info):
        rel = info.name.split("/", 1)[1] if "/" in info.name else ""
        if any(rel == s or rel.startswith(s + "/") or f"/{s}/" in f"/{rel}/" for s in SKIP_IN_BACKUP):
            return None
        if info.isfile() and info.size > 512 * 1024 * 1024:
            return None
        return info

    with tarfile.open(target, "w:gz") as tar:
        tar.add(base, arcname=base.name, filter=keep)
    hand_over(target)
    return target, target.stat().st_size


SAVE_BACKUPS = "save-backups"


def save_folder(base):
    """The game's .save folder for this server, or None when it has no save yet."""
    found = sorted(Path(base).glob("arma-reforger/*/*/profile/.save"))
    return found[0] if found else None


def profile_folder(base):
    """The game's profile folder for this server (what the game calls $profile:), or None."""
    found = sorted(Path(base).glob("arma-reforger/*/*/profile"))
    return found[0] if found else None


ARSENAL_FOLDER = "OYB_Arsenal"
ARSENAL_MAX_PRICE = 1_000_000
# The mod's category names, in its order (OYB_ArsenalCategories.GetName).
ARSENAL_CATEGORIES = ("Rifles", "Machine guns", "Sniper rifles", "Pistols", "Launchers", "Ammo", "Attachments",
                      "Clothing", "Vests & bags", "Medical", "Explosives", "Tools", "Other")


def arsenal_items(base):
    """The items the OYB Arsenal mod listed when the server last started, as
    [{prefab, name, category, factions, price, found}] sorted by name, or None when
    the server hasn't written the list yet. "found" items are ones the mod's scan
    of the loaded mods turned up that no faction catalogue lists."""
    profile = profile_folder(base)
    path = profile / ARSENAL_FOLDER / "items.json" if profile else None
    if not path or not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    columns = [data.get(key) or [] for key in ("prefabs", "names", "categories", "factions", "prices")]
    found = list(data.get("found") or [])
    found += [0] * (len(columns[0]) - len(found))
    items = [{"prefab": prefab, "name": name or prefab, "category": category, "factions": factions or "",
              "price": price, "found": bool(scanned)}
             for prefab, name, category, factions, price, scanned in zip(*columns, found)
             if isinstance(prefab, str) and prefab]
    return sorted(items, key=lambda item: (item["name"].lower(), item["prefab"]))


def arsenal_items_age(base):
    """When the server last wrote the item list, as a Unix time, or None."""
    profile = profile_folder(base)
    path = profile / ARSENAL_FOLDER / "items.json" if profile else None
    return path.stat().st_mtime if path and path.is_file() else None


def arsenal_price(cost):
    return isinstance(cost, int) and not isinstance(cost, bool) and 0 <= cost <= ARSENAL_MAX_PRICE


def arsenal_settings(base):
    """(hidden prefabs, {prefab: price}, {prefab: {cost, factions, category}},
    {prefab: category}) from the server's OYB Arsenal settings. The third are items
    added to the arsenal that no faction catalogue lists; the last are catalogued
    items moved to another category."""
    profile = profile_folder(base)
    path = profile / ARSENAL_FOLDER / "settings.json" if profile else None
    if not path or not path.is_file():
        return set(), {}, {}, {}
    data = json.loads(path.read_text(encoding="utf-8") or "{}")
    hidden = {prefab for prefab in data.get("hidden") or [] if isinstance(prefab, str)}
    prices = {}
    for prefab, cost in zip(data.get("priceItems") or [], data.get("priceCosts") or []):
        if isinstance(prefab, str) and arsenal_price(cost):
            prices[prefab] = cost
    extras = {}
    for prefab, cost, factions, category in zip(data.get("extraItems") or [], data.get("extraCosts") or [],
                                                data.get("extraFactions") or [], data.get("extraCategories") or []):
        if isinstance(prefab, str) and prefab and arsenal_price(cost) and isinstance(factions, str):
            extras[prefab] = {"cost": cost, "factions": factions,
                              "category": category if category in ARSENAL_CATEGORIES else "Other"}
    moved = {prefab: category for prefab, category in zip(data.get("categoryItems") or [], data.get("categoryNames") or [])
             if isinstance(prefab, str) and prefab and category in ARSENAL_CATEGORIES}
    return hidden, prices, extras, moved


def arsenal_sides(base):
    """{prefab: "US,USSR"}: the factions a catalogued item is offered to, where the
    panel changed them from what the mod made it."""
    profile = profile_folder(base)
    path = profile / ARSENAL_FOLDER / "settings.json" if profile else None
    if not path or not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8") or "{}")
    return {prefab: factions for prefab, factions in zip(data.get("sideItems") or [], data.get("sideFactions") or [])
            if isinstance(prefab, str) and prefab and isinstance(factions, str)
            and re.fullmatch(r"[A-Za-z0-9_]{1,20}(,[A-Za-z0-9_]{1,20})*", factions)}


def arsenal_renames(base):
    """{prefab: new name} for items given a new name in the panel."""
    profile = profile_folder(base)
    path = profile / ARSENAL_FOLDER / "settings.json" if profile else None
    if not path or not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8") or "{}")
    return {prefab: name for prefab, name in zip(data.get("renameItems") or [], data.get("renameNames") or [])
            if isinstance(prefab, str) and prefab and isinstance(name, str) and name.strip()}


ARSENAL_REFUND_CAP = 350


def arsenal_refund_cap(base):
    """The most supplies one refund gives back on this server (350 unless changed)."""
    profile = profile_folder(base)
    path = profile / ARSENAL_FOLDER / "settings.json" if profile else None
    if not path or not path.is_file():
        return ARSENAL_REFUND_CAP
    cap = json.loads(path.read_text(encoding="utf-8") or "{}").get("refundCap")
    return cap if arsenal_price(cap) else ARSENAL_REFUND_CAP


def arsenal_refunds(base):
    """{prefab: supplies} for items given their own refund in the panel."""
    profile = profile_folder(base)
    path = profile / ARSENAL_FOLDER / "settings.json" if profile else None
    if not path or not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8") or "{}")
    return {prefab: cost for prefab, cost in zip(data.get("refundItems") or [], data.get("refundCosts") or [])
            if isinstance(prefab, str) and prefab and arsenal_price(cost)}


def save_arsenal_settings(base, hidden, prices, extras=None, moved=None, sides=None, renames=None,
                          refund_cap=ARSENAL_REFUND_CAP, refunds=None):
    """Write the settings the OYB Arsenal mod reads; the server picks them up within a minute."""
    profile = profile_folder(base)
    if profile is None:
        raise FileError("This server has no game profile folder yet. Start it once first.")
    folder = profile / ARSENAL_FOLDER
    if not folder.exists():
        folder.mkdir()
        hand_over(folder)
    priced = sorted(prices.items())
    added = sorted((extras or {}).items())
    data = {"version": 1, "hidden": sorted(hidden),
            "priceItems": [prefab for prefab, _ in priced], "priceCosts": [cost for _, cost in priced],
            "extraItems": [prefab for prefab, _ in added], "extraCosts": [extra["cost"] for _, extra in added],
            "extraFactions": [extra["factions"] for _, extra in added],
            "extraCategories": [extra["category"] for _, extra in added],
            "categoryItems": sorted(moved or {}), "categoryNames": [moved[prefab] for prefab in sorted(moved or {})],
            "sideItems": sorted(sides or {}), "sideFactions": [sides[prefab] for prefab in sorted(sides or {})],
            "renameItems": sorted(renames or {}), "renameNames": [renames[prefab] for prefab in sorted(renames or {})],
            "refundCap": refund_cap,
            "refundItems": sorted(refunds or {}), "refundCosts": [refunds[prefab] for prefab in sorted(refunds or {})]}
    write_whole(folder / "settings.json", json.dumps(data, indent=1) + "\n")


VEHICLE_FOLDER = "OYB_Core"


def vehicle_list(base):
    """The vehicles the OYB Core mod listed when the server last started, as
    [{prefab, name, category, factions, price, build_cost, menus, sources, variant_of}]
    sorted by name (each vehicle followed by its variants), or None before the server
    has listed them. price is the depot price and build_cost the building menu's, each
    None when not offered there or not known; menus is a list of "depot" and
    "building" (empty for a vehicle only found by scanning the server's mods);
    sources is how the server found it ("catalogue", "building", "scan")."""
    data = vehicle_list_file(base)
    if data is None:
        return None
    prefabs = data.get("prefabs") or []

    def column(key, fill):
        values = list(data.get(key) or [])
        return values + [fill] * (len(prefabs) - len(values))

    def number(value):
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None

    # Lists from before building-menu vehicles were listed have only depot vehicles.
    old = "menus" not in data
    vehicles = []
    for prefab, name, category, factions, price, build_cost, menus, sources, parent in zip(
            prefabs, column("names", ""), column("categories", ""), column("factions", ""), column("prices", -1),
            column("buildCosts", -1), column("menus", "depot" if old else ""),
            column("sources", "catalogue" if "sources" not in data else ""), column("variantOf", "")):
        if not isinstance(prefab, str) or not prefab:
            continue
        vehicles.append({"prefab": prefab, "name": vehicle_name(name, prefab), "category": category or "Other",
                         "factions": factions or "", "variant_of": parent or "",
                         "price": number(price), "build_cost": number(build_cost),
                         "menus": [menu for menu in (menus or "").split(",") if menu in ("depot", "building")],
                         "sources": [source for source in (sources or "").split(",") if source]})
    names = {v["prefab"]: v["name"].lower() for v in vehicles if not v["variant_of"]}
    return sorted(vehicles, key=lambda v: (names.get(v["variant_of"] or v["prefab"], v["name"].lower()),
                                           v["variant_of"] or v["prefab"], bool(v["variant_of"]), v["name"].lower()))


def vehicle_name(name, prefab):
    """The name to show: the game's, unless it's missing or a text key the server
    couldn't translate (a mod's "#WCS-Vehicle_AH64D_US_Name - ..."), then the prefab's
    file name ("AH64D_AIM9_X2")."""
    if isinstance(name, str) and name.strip() and "#" not in name:
        return name.strip()
    return prefab.rsplit("/", 1)[-1].removesuffix(".et")


def vehicle_list_file(base):
    """The raw vehicle_list.json, or None when there's none yet."""
    profile = profile_folder(base)
    path = profile / VEHICLE_FOLDER / "vehicle_list.json" if profile else None
    if not path or not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def vehicle_list_info(base):
    """What the server said about its last vehicle list: {build, scan_complete,
    catalogue_entries}, each None when the list is from an older OYB Core."""
    data = vehicle_list_file(base) or {}
    return {"build": data.get("build") if isinstance(data.get("build"), str) else None,
            "scan_complete": data.get("scanComplete") if isinstance(data.get("scanComplete"), bool) else None,
            "catalogue_entries": data.get("catalogueEntries") if isinstance(data.get("catalogueEntries"), int) else None}


def vehicle_list_age(base):
    profile = profile_folder(base)
    path = profile / VEHICLE_FOLDER / "vehicle_list.json" if profile else None
    return path.stat().st_mtime if path and path.is_file() else None


VEHICLE_UNLIMITED = -1
VEHICLE_GROUP_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,29}")
# The categories OYB Core sorts vehicles into, each with a limit of its own.
VEHICLE_CATEGORIES = ("Helicopters", "Planes", "Armour", "Trucks", "Cars", "Turrets", "Other")


def vehicle_settings(base):
    """The server's vehicle settings: {"hidden": set of prefabs,
    "enabled": limits on or off, "groups": {name: limit, -1 unlimited, 0 none},
    "members": {prefab: group name}, "categories": {category: limit}}. A category's limit
    covers every vehicle of that category in no group."""
    settings = {"hidden": set(), "enabled": True, "groups": {}, "members": {}, "categories": {}}
    profile = profile_folder(base)
    path = profile / VEHICLE_FOLDER / "vehicles.json" if profile else None
    if not path or not path.is_file():
        return settings
    data = json.loads(path.read_text(encoding="utf-8") or "{}")
    settings["hidden"] = {prefab for prefab in data.get("hidden") or [] if isinstance(prefab, str)}
    settings["enabled"] = data.get("limitsEnabled") is not False
    settings["groups"] = {name: limit for name, limit in zip(data.get("groupNames") or [], data.get("groupLimits") or [])
                          if isinstance(name, str) and VEHICLE_GROUP_NAME.fullmatch(name) and isinstance(limit, int)
                          and not isinstance(limit, bool) and VEHICLE_UNLIMITED <= limit <= ARSENAL_MAX_PRICE}
    settings["members"] = {prefab: group for prefab, group in zip(data.get("groupItems") or [], data.get("groupOf") or [])
                           if isinstance(prefab, str) and prefab and group in settings["groups"]}
    settings["categories"] = {name: limit for name, limit in zip(data.get("categoryNames") or [], data.get("categoryLimits") or [])
                              if name in VEHICLE_CATEGORIES and isinstance(limit, int) and not isinstance(limit, bool)
                              and VEHICLE_UNLIMITED <= limit <= ARSENAL_MAX_PRICE}
    return settings


def save_vehicle_settings(base, settings):
    """Write the settings the OYB Core mod reads; the server picks them up within a minute."""
    profile = profile_folder(base)
    if profile is None:
        raise FileError("This server has no game profile folder yet. Start it once first.")
    folder = profile / VEHICLE_FOLDER
    if not folder.exists():
        folder.mkdir()
        hand_over(folder)
    groups = sorted(settings["groups"].items())
    categories = sorted((name, limit) for name, limit in settings.get("categories", {}).items() if limit != VEHICLE_UNLIMITED)
    members = sorted((prefab, group) for prefab, group in settings["members"].items() if group in settings["groups"])
    data = {"version": 2, "hidden": sorted(settings["hidden"]),
            "limitsEnabled": bool(settings["enabled"]),
            "groupNames": [name for name, _ in groups], "groupLimits": [limit for _, limit in groups],
            "groupItems": [prefab for prefab, _ in members], "groupOf": [group for _, group in members],
            "categoryNames": [name for name, _ in categories], "categoryLimits": [limit for _, limit in categories]}
    write_whole(folder / "vehicles.json", json.dumps(data, indent=1) + "\n")


def save_vehicle_costs(base, costs):
    """Write the building menu costs OYB Core sets on vehicles when the next game starts."""
    profile = profile_folder(base)
    if profile is None:
        raise FileError("This server has no game profile folder yet. Start it once first.")
    folder = profile / VEHICLE_FOLDER
    if not folder.exists():
        folder.mkdir()
        hand_over(folder)
    listed = sorted(costs.items())
    data = {"version": 1, "prefabs": [prefab for prefab, _ in listed], "costs": [cost for _, cost in listed]}
    write_whole(folder / "vehicle_costs.json", json.dumps(data, indent=1) + "\n")


ANNOUNCE_MAX_MESSAGES = 10
ANNOUNCE_MAX_LENGTH = 300


def announcements(base):
    """The hints OYB Core shows each player: {"title", "messages", "every"} (minutes). The popup
    has the title as its heading and every message under it, a line each."""
    found = {"title": "OYB", "messages": [], "every": 30}
    profile = profile_folder(base)
    path = profile / VEHICLE_FOLDER / "announcements.json" if profile else None
    if not path or not path.is_file():
        return found
    data = json.loads(path.read_text(encoding="utf-8") or "{}")
    if isinstance(data.get("title"), str) and data["title"].strip():
        found["title"] = data["title"]
    listed = data.get("panelMessages")
    if not isinstance(listed, list):
        listed = [data.get("welcome")] + list(data.get("messages") or [])
    found["messages"] = [m for m in listed if isinstance(m, str) and m.strip()]
    if isinstance(data.get("everyMinutes"), int) and not isinstance(data["everyMinutes"], bool):
        found["every"] = data["everyMinutes"]
    return found


def save_announcements(base, title, messages, every):
    """Write the hints OYB Core shows each player from the next game: every message in one
    popup, a line each, as Core's welcome on spawning and again every so many minutes."""
    profile = profile_folder(base)
    if profile is None:
        raise FileError("This server has no game profile folder yet. Start it once first.")
    folder = profile / VEHICLE_FOLDER
    if not folder.exists():
        folder.mkdir()
        hand_over(folder)
    welcome = "\n".join(messages)
    turns = [welcome] if welcome else []
    data = {"version": 2, "title": title, "welcome": welcome, "messages": turns, "everyMinutes": every,
            "panelMessages": messages}
    write_whole(folder / "announcements.json", json.dumps(data, indent=1) + "\n")


TEAMKILL_MESSAGE = "You killed a teammate. Teamkilling is bannable."


def player_settings(base):
    """AFK kick, the teamkill popup and the rules OYB Core uses: {"afk", "afk_players",
    "teamkill", "rules"}; afk is minutes, 0 off."""
    found = {"afk": 0, "afk_players": 0, "teamkill": TEAMKILL_MESSAGE, "rules": ""}
    profile = profile_folder(base)
    path = profile / VEHICLE_FOLDER / "players.json" if profile else None
    if not path or not path.is_file():
        return found
    data = json.loads(path.read_text(encoding="utf-8") or "{}")
    for key, field in (("afk", "afkMinutes"), ("afk_players", "afkMinPlayers")):
        if isinstance(data.get(field), int) and not isinstance(data[field], bool):
            found[key] = data[field]
    if isinstance(data.get("teamkillMessage"), str):
        found["teamkill"] = data["teamkillMessage"]
    if isinstance(data.get("rules"), str):
        found["rules"] = data["rules"]
    return found


RULES_MAX_LENGTH = 2000


def save_player_settings(base, afk, afk_players, teamkill, rules=""):
    """Write the AFK kick and teamkill popup settings OYB Core reads when the next game starts."""
    profile = profile_folder(base)
    if profile is None:
        raise FileError("This server has no game profile folder yet. Start it once first.")
    folder = profile / VEHICLE_FOLDER
    if not folder.exists():
        folder.mkdir()
        hand_over(folder)
    data = {"version": 1, "afkMinutes": afk, "afkMinPlayers": afk_players, "teamkillMessage": teamkill, "rules": rules}
    write_whole(folder / "players.json", json.dumps(data, indent=1) + "\n")


def core_file(base, name):
    """One of OYB Core's own settings files on this server, as a dict ({} when missing)."""
    profile = profile_folder(base)
    path = profile / VEHICLE_FOLDER / name if profile else None
    if not path or not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8") or "{}")
    return data if isinstance(data, dict) else {}


def save_core_file(base, name, data):
    profile = profile_folder(base)
    if profile is None:
        raise FileError("This server has no game profile folder yet. Start it once first.")
    folder = profile / VEHICLE_FOLDER
    if not folder.exists():
        folder.mkdir()
        hand_over(folder)
    write_whole(folder / name, json.dumps(data, indent=1) + "\n")


# OYB Core's settings that the panel sets: (file, key, label, default, low, high). Whole numbers and
# switches only; "share" is stored as a fraction but set here in percent.
CORE_SETTINGS = {
    "protection.json": (("enabled", "Main base protection on", True, None, None),
                        ("safeZone", "Your own main base is safe", True, None, None),
                        ("killZone", "Enemies in a main base are killed", True, None, None),
                        ("share", "Zone reaches this % of the way to the nearest base", 50, 10, 90),
                        ("minRadius", "Smallest zone (m)", 100, 25, 1000),
                        ("maxRadius", "Biggest zone (m)", 350, 50, 2000),
                        ("graceSeconds", "Seconds to leave an enemy main base", 10, 0, 120),
                        ("minGraphics", "Keep grass and shadows at a minimum", True, None, None)),
    "teams.json": (("maxGap", "Most players one side can be ahead (0 is off)", 3, 0, 64),
                   ("teamSelectMinutes", "Kick anyone without a side after this many minutes (0 is off)", 5, 0, 60),
                   ("teamSelectMinPlayers", "...only when this many or more are on", 90, 0, 256)),
    "cleanup.json": (("abovePercent", "Only when the GM vehicle bar is over this %", 600, 0, 5000),
                     ("minutes", "...remove ones abandoned this many minutes (0 is off)", 30, 0, 600),
                     ("playerDistance", "...when no player is within (m)", 800, 100, 5000),
                     ("baseDistance", "...and no base is within (m)", 300, 0, 2000),
                     ("wreckMinutes", "Remove wrecks after this many minutes, whatever the bar (0 is off)", 5, 0, 120),
                     ("wreckPlayerDistance", "...when no player is within (m)", 200, 0, 2000)),
}


def core_settings(base, name):
    """[(key, label, value, low, high)] for one Core settings file, defaults filled in."""
    data = core_file(base, name)
    found = []
    for key, label, default, low, high in CORE_SETTINGS[name]:
        value = data.get(key, default)
        if key == "share" and isinstance(value, (int, float)) and not isinstance(value, bool) and value <= 1:
            value = round(value * 100)
        if isinstance(default, bool):
            value = bool(value)
        elif not isinstance(value, (int, float)) or isinstance(value, bool):
            value = default
        found.append((key, label, value, low, high))
    return found


def save_core_settings(base, name, form):
    """Write one Core settings file from a form: switches are present or not, numbers checked
    against their range. Keys the panel doesn't set (balanceFactions) are kept."""
    data = core_file(base, name)
    for key, label, default, low, high in CORE_SETTINGS[name]:
        if isinstance(default, bool):
            data[key] = bool(form.get(key))
            continue
        try:
            value = int(str(form.get(key, "")).strip())
        except ValueError:
            raise FileError(f"{label.lstrip('.')} has to be a whole number.")
        if not low <= value <= high:
            raise FileError(f"{label.lstrip('.')} is {low} to {high}.")
        data[key] = value / 100 if key == "share" else value
    save_core_file(base, name, data)


LIVE_FILE = "live.json"


def live_state(base):
    """What OYB Core's live.json holds: {"messageId", "title", "text", "restartId", "restartAt"}."""
    data = core_file(base, LIVE_FILE)
    return {"messageId": int(data.get("messageId") or 0), "title": str(data.get("title") or ""),
            "text": str(data.get("text") or ""), "restartId": int(data.get("restartId") or 0),
            "restartAt": int(data.get("restartAt") or 0)}


def send_live_message(base, title, text):
    data = live_state(base)
    data.update(messageId=data["messageId"] + 1, title=title, text=text)
    save_core_file(base, LIVE_FILE, data)


def set_live_restart(base, at):
    """at is Unix time, or 0 for no restart coming."""
    data = live_state(base)
    data.update(restartId=data["restartId"] + 1, restartAt=at)
    save_core_file(base, LIVE_FILE, data)


def new_game(root, base):
    """Put this server's save aside so its next start is a fresh game. The save is moved
    to a folder of its own, not deleted. Returns where it went, or None if there was none."""
    save = save_folder(base)
    if save is None:
        return None
    folder = Path(root).parent / SAVE_BACKUPS / Path(base).name / time.strftime("%Y-%m-%d_%H-%M-%S")
    folder.mkdir(parents=True)
    for made in (folder.parent.parent, folder.parent, folder):
        hand_over(made)
    target = folder / save.name
    shutil.move(str(save), str(target))
    return target


def shortcuts(base):
    """[(label, path)] to the files people open most, where this server has them."""
    found = []
    for label, pattern in (("Server config (serverconfig.json)", "*/*/Configs/serverconfig.json"),
                           ("Downloaded mods", "*/*/*/addons"), ("Game logs", "*/*/*/logs"),
                           ("AMP's settings for this server", "GenericModule.kvp")):
        hits = sorted(base.glob(pattern))
        if hits:
            found.append((label, relative(base, hits[0])))
    logs = list(base.glob("*/*/*/logs/logs_*"))
    if logs:
        found.insert(3, ("Newest game log folder", relative(base, max(logs, key=lambda p: p.stat().st_mtime))))
    return found


PROFILE = "{profile}"
QUICK_KINDS = {"open": "Open", "delete": "Delete it", "empty": "Empty it (keep the folder)"}


def quick_actions(base):
    """[(label, path, kind)] built in for every server: the shortcuts, its profile folder and its save."""
    found = [(label, rel, "open") for label, rel in shortcuts(base)]
    profile = profile_folder(base)
    if profile:
        found.append(("Profile folder", relative(base, profile), "open"))
        found.append(("Delete the save (.save)", relative(base, profile / ".save"), "delete"))
    return found


def quick_path(base, stored):
    """Where a stored quick action points on this server: {profile} is its own profile folder."""
    if stored == PROFILE or stored.startswith(PROFILE + "/"):
        profile = profile_folder(base)
        if not profile:
            return None
        stored = relative(base, profile) + stored[len(PROFILE):]
    return stored.strip("/")


def quick_store(base, rel):
    """A path as a quick action keeps it, so one inside the profile works on every server."""
    profile = profile_folder(base)
    if profile:
        inside = relative(base, profile)
        if rel == inside or rel.startswith(inside + "/"):
            return PROFILE + rel[len(inside):]
    return rel.strip("/")


def empty(base, path):
    if not path.is_dir():
        raise FileError(f"{path.name} isn't a folder.")
    for child in path.iterdir():
        delete(base, child)


def move(base, path, folder):
    if path == base:
        raise FileError("The server's own folder can't be moved.")
    if not folder.is_dir():
        raise FileError("Move things into a folder.")
    if folder == path or folder.is_relative_to(path):
        raise FileError(f"{path.name} can't go inside itself.")
    target = folder / path.name
    if target.exists():
        raise FileError(f"{path.name} is already in that folder.")
    shutil.move(str(path), str(target))
    return target


def latest_console(base, tail=64 * 1024):
    """(path, last lines) of the game's newest console.log, or (None, "")."""
    logs = list(base.glob("*/*/*/logs/logs_*/console.log"))
    if not logs:
        return None, ""
    path = max(logs, key=lambda p: p.stat().st_mtime)
    with open(path, "rb") as f:
        f.seek(max(0, path.stat().st_size - tail))
        data = f.read()
    text = data.decode("utf-8", "replace")
    if len(data) == tail:
        text = text.split("\n", 1)[-1]
    return path, text


def game_process(base, proc="/proc"):
    """{pid, memory (bytes), up (seconds)} for this server's running game, or None."""
    try:
        boot = time.time() - float(Path(proc, "uptime").read_text().split()[0])
        ticks = os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return None
    for entry in Path(proc).iterdir():
        if not entry.name.isdigit():
            continue
        try:
            exe = os.readlink(entry / "exe")
        except OSError:
            continue
        if not (exe.startswith(f"{base}/") and Path(exe).name.startswith("ArmaReforgerServer")):
            continue
        try:
            fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
            rss = next((int(line.split()[1]) * 1024 for line in (entry / "status").read_text().splitlines()
                        if line.startswith("VmRSS:")), 0)
        except (OSError, ValueError, IndexError):
            continue
        return {"pid": int(entry.name), "memory": rss, "up": max(0, int(time.time() - boot - int(fields[19]) / ticks))}
    return None


KVP = "GenericModule.kvp"
MANIFEST = "configmanifest.json"
SETTINGS_LINE = "App.AppSettings="


def game_fields(base):
    """Every game setting the instance has, by field name, from its own manifest."""
    try:
        found = json.loads((base / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [f["FieldName"] for f in found if isinstance(f, dict) and f.get("FieldName")
            and str(f.get("InputType", "")).lower() != "hidden"]


def game_settings(base):
    """Every game setting this server has saved, by field name, from its settings file."""
    for line in (base / KVP).read_text(encoding="utf-8").splitlines():
        if line.startswith(SETTINGS_LINE):
            found = json.loads(line[len(SETTINGS_LINE):])
            return {str(k): v if isinstance(v, str) else json.dumps(v) for k, v in found.items()}
    return {}


HEADER_KEYS = {"xp": "m_fXpMultiplier", "supplies": "m_iStartingHQSupplies", "points": "m_iControlPointsCap",
               "victory": "m_fVictoryTimeout"}


def header_get(header, key):
    """One value from a mission header ("m_fXpMultiplier": 3, ...), or ""."""
    found = re.search(r'"%s"\s*:\s*"?([^",\n]*)' % re.escape(key), header or "")
    return found.group(1).strip() if found else ""


def header_set(header, key, value):
    """The mission header with one value changed, or added at the top when it's not there."""
    header = header or ""
    pattern = r'("%s"\s*:\s*)"?[^",\n]*"?' % re.escape(key)
    if re.search(pattern, header):
        return re.sub(pattern, lambda m: m.group(1) + value, header, count=1)
    body = header.strip()
    return f'"{key}": {value}' + (",\n" + body if body else "")


def args_get(args):
    """(US, USSR, FIA player limits, XP multiplier) from the extra startup line."""
    limits = dict(re.findall(r"(US|USSR|FIA):(\d+)", (re.search(r"-playerLimits[=:\s]+(\S+)", args or "") or [None, ""])[1]))
    xp = re.search(r"-fXpMultiplier[=:\s]+([0-9.]+)", args or "")
    return limits.get("US", ""), limits.get("USSR", ""), limits.get("FIA", ""), xp.group(1) if xp else ""


def args_set(args, us, ussr, fia, xp):
    """The extra startup line with player limits and XP set, everything else kept."""
    args = args or ""
    if us or ussr or fia:
        limits = f"-playerLimits=US:{us or 0},USSR:{ussr or 0},FIA:{fia or 0}"
        args = re.sub(r"-playerLimits[=:\s]+\S+", limits, args) if "-playerLimits" in args else f"{limits} {args}".strip()
    if xp:
        if re.search(r"-fXpMultiplier[=:\s]+[0-9.]+", args):
            args = re.sub(r"-fXpMultiplier[=:\s]+[0-9.]+", f"-fXpMultiplier={xp}", args)
        else:
            args = f"{args} -fXpMultiplier={xp}".strip()
    return args


def scenarios(base):
    """{id: name} for the scenario dropdown, from the server's manifest."""
    try:
        for field in json.loads((base / MANIFEST).read_text(encoding="utf-8")):
            if isinstance(field, dict) and field.get("FieldName") == "scenarioId":
                return {str(k): str(v) for k, v in (field.get("EnumValues") or {}).items()}
    except (OSError, ValueError):
        pass
    return {}


_MAPS = {}


def map_name(base):
    """The island a server is set to play ("Conflict - Everon" gives "Everon"), from its
    saved scenario. Empty when it has none, or one the manifest doesn't name."""
    try:
        stamp = (Path(base) / KVP).stat().st_mtime
    except OSError:
        return ""
    hit = _MAPS.get(str(base))
    if hit and hit[0] == stamp:
        return hit[1]
    try:
        name = scenarios(Path(base)).get(game_settings(Path(base)).get("scenarioId", ""), "")
    except (OSError, ValueError):
        name = ""
    island = name.rsplit(" - ", 1)[-1].strip() if name else ""
    _MAPS[str(base)] = (stamp, island)
    return island


def server_map(config):
    """The map for a panel server, found through the AMP instance its logs live in."""
    parts = [p for p in str(config.log_dir).split("/") if p]
    name = config.amp_instance
    if not name and "instances" in parts and parts.index("instances") + 1 < len(parts):
        name = parts[parts.index("instances") + 1]
    return map_name(instances_root([config]) / name) if name else ""


def server_listing(config):
    """Max players and the join address as the server's own serverconfig.json gives them."""
    parts = [p for p in str(config.log_dir).split("/") if p]
    name = config.amp_instance
    if not name and "instances" in parts and parts.index("instances") + 1 < len(parts):
        name = parts[parts.index("instances") + 1]
    if not name:
        return {}
    hits = sorted((instances_root([config]) / name).glob("*/*/Configs/serverconfig.json"))
    if not hits:
        return {}
    found = json.loads(hits[0].read_text(encoding="utf-8"))
    game = found.get("game") if isinstance(found.get("game"), dict) else {}
    slots = game.get("maxPlayers")
    host = str(found.get("publicAddress") or config.query_host or "").strip()
    port = found.get("publicPort") or found.get("bindPort")
    return {"slots": slots if isinstance(slots, int) and slots > 0 else None,
            "address": f"{host}:{port}" if host and isinstance(port, int) and port > 0 else ""}


def kvp_mods(base):
    """The mod list straight from the instance's settings file, for when its AMP is off."""
    for line in (base / KVP).read_text(encoding="utf-8").splitlines():
        if line.startswith(SETTINGS_LINE):
            return str(json.loads(line[len(SETTINGS_LINE):]).get("mods") or "")
    raise FileError(f"No game settings in {KVP}.")


def mods_on_other_servers(root, inst):
    """{mod ID: {"name", "servers": [...]}} for every mod the other servers load,
    from their settings files."""
    found = {}
    for other in instances(root):
        if other == inst:
            continue
        try:
            mods = parse_mods(kvp_mods(Path(root) / other))
        except (FileError, OSError, ValueError):
            continue
        for mod in mods:
            entry = found.setdefault(mod["modId"], {"name": mod.get("name") or mod["modId"], "servers": []})
            entry["servers"].append(other)
    return found


def set_kvp_mods(base, change):
    """Change the mod list in the settings file. Only safe while that instance's AMP
    is stopped: a running one keeps its own copy and writes it back."""
    path = base / KVP
    lines = path.read_text(encoding="utf-8").split("\n")
    for n, line in enumerate(lines):
        if line.startswith(SETTINGS_LINE):
            settings = json.loads(line[len(SETTINGS_LINE):])
            settings["mods"] = change(str(settings.get("mods") or ""))
            lines[n] = SETTINGS_LINE + json.dumps(settings, separators=(",", ":"), ensure_ascii=False)
            write_text(path, "\n".join(lines))
            return settings["mods"]
    raise FileError(f"No game settings in {KVP}.")


def downloaded_mods(base):
    """Mods already on disk for this server: {mod ID: folder name}."""
    found = {}
    for addons in base.glob("*/*/*/addons"):
        try:
            children = list(addons.iterdir())
        except OSError:
            continue
        for child in children:
            match = MOD_FOLDER.match(child.name)
            if match and child.is_dir():
                found[match.group(2)] = {"name": match.group(1), "path": relative(base, child)}
    return found
