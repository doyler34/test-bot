import asyncio
import json
import logging
import math
import os
import re
import shutil
import tarfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import PanelConfig, ServerConfig
from . import alerts as alert_colours, archive, attacks, campaign_save, carried, loadouts, memory, monitor, netcheck
from . import rotation as rotations, save_checks, save_history
from collections import Counter
from .alerts import Alerts
from .connections import LogReader
from .db import PanelDB, now
from .rcon import RconClient, RconError, RconReply
from bot.discord import welcome_doc
from bot.discord.ban_roles import length_text
from .suspicion import DEFAULTS, Detector, check_settings
from .resend_watch import ResendWatch
from .tk_burst import IGNORED_DAMAGE, TkBurst

AMP_SYNC_SECONDS = 30       # how often the servers (home page cards) are matched to AMP's instance list

# How much of the log end a crash report shows: enough to see what went wrong, short enough for Discord.
CRASH_LINES = 25
CRASH_CHARS = 3200


def last_log_lines(log_dir, lines=CRASH_LINES):
    """The end of the newest console.log under a server's log folder, trimmed to fit a staff alert."""
    folders = LogReader(log_dir).folders()
    if not folders:
        return ""
    try:
        with open(folders[-1] / "console.log", "rb") as log:
            log.seek(0, 2)
            log.seek(max(log.tell() - 65536, 0))
            text = log.read().decode("utf-8", "replace")
    except OSError:
        return ""
    tail = [line.rstrip()[:160] for line in text.splitlines()[-lines:]]
    while tail and len("\n".join(tail)) > CRASH_CHARS:
        tail.pop(0)
    return "\n".join(tail).replace("```", "'" * 3)


PLAYER_ROW = re.compile(r"\d+\s*;\s*[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}\s*;")

log = logging.getLogger("panel.servers")

UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
POWER_RCON = ("restart_mission", "shutdown")
POWER_SERVICE = ("start", "stop", "restart")
# Only act on what happened just now, never on old log lines read back after a restart.
AUTO_FRESH = 300
# How often to look for a new autosave to read loadouts from.
LOADOUT_POLL = 60
AUTO_KICK_GAP = 600
# After a stacked-loadout kick, a save this many seconds later that still has the loadout earns the ban.
STACK_RETRY = 300
# A warned player's next teamkill this close, by bullet or similar, earns an automatic ban.
WARNED_METRES = 100
WARNED_BAN = 10 * 3600
# Explosions and crashes: a car blast can't be told from a grenade in the log, so none of them count.
WARNED_SKIP = {"EXPLOSIVE", "FRAGMENTATION", "INCENDIARY", "COLLISION"}


def warned_teamkill(event) -> bool:
    """A teamkill by a person, within 100 m, that wasn't an explosion or a crash."""
    if event.get("kind") != "teamkill" or not event.get("killer") or event.get("by_ai"):
        return False
    if event.get("damage") in WARNED_SKIP:
        return False
    metres = event.get("distance")
    if metres is None and event.get("killer_at") and event.get("victim_at"):
        metres = math.dist(event["killer_at"], event["victim_at"])
    return metres is not None and metres <= WARNED_METRES


def valid_identity(text: str) -> bool:
    return re.fullmatch(UUID, text or "") is not None


def clean(text: str, limit=200) -> str:
    return " ".join(str(text).split())[:limit]


def parse_players(output: str) -> list[dict]:
    players = []
    for line in output.splitlines():
        match = re.match(r"^\s*#?(\d+)\b[\s;:,|.)-]*(.*)$", line)
        if not match:
            continue
        rest = match.group(2)
        identity = re.search(UUID, rest)
        name = re.sub(UUID, " ", rest) if identity else rest
        name = clean(name.strip(" \t;:,|-"), 64)
        if not name:
            continue
        players.append({"id": match.group(1), "name": name,
                        "identity": identity.group(0).lower() if identity else ""})
    return players


@dataclass
class ServerState:
    config: ServerConfig
    client: RconClient | None = None
    online: bool = False
    error: str = ""
    players: list = field(default_factory=list)
    raw_players: str = ""
    updated: int = 0
    online_since: int = 0
    pid: int = 0
    memory: int = 0
    process_age: int = 0
    fresh: int = 0
    check: dict | None = None
    ping_ms: int = 0
    fps: float = 0.0
    fps_at: int = 0
    expected_until: int = 0
    last_sample: int = 0
    was_online: bool | None = None
    detector: Detector = field(default_factory=Detector)
    recent: dict = field(default_factory=dict)
    running: dict = field(default_factory=dict)
    tk_burst: TkBurst = field(default_factory=TkBurst)
    # Gunfire teamkills only, for the automatic kick and ban.
    tk_gunfire: TkBurst = field(default_factory=TkBurst)
    punished: dict = field(default_factory=dict)
    # Stacked saved loadouts this game: {identity: {'alerted', 'kicked', 'banned'}}, cleared when the game changes.
    loadout_game: int = 0
    loadout_flags: dict = field(default_factory=dict)
    # Live kills for the autosave checks, (at, killer identity, kind, damage), the last 12 hours.
    kill_log: list = field(default_factory=list)
    # Autosave check alerts already sent this game, and the vehicles wrecked at their own main base.
    save_game: int = 0
    save_alerted: set = field(default_factory=set)
    home_wrecks: list = field(default_factory=list)
    evasion_alerted: dict = field(default_factory=dict)
    # Players on now whose ban evasion check has run this time they're on.
    evasion_checked: set = field(default_factory=set)
    # The side each player last joined in the log, for the players-per-side chart.
    sides: dict = field(default_factory=dict)
    admins: list = field(default_factory=list)
    # Since the last Monitor reading: disconnects by reason, and script errors.
    disconnects: Counter = field(default_factory=Counter)
    errors: int = 0
    cpu_ticks: dict | None = None
    sock_drops: dict | None = None
    # The game program found by its folder, for servers without a service set.
    found_pid: int = 0
    unreachable: int = 0
    query: dict = field(default_factory=dict)
    # When each player now on was first seen.
    joined: dict = field(default_factory=dict)
    # A rotation is being loaded: the server is stopping, swapping saves or starting.
    rotating: bool = False


# How often the Monitor page gets a reading.
MONITOR_SECONDS = 15
# A ban or unban the game answers with one of these did not take. It is tried again after this long, not every poll.
GAME_REFUSED = re.compile(r"\b(fail(ed|ure)?|error|invalid|unknown|not found|cannot|can't|unable|denied)\b", re.I)
REFUSED_RETRY = 600
# Unanswered outside checks in a row before it counts as unreachable.
UNREACHABLE_AFTER = 4
# Failed logins from one address, within ATTACK_WINDOW seconds, that count as an attack.
ATTACK_LOGINS = 10
ATTACK_WINDOW = 600
# A saved game log is deleted after this long, as kills are; the game stays listed with its numbers.
ARCHIVE_DAYS = 180
KILL_LOG_SECONDS = 12 * 3600
# After game over the end screen shows for a while, then the game loads a fresh map by itself; a rotation is loaded
# in between.
ROTATE_AFTER = 40
# How long a stopping server gets to write its last save and close.
STOP_WAIT = 180
# The postgame reset script restarts the server within a couple of minutes of game over; after this long the
# rotation it copied in should be the game's save.
RESET_SETTLE = 180


