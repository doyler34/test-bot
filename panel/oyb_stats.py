"""In-game numbers for a player from the bot's databases: time played, kills,
recent games and the Discord account they linked. Opened read-only, so the
panel can never change them.
"""

import sqlite3
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

from bot.storage.combat_store import recent_matches, week_start, window_standings

CACHE_SECONDS = 60
# Before any OYB server was recorded, so a board from here is every game ever played.
EVER = datetime(2000, 1, 1)


def _open(path: Path):
    if not path.is_file():
        return None
    try:
        return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return None


def _unix(moment) -> int | None:
    """The bot writes times on the box's own clock with no zone; the panel runs on the same box."""
    if isinstance(moment, str):
        try:
            moment = datetime.fromisoformat(moment)
        except ValueError:
            return None
    return int(moment.timestamp()) if isinstance(moment, datetime) else None


def _one(db, sql, *args):
    try:
        return db.execute(sql, args).fetchone()
    except sqlite3.Error:
        return None


class OybStats:
    def __init__(self, data_dir: str = "data"):
        self.data = Path(data_dir)
        self._cache: dict[str, tuple[float, dict | None]] = {}
        self._played: dict[str, tuple[float, int | None]] = {}
        self._boards: dict[str, tuple[float, dict | None]] = {}

    @property
    def available(self) -> bool:
        return (self.data / "playtime.sqlite3").is_file() or (self.data / "account_links.sqlite3").is_file()

    def player(self, identity: str) -> dict | None:
        hit = self._cache.get(identity)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
        result = self._read(identity)
        self._cache[identity] = (time.monotonic(), result)
        return result

    def playtimes(self, identities) -> dict[str, int]:
        """Time played for a whole list of players at once, for the player lists."""
        now, result, wanted = time.monotonic(), {}, []
        for identity in dict.fromkeys(identities):
            hit = self._played.get(identity)
            if hit and now - hit[0] < CACHE_SECONDS:
                if hit[1] is not None:
                    result[identity] = hit[1]
            else:
                wanted.append(identity)
        playtime = _open(self.data / "playtime.sqlite3") if wanted else None
        found = {}
        if playtime:
            with closing(playtime):
                for start in range(0, len(wanted), 500):
                    chunk = wanted[start:start + 500]
                    marks = ",".join("?" * len(chunk))
                    try:
                        found.update((i, int(sec)) for i, sec in playtime.execute(
                            f"SELECT identity, SUM(seconds) FROM totals WHERE identity IN ({marks}) GROUP BY identity", chunk))
                        found.update((i, int(ms / 1000)) for i, ms in playtime.execute(
                            f"SELECT identity, milliseconds FROM global_time WHERE identity IN ({marks})", chunk))
                    except sqlite3.Error:
                        pass
        for identity in wanted:
            self._played[identity] = (now, found.get(identity))
            if identity in found:
                result[identity] = found[identity]
        return result

    def _read(self, identity: str) -> dict | None:
        found = False
        stats = {"name": "", "playtime": 0, "servers": [], "kills": 0, "deaths": 0, "teamkills": 0, "matches": [],
                 "discord": None}
        playtime = _open(self.data / "playtime.sqlite3")
        if playtime:
            with closing(playtime):
                rows = []
                try:
                    rows = playtime.execute("SELECT server, seconds, name FROM totals WHERE identity = ? ORDER BY seconds DESC",
                                            (identity,)).fetchall()
                except sqlite3.Error:
                    pass
                stats["servers"] = [{"server": s, "seconds": int(sec)} for s, sec, _ in rows]
                stats["name"] = next((n for _, _, n in rows if n), "")
                union = _one(playtime, "SELECT milliseconds FROM global_time WHERE identity = ?", identity)
                stats["playtime"] = int(union[0] / 1000) if union else sum(r["seconds"] for r in stats["servers"])
                found = found or bool(rows)
        links = _open(self.data / "account_links.sqlite3")
        if links:
            with closing(links):
                combat = _one(links, "SELECT player_kills, deaths, teamkills FROM combat_totals WHERE identity = ?", identity)
                if combat:
                    stats["kills"], stats["deaths"], stats["teamkills"] = combat
                    found = True
                try:
                    stats["matches"] = recent_matches(links, identity, limit=10)
                except sqlite3.Error:
                    pass
                link = _one(links, "SELECT discord_id FROM account_links WHERE identity = ?", identity)
                if link:
                    stats["discord"] = link[0]
                    found = True
        return stats if found else None

    def public_player(self, identity: str) -> dict | None:
        """What the public API shows about one player: everything player() has bar the Discord link,
        and their kills and deaths on each side."""
        found = self.player(identity)
        if found is None:
            return None
        shown = {key: value for key, value in found.items() if key != "discord"}
        shown["matches"] = [{**m, "started": _unix(m["started"])} for m in found["matches"]]
        shown["sides"] = []
        links = _open(self.data / "account_links.sqlite3")
        if links:
            with closing(links):
                try:
                    shown["sides"] = [{"side": side, "kills": kills, "deaths": deaths, "teamkills": teamkills}
                                      for side, kills, deaths, teamkills in links.execute(
                                          "SELECT faction, player_kills, deaths, teamkills FROM combat_faction_totals"
                                          " WHERE identity = ? ORDER BY player_kills DESC", (identity,))]
                except sqlite3.Error:
                    pass
        return shown

    def names(self, identities) -> dict[str, str]:
        """The name each player last played under, for a list of identities."""
        wanted = [i for i in dict.fromkeys(identities) if i]
        found = {}
        playtime = _open(self.data / "playtime.sqlite3") if wanted else None
        if playtime:
            with closing(playtime):
                for start in range(0, len(wanted), 500):
                    chunk = wanted[start:start + 500]
                    marks = ",".join("?" * len(chunk))
                    try:
                        for identity, name in playtime.execute(
                                f"SELECT identity, name FROM totals WHERE identity IN ({marks}) AND name <> ''"
                                " ORDER BY seconds", chunk):
                            found[identity] = name
                    except sqlite3.Error:
                        pass
        return found

    def matches(self, limit: int = 20, server: str = "") -> list[dict]:
        """The games the bot has recorded, newest first."""
        links = _open(self.data / "account_links.sqlite3")
        if not links:
            return []
        with closing(links):
            try:
                rows = links.execute(
                    "SELECT m.server, m.started, m.ended, m.name, n.number FROM combat_matches m"
                    " LEFT JOIN combat_match_numbers n ON n.server = m.server AND n.started = m.started"
                    " WHERE ? = '' OR m.server = ? ORDER BY m.started DESC LIMIT ?",
                    (server, server, limit)).fetchall()
            except sqlite3.Error:
                return []
        return [{"server": s, "started": _unix(start), "ended": _unix(end), "name": name or "", "number": number}
                for s, start, end, name, number in rows]

    def kills(self, limit: int = 50, server: str = "") -> list[dict]:
        """The newest kills, without anyone's position. A kill by the AI or the world has no killer."""
        links = _open(self.data / "account_links.sqlite3")
        if not links:
            return []
        with closing(links):
            try:
                rows = links.execute(
                    "SELECT server, occurred, killer, victim, relation, distance, damage_type FROM combat_events"
                    " WHERE ? = '' OR server = ? ORDER BY occurred DESC LIMIT ?", (server, server, limit)).fetchall()
            except sqlite3.Error:
                return []
        named = self.names([r[2] for r in rows] + [r[3] for r in rows])
        return [{"server": s, "at": _unix(at), "killer": killer if killer and killer != victim else None,
                 "killer_name": named.get(killer, "") if killer and killer != victim else "",
                 "victim": victim, "victim_name": named.get(victim, ""),
                 "kind": "suicide" if killer and killer == victim else "teamkill" if relation == "TK" else "kill",
                 "distance": round(distance) if distance is not None else None, "damage": damage or ""}
                for s, at, killer, victim, relation, distance, damage in rows]

    def health(self, identity: str = "") -> dict:
        """What the panel finds in the bot's data folder, errors and all, for when
        the numbers look wrong: the panel's own pages hide a failed read."""
        report = {"folder": str(self.data.resolve()), "files": [], "player": None}
        for name in ("playtime.sqlite3", "account_links.sqlite3"):
            path = self.data / name
            entry = {"name": name, "exists": path.is_file(), "size": 0, "modified": 0, "wal": 0,
                     "check": "", "tables": [], "error": ""}
            report["files"].append(entry)
            if not entry["exists"]:
                continue
            stat = path.stat()
            entry["size"], entry["modified"] = stat.st_size, int(stat.st_mtime)
            wal = path.with_name(name + "-wal")
            entry["wal"] = wal.stat().st_size if wal.is_file() else 0
            try:
                db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
            except sqlite3.Error as exc:
                entry["error"] = str(exc)
                continue
            with closing(db):
                try:
                    entry["check"] = "; ".join(r[0] for r in db.execute("PRAGMA quick_check").fetchall()[:5])
                    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"):
                        entry["tables"].append((table, db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]))
                except sqlite3.Error as exc:
                    entry["error"] = str(exc)
        if identity:
            found = {}
            for name, sql in (("playtime.sqlite3", "SELECT server, seconds, name FROM totals WHERE identity = ?"),
                              ("playtime.sqlite3", "SELECT milliseconds FROM global_time WHERE identity = ?"),
                              ("account_links.sqlite3",
                               "SELECT player_kills, deaths, teamkills FROM combat_totals WHERE identity = ?"),
                              ("account_links.sqlite3", "SELECT discord_id FROM account_links WHERE identity = ?")):
                db = _open(self.data / name)
                if db is None:
                    found[sql] = "file missing"
                    continue
                with closing(db):
                    try:
                        found[sql] = repr(db.execute(sql, (identity,)).fetchall())
                    except sqlite3.Error as exc:
                        found[sql] = f"error: {exc}"
            report["player"] = found
        return report

    def discord_of(self, identity: str) -> str:
        """The Discord account (its ID) this game account is linked to through the bot, or ""."""
        links = _open(self.data / "account_links.sqlite3")
        if not links:
            return ""
        with closing(links):
            found = _one(links, "SELECT discord_id FROM account_links WHERE identity = ?", identity)
        return str(found[0]) if found else ""

    def member(self, discord_id: str) -> dict:
        """{identities: every game account linked to this Discord account, name: their Discord name if the bot
        saw one}."""
        links = _open(self.data / "account_links.sqlite3")
        found = {"identities": [], "name": ""}
        if not links or not str(discord_id).isdigit():
            return found
        with closing(links):
            try:
                found["identities"] = [r[0] for r in links.execute(
                    "SELECT identity FROM account_links WHERE discord_id = ? ORDER BY linked_at", (int(discord_id),))]
            except sqlite3.Error:
                pass
            name = _one(links, "SELECT discord_name FROM link_requests WHERE discord_id = ? AND discord_name <> ''"
                               " ORDER BY created DESC LIMIT 1", int(discord_id))
            found["name"] = name[0] if name else ""
        return found

    def standings(self, kind: str = "weekly") -> dict | None:
        """Every linked player's kills and deaths, the same standings the bot posts in Discord:
        kills first, then fewer deaths. "weekly" resets every Monday; "lifetime" is every game
        recorded. None when the bot's data isn't here."""
        hit = self._boards.get(kind)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
        board = None
        links = _open(self.data / "account_links.sqlite3")
        if links:
            with closing(links):
                try:
                    guild = _one(links, "SELECT guild FROM account_links GROUP BY guild ORDER BY COUNT(*) DESC LIMIT 1")
                    start = EVER if kind == "lifetime" else week_start()
                    rows = window_standings(links, guild[0], start) if guild else []
                    board = {"kind": kind, "week": f"{start:%d %b}", "players": len(rows), "rows": [
                        {"name": name or self._game_name(links, guild[0], member), "kills": kills, "deaths": deaths}
                        for member, kills, deaths, name in rows]}
                except sqlite3.Error:
                    board = None
        self._boards[kind] = (time.monotonic(), board)
        return board

    def weekly_board(self, limit: int = 10) -> dict | None:
        """This week's standings, trimmed to the first few places for the home page."""
        board = self.standings("weekly")
        return None if board is None else {**board, "rows": board["rows"][:limit]}

    def _game_name(self, links, guild, member) -> str:
        identities = [r[0] for r in links.execute(
            "SELECT identity FROM account_links WHERE guild = ? AND discord_id = ?", (guild, member))]
        playtime = _open(self.data / "playtime.sqlite3") if identities else None
        if playtime:
            with closing(playtime):
                marks = ",".join("?" * len(identities))
                found = _one(playtime, f"SELECT name FROM totals WHERE identity IN ({marks}) AND name <> ''"
                                       " ORDER BY seconds DESC LIMIT 1", *identities)
                if found:
                    return found[0]
        return "Unknown player"

    def search(self, text: str, limit: int = 50) -> list[dict]:
        """Players the bot has recorded, by name or identity, most played first."""
        playtime = _open(self.data / "playtime.sqlite3")
        if not playtime:
            return []
        like = f"%{text}%"
        with closing(playtime):
            try:
                rows = playtime.execute(
                    "SELECT identity, MAX(name), SUM(seconds) AS total FROM totals"
                    " WHERE name LIKE ? OR identity LIKE ? GROUP BY identity ORDER BY total DESC LIMIT ?",
                    (like, like, limit)).fetchall()
            except sqlite3.Error:
                return []
        return [{"identity": i, "name": n or i} for i, n, _ in rows]