class ServerManager:
    def __init__(self, config: PanelConfig, db: PanelDB, client_factory=RconClient, sampler=memory.sample_service,
                 alerts: Alerts | None = None):
        self.config = config
        self.db = db
        self.alerts = alerts or Alerts(config.discord_webhook)
        self.client_factory = client_factory
        self.sampler = sampler
        self.settle = memory.SETTLE_SECONDS
        self.box_total = memory.box_total()
        self.resends = ResendWatch()
        self.states = {s.id: ServerState(s, detector=Detector(config.suspicion)) for s in config.servers}
        self._tasks: list[asyncio.Task] = []
        self._stopping = False
        self._ip_kicked: dict[str, int] = {}
        self._refused_at: dict[tuple[int, str], int] = {}
        self._ban_lock = asyncio.Lock()
        self._config_admins: dict[str, tuple] = {}
        # Starts or stops a server through AMP: async (state, "start" | "stop"), set by the web app.
        self.amp_power = None
        # AMP (panel.amp.Amp) and the instances folder, set by the web app: the servers then follow AMP
        self.amp = None
        self.instances_root = None
        self._state_tasks: dict[str, list[asyncio.Task]] = {}

    def start(self):
        for state in list(self.states.values()):
            self._start_state(state)
        if any(s.config.service for s in self.states.values()):
            self._tasks.append(asyncio.create_task(self._watch_memory()))
        self._tasks.append(asyncio.create_task(self._watch_monitor()))
        self._tasks.append(asyncio.create_task(self._watch_attacks()))
        self._tasks.append(asyncio.create_task(self._maintain()))
        if self.amp and self.instances_root:
            self._tasks.append(asyncio.create_task(self._watch_amp()))

    def _start_state(self, state: ServerState):
        tasks = self._state_tasks.setdefault(state.config.id, [])
        if state.config.configured:
            tasks.append(asyncio.create_task(self._run(state)))
        else:
            state.error = ("RCON is not set up in this server's serverconfig.json" if state.config.amp_instance
                           else "RCON is not set up in panel.local.json")
        if state.config.log_dir:
            tasks.append(asyncio.create_task(self._watch_logs(state)))
            tasks.append(asyncio.create_task(self._watch_loadouts(state)))
        self._tasks.extend(tasks)

    def add_server(self, config: ServerConfig) -> ServerState:
        """A server that wasn't there when the panel started (a new AMP instance)."""
        state = ServerState(config, detector=Detector(self.config.suspicion))
        self.states[config.id] = state
        self._start_state(state)
        log.info("server %s added (AMP instance %s)", config.id, config.amp_instance)
        return state

    async def remove_server(self, server_id: str):
        """Stops watching a server and drops it (its AMP instance was deleted)."""
        state = self.states.pop(server_id, None)
        tasks = self._state_tasks.pop(server_id, [])
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=2)
        self._tasks = [t for t in self._tasks if t not in tasks]
        if state and state.client:
            state.client.close()
        log.info("server %s removed (no AMP instance any more)", server_id)

    async def sync_amp(self):
        """One pass of following AMP. AMP not answering changes nothing, so a hiccup never hides servers."""
        from . import amp_cards
        try:
            instances = await self.amp.instances()
        except Exception as exc:
            log.warning("AMP instance list not read, servers left as they are: %s", exc)
            return
        add, drop = await asyncio.to_thread(amp_cards.plan, self.states, instances, Path(self.instances_root))
        for server_id in drop:
            await self.remove_server(server_id)
        for config in add:
            self.add_server(config)

    async def _watch_amp(self):
        while not self._stopping:
            try:
                await self.sync_amp()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("following AMP's instances failed")
            await asyncio.sleep(AMP_SYNC_SECONDS)

    async def stop(self):
        # On 3.11 a cancel that lands as a wait_for finishes can be swallowed,
        # so the loops also check _stopping and we keep cancelling until they end.
        self._stopping = True
        while self._tasks:
            for task in self._tasks:
                task.cancel()
            _, pending = await asyncio.wait(self._tasks, timeout=1)
            self._tasks = list(pending)
        for state in list(self.states.values()):
            if state.client:
                state.client.close()
        await self.alerts.close()

    async def _run(self, state: ServerState):
        delay = 5
        while not self._stopping:
            try:
                if not (state.client and state.client.connected):
                    await self._connect(state)
                    delay = 5
                await self.refresh_players(state)
                await self.sync_bans(state)
                await self.enforce_ip_bans(state)
                await asyncio.sleep(self.config.poll_seconds)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if state.online:
                    log.warning("%s went offline: %s", state.config.id, exc)
                self._offline(state, exc)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)

    async def _watch_memory(self):
        while not self._stopping:
            for state in list(self.states.values()):
                if state.config.service:
                    try:
                        await self.refresh_memory(state)
                    except Exception:
                        log.exception("memory check failed for %s", state.config.id)
            await asyncio.sleep(self.config.poll_seconds)

    async def _watch_monitor(self, proc_root="/proc"):
        before = await asyncio.to_thread(monitor.read_box, proc_root)
        due = time.monotonic()
        beat = 0
        while not self._stopping:
            # Keep to the beat: a slow outside check mustn't push every later reading back.
            due += MONITOR_SECONDS
            await asyncio.sleep(max(due - time.monotonic(), 0))
            try:
                after = await asyncio.to_thread(monitor.read_box, proc_root)
                rates = monitor.box_rates(before, after)
                self.db.add_box_sample(rates)
                self.resend_alert(rates, after["at"])
                before = after
                if beat % 4 == 0:
                    await self.find_programs(proc_root)
                beat += 1
                await asyncio.gather(*(self.monitor_server(state, proc_root) for state in list(self.states.values())))
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("monitor reading failed")

    def resend_alert(self, rates, at):
        """Tells staff when TCP resends jump, so a short outage on the way out isn't only found afterwards."""
        jump = self.resends.feed(rates.get("tcp_retrans"), at)
        if not jump:
            return
        text = (f"TCP resends jumped to {jump['peak']:.0f} a minute (usually about {jump['usual']:.0f}). "
                "Packets leaving the box are being lost on the way out, which can show up as ping spikes and "
                "rubber-banding for players. The box itself is not the cause. If it keeps happening, tell the host.")
        self.db.add_staff_alert("", int(at), "Network: packets being lost on the way out", text)

    async def _watch_attacks(self, reader=None):
        reader = reader or attacks.Reader()
        self.attack_reader = reader
        reported: dict[str, float] = {}
        while not self._stopping:
            try:
                await self.check_attacks(reader, reported)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("reading failed logins failed")
            await asyncio.sleep(30)

    async def check_attacks(self, reader, reported):
        """Stores new failed logins and reports any address that's hammering a login."""
        found = await asyncio.to_thread(reader.read)
        if found:
            self.db.add_attempts(found)
        since = now() - ATTACK_WINDOW
        recent = {row["ip"] for row in self.db.all("SELECT DISTINCT ip FROM login_attempts WHERE at >= ?", since)}
        for ip in recent:
            if time.monotonic() - reported.get(ip, -1e9) < 3600:
                continue
            row = self.db.attempts_from(ip, since)
            if row["n"] >= ATTACK_LOGINS:
                reported[ip] = time.monotonic()
                users = ", ".join(u for u in (row["users"] or "").split(",") if u)[:200]
                self.alerts.send(f"Login attack on {row['sources'].replace(',', ' and ')}",
                                 f"{row['n']} failed logins from {ip} in the last {ATTACK_WINDOW // 60} minutes."
                                 + (f"\nTried: {users}" if users else "")
                                 + "\nLook it up and see everything it tried under Data → Login attacks in the panel.",
                                 alert_colours.RED)

    async def find_programs(self, proc_root="/proc"):
        """Matches running game programs to servers that have no service set."""
        missing = [st for st in self.states.values() if not st.config.service]
        if not missing:
            return
        games = await asyncio.to_thread(netcheck.find_games, proc_root)
        found = netcheck.match_games([(st.config.id, st.config.name, 0, None) for st in missing],
                                     {st.config.id: st.config.log_dir for st in missing}, games)
        for st in missing:
            st.found_pid = found.get(st.config.id) or 0

    async def monitor_server(self, state: ServerState, proc_root="/proc"):
        """One Monitor reading for one server."""
        row = {"players": len(state.players) if state.online else None, "rss": state.memory or None,
               "fps": state.fps if state.fps_at and now() - state.fps_at < 120 else None,
               "disconnects": sum(state.disconnects.values()), "errors": state.errors,
               "reasons": json.dumps(dict(state.disconnects)) if state.disconnects else None}
        state.disconnects, state.errors = Counter(), 0
        if state.online:
            on = Counter(state.sides.get(p.get("identity")) for p in state.players if p.get("identity"))
            row.update(side_us=on["US"], side_ussr=on["USSR"], side_fia=on["FIA"])
        pid = state.pid or state.found_pid
        ticks = monitor.read_process(pid, proc_root) if pid else None
        row["proc_cpu"] = monitor.process_cpu(state.cpu_ticks, ticks) \
            if state.cpu_ticks and ticks and state.cpu_ticks.get("pid") == pid else None
        row["threads"] = ticks["threads"] if ticks else None
        state.cpu_ticks = {**ticks, "pid": pid} if ticks else None
        if not state.memory and pid:
            sample = memory.process_memory(pid, proc_root)
            row["rss"] = sample["rss"] if sample else None
        # Packets the kernel threw away on the game's own UDP ports, per minute.
        sockets = netcheck.game_sockets(pid, proc_root) if pid else None
        reading = {"pid": pid, "at": time.monotonic(), "drops": sum(x["drops"] for x in sockets)} if sockets else None
        last = state.sock_drops
        if reading and last and last["pid"] == reading["pid"] and reading["at"] > last["at"]:
            row["sock_drops"] = round(max(reading["drops"] - last["drops"], 0) * 60 / (reading["at"] - last["at"]), 1)
        state.sock_drops = reading
        if state.config.query_host and state.config.query_port:
            state.query = await monitor.query(state.config.query_host, state.config.query_port)
            row["query_ok"] = 1 if state.query["ok"] else 0
            row["query_ms"] = state.query.get("ms")
            self.reachability(state)
        self.db.add_server_sample(state.config.id, row)

    def reachability(self, state: ServerState):
        """Says so when the server is running but the outside can't reach it,
        and again when it can."""
        running = state.online or state.pid
        if state.query["ok"] or not running:
            if state.unreachable >= UNREACHABLE_AFTER:
                self.db.add_event(state.config.id, "online", "reachable from outside again")
                self.alerts.send(f"{state.config.name} is reachable again",
                                 "The server browser can see it again.", alert_colours.GREEN)
            state.unreachable = 0
            return
        state.unreachable += 1
        if state.unreachable == UNREACHABLE_AFTER:
            why = state.query.get("error", "")
            self.db.add_event(state.config.id, "offline", f"running but not answering from outside ({why})")
            self.alerts.send(f"{state.config.name} can't be reached",
                             f"The server is running, but its query port hasn't answered for a minute ({why}). "
                             "Players probably can't see or join it: check the port and the network.",
                             alert_colours.RED)

    async def _watch_logs(self, state: ServerState):
        reader = LogReader(state.config.log_dir)
        archived = 0
        while not self._stopping:
            try:
                await self.read_logs(state, reader)
                if now() - archived > 3600:
                    archived = now()
                    await self.archive_logs(state, reader)
                    self.forget_gone_logs(state, reader)
            except Exception:
                log.exception("reading logs failed for %s", state.config.id)
            await asyncio.sleep(self.config.poll_seconds)

    async def _watch_loadouts(self, state: ServerState):
        """After each autosave: every player's saved loadout, counted for those on the server."""
        while not self._stopping:
            try:
                await self.read_loadouts(state)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("reading loadouts failed for %s", state.config.id)
            try:
                await self.record_save(state)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("keeping the autosave failed for %s", state.config.id)
            await asyncio.sleep(LOADOUT_POLL)

    async def read_loadouts(self, state: ServerState):
        found = campaign_save.newest(state.config.log_dir)
        if not found or found[1] <= self.db.loadout_save_read(state.config.id) or self.db.path == ":memory:":
            return
        cache = Path(self.db.path).parent / "prefab_names.json"
        names = await asyncio.to_thread(loadouts.names, loadouts.pak_dir(state.config.log_dir), cache)
        data = await asyncio.to_thread(found[0].read_bytes)
        people = await asyncio.to_thread(loadouts.players, data)
        holding = await asyncio.to_thread(carried.read, data) or {}
        rows, stacked = [], []
        for identity, person in people.items():
            if not person["loadout"]:
                continue
            items = loadouts.tree(person["loadout"], names)
            rows.append({"identity": identity, "side": person["side"], "kit": loadouts.fingerprint(items),
                         "title": loadouts.title(items), "loadout": json.dumps(items)})
        for identity, body in holding.items():
            stacked.append((identity, loadouts.stacked_carried(body["items"], names), self.spawn_kit(
                people.get(identity), body["prefab"], names), "/FIA/" in names.get(body["prefab"], "")))
        online = {p.get("identity") for p in state.players if p.get("identity")}
        self.db.add_loadouts(state.config.id, found[1], rows, online)
        await self.stacked_loadouts(state, found[1], found[2], stacked, online)

    async def record_save(self, state: ServerState):
        """Keep what a new autosave says about the game, so later checks can compare one save with the next."""
        found = campaign_save.newest(state.config.log_dir) if state.config.log_dir else None
        last = self.db.last_save_point(state.config.id)
        if not found or (last and found[1] <= last["saved"]):
            return
        read = await asyncio.to_thread(save_history.read, found[0])
        if read is None:
            return
        game = found[2] or found[1]
        loose, snapshot = save_history.snapshot(read)
        before = self.db.save_state(state.config.id, game, last["saved"]) if last and last["game"] == game else None
        self.db.add_save(state.config.id, game, found[1], loose, snapshot)
        if before:
            self.save_checks(state, game, last["saved"], found[1], before, snapshot)

    def save_checks(self, state: ServerState, game: int, was: int, saved: int, before: dict, after: dict):
        """The exploit checks over two autosaves in a row. Each finding goes to the staff channel and the
        live feed once a game; none of them kicks or bans."""
        settings = self.staff_alert_settings()
        if state.save_game != game:
            state.save_game, state.save_alerted, state.home_wrecks = game, set(), []
        kills = Counter(k for at, k, kind, _ in state.kill_log if was - 30 <= at <= saved + 30)
        roadkills = Counter(k for at, k, kind, damage in state.kill_log
                            if kind == "teamkill" and damage == "COLLISION" and at >= game)
        online = {p["identity"]: p["name"] for p in state.players if p.get("identity")}

        def name(identity):
            known = None if identity in online else self.db.player(identity)
            return online.get(identity) or (known["name"] if known else identity[:8])
        found = save_checks.run(before, after, saved - was, settings, name, kills,
                                self.db.game_vehicles(state.config.id, game) if settings["vehicle_on"] else {},
                                roadkills, state.home_wrecks)
        for title, once, text in found:
            if once in state.save_alerted:
                continue
            state.save_alerted.add(once)
            self.db.add_staff_alert(state.config.id, saved, f"{title} on {state.config.name}", text)
            self.db.add_feed(state.config.id, "sus", text.replace("**", ""))

    @staticmethod
    def spawn_kit(person, character_prefab, names):
        """(scopes, morphine) in the saved loadout, only if the character on the field spawned from it: an item
        still as it spawned is saved without its name, so the loadout is the only way to see those. A loadout
        saved earlier on another side, or one they didn't spawn with, says nothing about what they carry."""
        loadout = (person or {}).get("loadout")
        if not loadout or not character_prefab or loadouts.arsenal_prefab(loadout) != character_prefab:
            return 0, 0
        return loadouts.stacked(loadouts.tree(loadout, names))

    async def stacked_loadouts(self, state: ServerState, saved: int, game: int, counted, online):
        """Players with more scopes or morphine than the Staff alerts page allows (the supplies refund glitch),
        counted from what their character carries in the save, or the loadout it spawned from where that's more:
        one staff alert per player per game, then the automatic kick and/or ban if switched on.
        With both on, the first time is a kick, and a save made STACK_RETRY after it that still has them over
        is a ban. Someone who has left can't be kicked, so with the ban on they're banned.
        FIA pick their kit up off the field, so they only get the alert, never the kick or ban.
        `counted` is [(identity, (carried scopes, morphine), (spawn loadout scopes, morphine), playing FIA)]."""
        settings = self.staff_alert_settings()
        if state.loadout_game != game:
            state.loadout_game, state.loadout_flags = game, {}
        scope_limit, morphine_limit = settings["loadout_scopes"], settings["loadout_morphine"]
        for identity, holding, kit, fia in counted:
            scopes, morphine = max(holding[0], kit[0]), max(holding[1], kit[1])
            if scopes <= scope_limit and morphine <= morphine_limit:
                continue
            player = next((p for p in state.players if p.get("identity") == identity), None)
            known = self.db.player_names(identity)
            name = (player or {}).get("name") or (known[0]["name"] if known else identity)
            # Each count over its limit is named with where it came from, carried or the spawn loadout.
            carried_over, kit_over = [], []
            for label, carried, spawned, limit in (("scopes", holding[0], kit[0], scope_limit),
                                                   ("morphine", holding[1], kit[1], morphine_limit)):
                if max(carried, spawned) > limit:
                    (carried_over if carried >= spawned else kit_over).append(f"{max(carried, spawned)} {label}")
            what = " and ".join(p for p in (f"is carrying {' and '.join(carried_over)}" if carried_over else "",
                                            f"spawned with a loadout of {' and '.join(kit_over)}" if kit_over else "")
                                if p)
            why = " and ".join(p for p in (f"carrying {' and '.join(carried_over)}" if carried_over else "",
                                           f"spawning with a loadout of {' and '.join(kit_over)}" if kit_over else "")
                               if p)
            flag = state.loadout_flags.setdefault(identity, {"alerted": False, "kicked": 0, "banned": False})
            if not flag["alerted"]:
                flag["alerted"] = True
                text = (f"**{name}** {what} on {state.config.name} (limits {scope_limit} scopes, "
                        f"{morphine_limit} morphine). Most likely the supplies refund glitch.")
                if fia:
                    text += " Playing FIA, so alert only: check whether they hand it in for supplies."
                if settings["loadout_on"]:
                    self.db.add_staff_alert(state.config.id, now(), f"Stacked loadout on {state.config.name}", text)
                self.db.add_feed(state.config.id, "sus", text.replace("**", ""))
            if fia or flag["banned"] or identity in self.staff_ids() or self.db.active_ban(identity):
                continue
            # With RCON down the player list is empty, so everyone would look like they'd left and be banned.
            if not state.online:
                continue
            kick_on, ban_on, here = settings["loadout_kick"], settings["loadout_ban"], player is not None
            if ban_on and (not kick_on or not here or (flag["kicked"] and saved - flag["kicked"] >= STACK_RETRY)):
                seconds = settings["loadout_ban_length"]
                ban = self.db.ban(self.db.add_ban(identity, name, "Stacked loadout, supplies refund glitch (automatic ban)",
                                                  "Automatic", now() + seconds if seconds else None))
                await self.push_ban(ban)
                await self.kick_everywhere(identity)
                flag["banned"] = True
                length = f"for {length_text(seconds)}" if seconds else "permanently"
                title, text = f"Auto-banned on {state.config.name}", f"**{name}** was banned {length} for {why}."
            elif kick_on and here and (not flag["kicked"] or saved - flag["kicked"] >= STACK_RETRY):
                try:
                    await self.kick(state.config.id, player["id"])
                except RconError as exc:
                    log.warning("Automatic kick failed on %s: %s", state.config.id, exc)
                    continue
                flag["kicked"] = now()
                title, text = f"Auto-kicked on {state.config.name}", f"**{name}** was kicked for {why}."
            else:
                continue
            action = "ban" if flag["banned"] else "kick"
            self.db.log("Automatic", f"auto {action}", state.config.id, name, text.replace("**", ""))
            self.db.add_staff_alert(state.config.id, now(), title, text)
            self.db.add_feed(state.config.id, "sus", text.replace("**", ""))
            self.alerts.send(title, text, alert_colours.RED, [("Identity", identity)])

    async def _maintain(self):
        """Once an hour, for every server at once: old rows out of the database and old saved logs off the disk.
        The audit log is kept for good."""
        while not self._stopping:
            try:
                self.prune()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("clearing out old data failed")
            await asyncio.sleep(3600)

    def prune(self):
        self.db.prune_connections()
        self.db.prune_feed()
        self.db.prune_incidents()
        self.db.prune_kills()
        self.db.prune_memory()
        self.db.prune_events()
        self.db.prune_staff_alerts()
        self.db.prune_save_history()
        for row in self.db.old_archives(now() - ARCHIVE_DAYS * 86400):
            try:
                Path(row["path"]).unlink(missing_ok=True)
            except OSError as exc:
                log.warning("Couldn't delete %s: %s", row["path"], exc)
                continue
            self.db.archive_deleted(row["server"], row["folder"])

    def forget_gone_logs(self, state: ServerState, reader: LogReader):
        """How far each log was read, for logs that have since been deleted. Nothing is
        forgotten while the log folder can't be read, or every log would be read again."""
        if not reader.folders():
            return
        gone = [path for path in self.db.log_positions(state.config.id) if not os.path.exists(path)]
        self.db.forget_positions(state.config.id, gone)
        for path in gone:
            reader.files.pop(path, None)

    async def read_logs(self, state: ServerState, reader: LogReader):
        positions = self.db.log_positions(state.config.id)
        events, moved = await asyncio.to_thread(reader.scan, positions)
        for event in events:
            if event["kind"] == "fps" and event["at"] >= state.fps_at:
                state.fps, state.fps_at = event["fps"], event["at"]
            elif event["kind"] == "disconnect":
                state.disconnects[event["reason"]] += 1
            elif event["kind"] == "error":
                state.errors += 1
        if moved:
            self.db.add_connections(state.config.id, events, moved)
            self.db.add_kills(state.config.id, archive.kill_rows(events))
            # Don't wait for the next player list: a join from a banned IP is dealt with as it's read.
            for event in events:
                if event.get("kind", "identity") == "identity" and event.get("ip") and now() - event["at"] < 300:
                    await self.ban_for_banned_ip(state, event["identity"], event["name"])
        for action in self.check(state, events) + self.mass_teamkills(state, events):
            await self.auto_punish(state, *action)
        if any(e["kind"] == "gameover" and now() - e["at"] < AUTO_FRESH for e in events):
            self.game_over(state)
        for event in events:
            if warned_teamkill(event) and now() - event["at"] < AUTO_FRESH:
                await self.ban_warned(state, event)

    def check(self, state: ServerState, events) -> list:
        """Runs the cheating checks over new log lines; AP mine spam also goes to the staff channel.
        Returns who's reached an automatic kick or ban."""
        settings = self.staff_alert_settings()
        state.detector.s.update(self.sus_settings(), mine_kills=settings["mines"])
        state.kill_log = [k for k in state.kill_log if now() - k[0] < KILL_LOG_SECONDS]
        state.kill_log += [(e["at"], e["killer"], e["kind"], e.get("damage") or "") for e in events
                           if e.get("kind") in ("kill", "teamkill") and e.get("killer")]
        state.sides.update({e["identity"]: e["faction"] for e in events if e.get("kind") == "side" and e.get("identity")})
        before = state.detector.game
        flags = [f for event in events for f in state.detector.feed(event)]
        if state.detector.game != before:
            # The tallies start again each game, so last game's running lines mustn't swallow this game's first flag.
            state.running.clear()
        actions = []
        for flag in flags + state.detector.flush(now()):
            self.suspicious(state, flag)
            if not flag.get("mines") or now() - flag["at"] >= 900:
                continue
            if flag.get("first") and settings["mines_on"]:
                self.db.add_staff_alert(state.config.id, flag["at"], f"AP mine spam on {state.config.name}",
                                        flag["text"].replace(flag["name"], f"**{flag['name']}**", 1))
        # The alert counts every mine kill, so staff see who's laying loads of them. The automatic kick
        # and ban count only teammates killed, since mining the enemy is fair play.
        for event in events:
            key = state.detector.mine_owner(event)
            if (event.get("relation") != "TK" or key is None or key.startswith("name:")
                    or now() - event["at"] >= AUTO_FRESH):
                continue
            tally = state.detector.mines.get(key)
            if tally:
                actions.append(("mines", key, event.get("killer_label") or key, tally["tk"], settings))
        return actions

    def sus_settings(self) -> dict:
        """The Sus checks' settings: the defaults, then panel.local.json, then the Sus settings page."""
        row = self.db.discord_doc("sus")
        try:
            saved = json.loads(row["published"]) if row and row["published"] else {}
        except ValueError:
            saved = {}
        return {**DEFAULTS, **self.config.suspicion, **check_settings(saved)[0]}

    def staff_alert_settings(self) -> dict:
        row = self.db.discord_doc("staffalerts")
        try:
            raw = json.loads(row["published"]) if row and row["published"] else welcome_doc.default_staffalerts()
        except ValueError:
            raw = welcome_doc.default_staffalerts()
        return welcome_doc.check_staffalerts(raw)[0]

    def mass_teamkills(self, state: ServerState, events) -> list:
        """Several teamkills by one player in a short time: queue it for the bot's staff channel.
        Returns who's reached an automatic kick or ban."""
        if not any(e["kind"] == "teamkill" for e in events):
            return []
        settings = self.staff_alert_settings()
        acting = settings["tk_kick"] or settings["tk_ban"]
        if not settings["on"] and not acting:
            return []
        actions = []
        for event in events:
            if event.get("damage") in IGNORED_DAMAGE:
                continue
            burst = state.tk_burst.feed(event, settings["count"] if settings["on"] else 0, settings["seconds"], now())
            if burst:
                victims = ", ".join(burst["victims"])
                text = (f"**{burst['name']}** teamkilled {burst['count']} players in {burst['seconds']} seconds: "
                        f"{victims}.")
                self.db.add_staff_alert(state.config.id, burst["at"], f"Mass teamkill on {state.config.name}", text)
            killer = event.get("killer")
            # A mortar or grenade landing on teammates can be an accident, so only gunfire teamkills
            # count towards the automatic kick and ban; the alert still counts them all.
            if event.get("damage") != "KINETIC":
                continue
            state.tk_gunfire.feed(event, 0, settings["seconds"], now())
            if acting and event["kind"] == "teamkill" and killer and now() - event["at"] < AUTO_FRESH:
                actions.append(("tk", killer, event.get("killer_name") or killer, state.tk_gunfire.in_window(killer),
                                settings))
        return actions

    async def ban_warned(self, state: ServerState, event):
        """Bans someone who's been warned and has just teamkilled up close: 10 hours, until an admin has looked."""
        identity = event["killer"]
        warning = self.db.open_warning(identity)
        if not warning or identity in self.staff_ids() or self.db.active_ban(identity):
            return
        name = event.get("killer_name") or warning["name"] or identity
        what = f"teamkilled {event.get('victim_name') or 'someone'}"
        if not self.db.use_warning(warning["id"], f"{what} on {state.config.name}"):
            return
        reason = "Teamkill after a warning (automatic, 10 hours until an admin reviews it)"
        ban = self.db.ban(self.db.add_ban(identity, name, reason, "Automatic", now() + WARNED_BAN))
        self.db.set_warning_ban(warning["id"], ban["id"])
        await self.push_ban(ban)
        await self.kick_everywhere(identity)
        text = (f"**{name}** had a warning from {warning['author']} and {what} on {state.config.name}. "
                f"Banned for 10 hours until an admin has looked at it.")
        self.db.log("Automatic", "auto ban", state.config.id, name, text.replace("**", ""))
        self.db.add_staff_alert(state.config.id, now(), f"Warned player banned on {state.config.name}", text)
        self.db.add_feed(state.config.id, "sus", text.replace("**", ""))

    async def auto_punish(self, state: ServerState, kind, identity, name, count, settings):
        """Kicks or bans someone who's reached the count set on the Staff alerts page. Never an admin."""
        ban_at, kick_at = settings[f"{kind}_ban"], settings[f"{kind}_kick"]
        action = "ban" if ban_at and count >= ban_at else "kick" if kick_at and count >= kick_at else ""
        if not action or identity in self.staff_ids() or self.db.active_ban(identity):
            return
        done = state.punished.get((kind, identity))
        if done and (done[0] == "ban" or (action == "kick" and now() - done[1] < AUTO_KICK_GAP)):
            return
        state.punished[(kind, identity)] = (action, now())
        what = (f"teamkilling {count} players in {settings['seconds']} seconds" if kind == "tk"
                else f"killing {count} teammates with AP mines this game")
        if action == "ban":
            seconds = settings[f"{kind}_ban_length"]
            reason = "Mass teamkilling (automatic ban)" if kind == "tk" else "AP mine spam (automatic ban)"
            ban = self.db.ban(self.db.add_ban(identity, name, reason, "Automatic", now() + seconds if seconds else None))
            await self.push_ban(ban)
            await self.kick_everywhere(identity)
            length = length_text(seconds) if seconds else "permanently"
            title = f"Auto-banned on {state.config.name}"
            text = f"**{name}** was banned {'for ' + length if seconds else length} for {what}."
        else:
            player = next((p for p in state.players if p["identity"] == identity), None)
            if player is None:
                state.punished.pop((kind, identity))
                return
            try:
                await self.kick(state.config.id, player["id"])
            except RconError as exc:
                log.warning("Automatic kick failed on %s: %s", state.config.id, exc)
                state.punished.pop((kind, identity))
                return
            title = f"Auto-kicked on {state.config.name}"
            text = f"**{name}** was kicked for {what}."
        self.db.log("Automatic", f"auto {action}", state.config.id, name, text.replace("**", ""))
        self.db.add_staff_alert(state.config.id, now(), title, text)
        self.db.add_feed(state.config.id, "sus", text.replace("**", ""))
        self.alerts.send(title, text, alert_colours.RED, [("Identity", identity)])

    @property
    def archive_root(self) -> Path:
        return Path(self.config.database).resolve().parent / "log-archive"

    async def archive_logs(self, state: ServerState, reader: LogReader):
        """Packs every finished game's log folder into the panel's archive."""
        done = self.db.archived(state.config.id)
        for folder in reader.folders()[:-1]:
            if folder.name in done or not (folder / "console.log").is_file():
                continue
            dest = self.archive_root / state.config.id / f"{folder.name}.tar.gz"
            try:
                game = await asyncio.to_thread(archive.archive_game, folder, dest)
            except (OSError, tarfile.TarError) as exc:
                log.warning("Couldn't archive %s: %s", folder, exc)
                continue
            self.db.add_archive(state.config.id, folder.name, str(dest), dest.stat().st_size, game)
        # Games archived before the panel kept per-player numbers, kills, kill places or platforms get
        # what they lack, a few at a time, each read once.
        for row in self.db.unread_games(state.config.id):
            try:
                info = Path(row["path"]).stat()
                game = await asyncio.to_thread(archive.read_game, row["path"], row["folder"], info.st_size,
                                               info.st_mtime, ())
            except (OSError, tarfile.TarError, EOFError) as exc:
                log.warning("Couldn't read %s again: %s", row["path"], exc)
                game = {"players": [], "kill_rows": [], "platforms": []}
            if row["no_scores"]:
                self.db.add_game_players(state.config.id, row["folder"], row["started"], game["players"])
            if row["no_kills"] or row["no_places"]:
                self.db.add_kills(state.config.id, game["kill_rows"], row["folder"])
            if row["no_platforms"]:
                self.db.add_platforms(game["platforms"], state.config.id, row["folder"])

    def suspicious(self, state: ServerState, flag: dict):
        """Puts a flag in the live feed; a fresh one also goes to Discord, and a
        burst saves who was on in the last few minutes so repeat faces across
        incidents stand out."""
        text, fields = flag["text"], []
        fresh = now() - flag["at"] < 900
        if flag.get("key") in state.running:
            # A running tally (a teamkiller's total): keep the one line up to date.
            self.db.update_feed(state.running[flag["key"]], text, flag["at"])
            if fresh and flag.get("count") == 10:
                self.alerts.send(f"Suspicious on {state.config.name}", text, alert_colours.GOLD,
                                 [("Identity", flag["identity"])])
            return
        present = [{"identity": i, "name": n} for i, (n, seen) in state.recent.items() if now() - seen <= 300]
        if flag["incident"] and fresh and present:
            incident = self.db.add_incident(state.config.id, flag["at"], text, present)
            repeat = self.db.repeat_suspects(incident, skip=self.staff_ids())
            if repeat:
                text += " At more incidents than their playtime explains: " + ", ".join(
                    f"{r['name']} ({r['times']} times{', ' + format(r['lift'], '.1f') + 'x normal' if r['lift'] else ''})"
                    for r in repeat[:5]) + "."
                fields = [(r["name"], f"{r['identity']}\n{r['times']} incidents in {r['hours']:.0f} h played")
                          for r in repeat[:5]]
        elif flag["identity"]:
            fields = [("Identity", flag["identity"])]
        row = self.db.add_feed(state.config.id, "sus", text, at=flag["at"])
        if flag.get("key"):
            state.running[flag["key"]] = row
        if fresh:
            self.alerts.send(f"Suspicious on {state.config.name}", text, alert_colours.GOLD, fields)

    async def refresh_memory(self, state: ServerState):
        sample = await self.sampler(state.config.service)
        if sample is None:
            if state.pid:
                self._process_gone(state)
            state.pid = state.memory = state.process_age = 0
        else:
            if sample["pid"] != state.pid:
                started = now() - sample["age"]
                state.fresh = self._saved_baseline(state, sample["pid"], started)
                if state.pid:
                    self._process_gone(state, at=started)
                    # A new server process starts with clean memory, so an old warning no longer applies.
                    if state.check and state.check["status"] != "waiting":
                        state.check = None
                if sample["age"] < 300:
                    self.db.add_event(state.config.id, "started", "", at=started)
            state.pid, state.memory, state.process_age = sample["pid"], sample["rss"], sample["age"]
            if now() - state.last_sample >= 60:
                state.last_sample = now()
                self.db.add_memory(state.config.id, state.memory)
            if not state.fresh and self.settle <= state.process_age <= self.settle + memory.BASELINE_WINDOW:
                state.fresh = state.memory
                self.db.save_baseline(state.config.id, state.pid, now() - state.process_age, state.memory)
        self._finish_check(state)

    def _saved_baseline(self, state: ServerState, pid: int, started: float) -> int:
        """The fresh-start reading for this server process, if one was taken
        before the panel itself last restarted."""
        saved = self.db.baseline(state.config.id)
        if saved and saved["pid"] == pid and abs(saved["started"] - started) <= 5:
            return saved["rss"]
        return 0

    def _process_gone(self, state: ServerState, at=None):
        if now() < state.expected_until:
            self.db.add_event(state.config.id, "stopped", "by an admin", at=at)
            return
        detail = f"used {memory.gb(state.memory)} when it went" if state.memory else ""
        self.db.add_event(state.config.id, "crashed", detail, at=at)
        self.alerts.send(f"{state.config.name} crashed or restarted on its own",
                         f"The server program ended without anyone pressing a button. {detail}".strip(),
                         alert_colours.RED)
        tail = last_log_lines(state.config.log_dir) if state.config.log_dir else ""
        text = f"The server program ended without anyone pressing a button. {detail}".strip()
        self.db.add_staff_alert(state.config.id, at or now(), f"Server crash on {state.config.name}",
                                text + (f"\nThe last lines of its log:\n```\n{tail}\n```" if tail else ""))

    async def start_mission_check(self, server_id: str, username: str):
        state = self.states[server_id]
        if not state.config.service:
            return
        await self.refresh_memory(state)
        if state.pid:
            state.check = {"status": "waiting", "by": username, "started": now(), "pid": state.pid,
                           "before": state.memory, "fresh": state.fresh}

    def _finish_check(self, state: ServerState):
        check = state.check
        if not check or check["status"] != "waiting" or now() - check["started"] < self.settle:
            return
        if state.pid != check["pid"]:
            status, message = "ok", "The server program restarted since, so its memory was fully cleared."
        elif not state.pid:
            return
        else:
            status, message = memory.verdict(check["before"], state.memory, check["fresh"])
        check.update(status=status, after=state.memory, message=message, finished=now())
        self.db.log(check["by"], "mission restart check", state.config.id, detail=message, ok=status != "leak")
        if status == "leak":
            self.alerts.send(f"{state.config.name}: memory didn't clear", message, alert_colours.GOLD)

    async def _connect(self, state: ServerState):
        cfg = state.config
        client = self.client_factory(cfg.rcon_host, cfg.rcon_port, cfg.rcon_password)
        client.on_message = lambda text: self._rcon_message(state, text)
        await client.connect()
        state.client = client
        state.online = True
        state.error = ""
        state.online_since = now()
        log.info("%s connected", cfg.id)
        self._changed(state, True)

    def _rcon_message(self, state: ServerState, text: str):
        if text.strip() and not text.startswith("Logged In!") and not PLAYER_ROW.search(text):
            self.db.add_feed(state.config.id, "rcon", " ".join(text.split()))

    def _offline(self, state: ServerState, exc):
        if state.client:
            state.client.close()
        state.client = None
        state.online = False
        state.online_since = 0
        state.players = []
        state.error = str(exc) or exc.__class__.__name__
        self._changed(state, False)

    def expect_restart(self, server_id: str, seconds: int = 300):
        """An admin action is about to take this server down; don't call it a crash."""
        self.states[server_id].expected_until = now() + seconds

    def _changed(self, state: ServerState, online: bool):
        if state.was_online == online:
            return
        first = state.was_online is None
        state.was_online = online
        name = state.config.name
        kind = "online" if online else "offline"
        last = self.db.events(state.config.id, 1, ("online", "offline"))
        if first and last and last[0]["kind"] == kind:
            return
        self.db.add_event(state.config.id, kind, "" if online else state.error)
        self.db.add_feed(state.config.id, "server", f"{name} is {'online' if online else 'offline'}")
        if first:
            return
        expected = now() < state.expected_until
        if online:
            self.alerts.send(f"{name} is back online", colour=alert_colours.GREEN)
        elif not expected:
            self.alerts.send(f"{name} went offline", f"RCON stopped answering: {state.error}", alert_colours.RED)

    def state(self, server_id: str) -> ServerState | None:
        return self.states.get(server_id)

    async def command(self, server_id: str, text: str) -> str:
        state = self.states.get(server_id)
        if state is None:
            raise RconError("unknown server")
        if not (state.online and state.client):
            raise RconError(state.error or "server is offline")
        try:
            return await state.client.command(text)
        except RconReply:
            raise
        except RconError as exc:
            self._offline(state, exc)
            raise

    async def refresh_players(self, state: ServerState):
        output = await self.command(state.config.id, state.config.commands["players"])
        state.ping_ms = state.client.ping_ms if state.client else 0
        state.raw_players = output
        state.players = parse_players(output)
        state.updated = now()
        for player in state.players:
            if player["identity"]:
                self.db.saw_player(player["identity"], player["name"], state.config.id, commit=False)
                state.recent[player["identity"]] = (player["name"], now())
        self.db.db.commit()
        state.recent = {i: seen for i, seen in state.recent.items() if now() - seen[1] <= 600}
        on = {p["identity"] or p["name"] for p in state.players}
        state.joined = {k: state.joined.get(k, now()) for k in on}
        staff = self.staff_ids()
        state.admins = [p for p in state.players if p["identity"] in staff]

    def config_admins(self) -> set[str]:
        """Admin IDs from each server's own serverconfig.json (AMP keeps it beside the
        logs). Only Reforger IDs count; Steam IDs there can't be matched to a player."""
        found = set()
        for state in list(self.states.values()):
            found |= {a for a in self.server_config_admins(state) or () if valid_identity(a)}
        return found

    def server_config_admins(self, state) -> set[str] | None:
        """Every ID in one server's serverconfig.json as it is now, or None if there's no file."""
        if not state.config.log_dir:
            return None
        path = Path(state.config.log_dir).parent.parent / "Configs" / "serverconfig.json"
        try:
            stamp = path.stat().st_mtime
        except OSError:
            return None
        cached = self._config_admins.get(str(path))
        if not cached or cached[0] != stamp:
            try:
                admins = json.loads(path.read_text(encoding="utf-8")).get("game", {}).get("admins", [])
            except (OSError, ValueError, AttributeError):
                admins = []
            cached = (stamp, {str(a).strip().lower() for a in admins if str(a).strip()})
            self._config_admins[str(path)] = cached
        return cached[1]

    def staff_ids(self) -> set[str]:
        return self.db.staff_ids() | self.config_admins()

    async def enforce_ip_bans(self, state: ServerState):
        """Kick banned accounts that are still connected, and ban any other
        account that joins from an IP-banned address."""
        # Ban evasion is checked once when someone joins, not on every poll.
        online = {p["identity"] for p in state.players if p["identity"]}
        state.evasion_checked &= online
        joined = online - state.evasion_checked
        if joined and self.staff_alert_settings()["evasion_on"]:
            for player in state.players:
                if player["identity"] in joined:
                    self.ban_evasion(state, player["identity"], player["name"])
        state.evasion_checked |= joined
        for player in state.players:
            identity = player["identity"]
            if not identity or now() - self._ip_kicked.get(identity, 0) < 30:
                continue
            own = self.db.active_ban(identity)
            if own:
                self._ip_kicked[identity] = now()
                try:
                    await self.kick(state.config.id, player["id"])
                except RconError as exc:
                    log.warning("Kick of banned %s failed: %s", player["name"], exc)
                    continue
                self.db.log("panel", "banned player kick", state.config.id, player["name"],
                            f"still connected while banned ({own['reason']})")
                continue
            await self.ban_for_banned_ip(state, identity, player["name"])

    def ban_evasion(self, state: ServerState, identity: str, name: str):
        """A staff alert, at most once a day per account, when someone joins with the Steam ID or BattlEye GUID
        of an account that's banned. Alert only: it doesn't ban them."""
        if now() - state.evasion_alerted.get(identity, 0) < 86400 or self.db.active_ban(identity):
            return
        hit = self.db.id_ban_hit(identity)
        if hit is None:
            return
        state.evasion_alerted[identity] = now()
        source = hit["name"] or hit["identity"]
        text = (f"**{name}** joined with the same {hit['shared']} as **{source}**, who is banned"
                f" ({hit['reason'] or 'no reason given'}).")
        self.db.add_staff_alert(state.config.id, now(), f"Ban evasion on {state.config.name}", text)
        self.db.add_feed(state.config.id, "sus", text.replace("**", ""))

    async def ban_for_banned_ip(self, state: ServerState, identity: str, name: str):
        """Ban an account that has connected from an IP-banned address, and kick it if it's on."""
        if self.db.active_ban(identity):
            return
        hit = self.db.ip_ban_hit(identity)
        if hit is None:
            return
        source = hit["name"] or hit["identity"]
        reason = f"{hit['reason']} (same IP as {source})"
        ban = self.ip_ban_account(identity, name, reason, "panel", hit["expires_at"])
        await self.push_ban(ban)
        await self.kick_everywhere(identity)
        detail = f"joined from an IP that is banned with {source} ({hit['reason']})"
        self.db.log("panel", "IP ban", state.config.id, name, detail)
        self.alerts.send(f"Banned {name} on {state.config.name}", detail.capitalize(),
                         alert_colours.RED, [("Identity", identity), ("Same IP as", source)])

    def ip_ban_account(self, identity, name, reason, by, expires_at):
        """Ban one account and every IP it has used."""
        ban_id = self.db.add_ban(identity, name, reason, by, expires_at)
        self.db.add_ip_bans(ban_id, [c["ip"] for c in self.db.ips(identity)])
        return self.db.ban(ban_id)

    async def kick_everywhere(self, identity: str) -> list[str]:
        """Kick this account from every server it is on right now."""
        kicked = []
        for state in list(self.states.values()):
            for player in list(state.players):
                if player["identity"] == identity:
                    self._ip_kicked[identity] = now()
                    try:
                        await self.kick(state.config.id, player["id"])
                        kicked.append(state.config.id)
                    except RconError as exc:
                        log.warning("Kick after ban failed on %s: %s", state.config.id, exc)
        return kicked

    async def kick(self, server_id: str, player_id: str) -> str:
        if not player_id.isdigit():
            raise RconError("player id must be a number")
        state = self.states[server_id]
        return await self.command(server_id, state.config.commands["kick"].format(player=player_id))

    def _ban_command(self, state: ServerState, ban) -> str:
        seconds = 0
        if ban["expires_at"]:
            seconds = max(ban["expires_at"] - now(), 1)
        reason = clean(ban["reason"]) or "Banned"
        return state.config.commands["ban"].format(identity=ban["identity"], seconds=seconds, reason=reason)

    async def push_ban(self, ban) -> dict[str, str]:
        return await self._push(ban, "ban")

    async def push_unban(self, ban) -> dict[str, str]:
        return await self._push(ban, "unban")

    async def _push(self, ban, action: str) -> dict[str, str]:
        async with self._ban_lock:
            return await self._push_locked(ban, action)

    async def _push_locked(self, ban, action: str) -> dict[str, str]:
        results = {}
        for state in list(self.states.values()):
            if not state.config.configured:
                continue
            if action == "unban" and "ban" not in self.db.synced(ban["id"]).get(state.config.id, set()):
                continue
            results[state.config.id] = await self._send_ban(state, ban, action)
        return results

    async def _send_ban(self, state: ServerState, ban, action: str) -> str:
        if not state.online:
            return "queued until the server is back"
        if action == "ban":
            text = self._ban_command(state, ban)
        else:
            text = state.config.commands["unban"].format(identity=ban["identity"])
        try:
            reply = clean(await self.command(state.config.id, text), 120)
        except RconError as exc:
            return f"failed: {exc}"
        if GAME_REFUSED.search(reply):
            self._refused_at[(ban["id"], state.config.id)] = now()
            self.db.log("panel", f"{action} refused by the game", state.config.id, ban["name"] or ban["identity"], reply)
            return f"refused by the game: {reply}"
        self.db.mark_synced(ban["id"], state.config.id, action)
        return f"done: {reply}" if reply else "done"

    async def reban(self, ban) -> dict[str, str]:
        """Put a changed ban back on every server: lift the old one, then ban again with the new
        length. A server that's offline gets it when it's back."""
        async with self._ban_lock:
            self.db.clear_synced(ban["id"])
            results = {}
            for state in list(self.states.values()):
                if not state.config.configured:
                    continue
                if state.online:
                    try:
                        await self.command(state.config.id,
                                           state.config.commands["unban"].format(identity=ban["identity"]))
                    except RconError:
                        pass
                results[state.config.id] = await self._send_ban(state, ban, "ban")
            return results

    async def sync_bans(self, state: ServerState):
        async with self._ban_lock:
            for ban in self.db.pending_bans(state.config.id) + self.db.pending_unbans(state.config.id):
                if now() - self._refused_at.get((ban["id"], state.config.id), 0) < REFUSED_RETRY:
                    continue
                await self._send_ban(state, ban, "ban" if not ban["removed_at"] else "unban")

    def rotation_mode(self, state: ServerState) -> str:
        """How a rotation gets loaded at game over: "panel" stops, swaps and starts the server itself; "script" leaves
        it to the postgame reset script, which copies rotation-next in; "old" is a reset script without that line,
        which would delete whatever the panel put in, so nothing is loaded at game over."""
        if state.config.service:
            return "panel"
        return {"ready": "script", "old": "old"}.get(rotations.reset_script(), "panel")

    def restage(self, server_id: str):
        """Keep rotation-next holding the rotation the reset script should load next, or empty when there's none."""
        state = self.states[server_id]
        if not state.config.log_dir or self.rotation_mode(state) != "script":
            return
        nxt = self.db.next_rotation(server_id) if self.db.rotation_state(server_id)["enabled"] else None
        if not nxt:
            rotations.unstage(state.config.log_dir)
        elif rotations.staged(state.config.log_dir) != nxt["id"]:
            rotations.stage(state.config.log_dir, nxt["id"], nxt["folder"], nxt["mission"])

    def game_over(self, state: ServerState):
        """A game just ended: load the next rotation once the end screen has shown, if rotations are on."""
        if state.rotating or not self.db.rotation_state(state.config.id)["enabled"]:
            return
        mode = self.rotation_mode(state)
        if mode == "old" or not self.db.next_rotation(state.config.id):
            return
        state.rotating = True
        self._tasks.append(asyncio.create_task(
            self._after_reset(state) if mode == "script" else self._rotate_after_game(state)))

    async def _after_reset(self, state: ServerState):
        """The reset script is restarting the server with rotation-next as its save: once it's back, say which
        rotation is on, and ready the one after it."""
        server = state.config.id
        try:
            rotation = self.db.rotation(rotations.staged(state.config.log_dir) or 0)
            if not rotation:
                return
            await asyncio.sleep(RESET_SETTLE)
            if await asyncio.to_thread(rotations.loaded, state.config.log_dir, rotation["folder"], rotation["mission"]):
                self.rotation_done(state, rotation, "game over", "Automatic")
            else:
                error = "the reset script didn't put the rotation in"
                self.db.rotated(server, None, error)
                self.db.add_staff_alert(server, now(), f"Rotation failed on {state.config.name}",
                                        f"Couldn't load **{rotation['name']}**: {error}, so this game is a normal "
                                        "one. Check the rotation line is in the reset script.")
            self.restage(server)
        except Exception:
            log.exception("after the postgame reset on %s", server)
        finally:
            state.rotating = False

    async def _rotate_after_game(self, state: ServerState):
        try:
            await asyncio.sleep(ROTATE_AFTER)
            rotation = self.db.next_rotation(state.config.id)
            if rotation:
                await self._load_rotation(state, rotation, "game over", "Automatic")
        finally:
            state.rotating = False

    async def load_rotation(self, server_id: str, rotation_id: int, by: str) -> str:
        """Load one rotation now, from the panel. Returns what went wrong, or "" when it loaded."""
        state = self.states[server_id]
        rotation = self.db.rotation(rotation_id)
        if not rotation or rotation["server"] != server_id:
            return "That rotation isn't on this server."
        if state.rotating:
            return "A rotation is already loading on this server."
        state.rotating = True
        try:
            return await self._load_rotation(state, rotation, "loaded from the panel", by)
        finally:
            state.rotating = False

    def new_game_rotation(self, server_id: str, by: str):
        """New game was pressed and the old save is gone: put the next rotation in as the save, if rotations are on,
        so the server starts on it. Only call this with the server stopped. Returns the rotation, or None."""
        state = self.states[server_id]
        if not state.config.log_dir or not self.db.rotation_state(server_id)["enabled"]:
            return None
        rotation = self.db.next_rotation(server_id)
        if not rotation:
            return None
        rotations.install(state.config.log_dir, rotation["folder"], rotation["mission"])
        self.rotation_done(state, rotation, "new game", by)
        try:
            self.restage(server_id)
        except OSError:
            log.exception("readying the next rotation on %s failed", server_id)
        return rotation

    async def _load_rotation(self, state: ServerState, rotation: dict, why: str, by: str) -> str:
        server, name = state.config.id, rotation["name"]
        stopped = False
        try:
            self.expect_restart(server)
            await self.server_power(state, "stop")
            stopped = True
            await self.wait_stopped(state)
            await asyncio.to_thread(rotations.install, state.config.log_dir, rotation["folder"], rotation["mission"])
            await self.server_power(state, "start")
            stopped = False
        except Exception as exc:
            log.exception("loading rotation %s on %s failed", name, server)
            error = str(exc) or type(exc).__name__
            if stopped:
                try:
                    await self.server_power(state, "start")
                    after = "The server was started without it, so this game is a normal one."
                except Exception as again:
                    after = f"Starting the server again failed too: {again}. Start it from the panel."
            else:
                after = "The server wasn't stopped, so the game carries on as normal."
            self.db.rotated(server, None, error)
            self.db.log(by, "rotation failed", server, detail=f"{name}: {error}", ok=False)
            self.db.add_staff_alert(server, now(), f"Rotation failed on {state.config.name}",
                                    f"Couldn't load **{name}**: {error}\n{after}")
            return error
        self.rotation_done(state, rotation, why, by)
        try:
            self.restage(server)
        except OSError:
            log.exception("readying the next rotation on %s failed", server)
        return ""

    def rotation_done(self, state: ServerState, rotation: dict, why: str, by: str):
        server, name, about = state.config.id, rotation["name"], rotation["about"]
        self.db.rotated(server, rotation["id"])
        self.db.log(by, "rotation loaded", server, detail=f"{name} ({why})")
        self.db.add_feed(server, "server", f"Rotation: now {name}")
        self.db.add_staff_alert(server, now(), f"Rotation on {state.config.name}",
                                f"Now playing **{name}** ({why}).\nMOBs: {', '.join(about.get('mobs') or []) or '-'}"
                                f"\nPoints moved: {', '.join(about.get('moved') or []) or 'none'}")

    async def server_power(self, state: ServerState, action: str):
        if state.config.service:
            await systemctl(action, state.config.service)
        elif self.amp_power:
            await self.amp_power(state, action)
        else:
            raise RconError("the panel can't start or stop this server: it has no service and no AMP login")

    async def wait_stopped(self, state: ServerState, pause=3):
        """Wait for the game program to close after a stop, so its last save is written before the swap."""
        for _ in range(int(STOP_WAIT / pause)):
            if state.config.service:
                running = await self.sampler(state.config.service) is not None
            else:
                await self.find_programs()
                running = bool(state.found_pid)
            if not running:
                await asyncio.sleep(pause)
                return
            await asyncio.sleep(pause)
        raise RconError(f"the server was still running {STOP_WAIT} seconds after being stopped")

    async def power(self, server_id: str, action: str) -> str:
        state = self.states[server_id]
        if action in POWER_RCON and not state.config.commands.get(action):
            raise RconError("that button is switched off for this server")
        if action != "restart_mission":
            self.expect_restart(server_id)
        if action in POWER_RCON:
            return await self.command(server_id, state.config.commands[action])
        if action in POWER_SERVICE:
            if not state.config.service:
                raise RconError("no systemd service is set for this server")
            return await systemctl(action, state.config.service)
        raise RconError(f"unknown action {action}")


async def systemctl(action: str, unit: str) -> str:
    args = [shutil.which("systemctl") or "/usr/bin/systemctl", action, unit]
    if os.geteuid() != 0:
        args = ["sudo", "-n"] + args
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    output, _ = await proc.communicate()
    text = output.decode(errors="replace").strip()
    if proc.returncode != 0:
        raise RconError(text or f"systemctl {action} failed")
    return text or f"{unit}: {action} sent"
