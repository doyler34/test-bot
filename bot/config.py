"""
Configuration and logging setup.

All runtime configuration comes from environment variables (optionally loaded
from a .env file). See .env.example for the full list.
"""

import logging
import os
import sys



class ConfigError(Exception):
    """Raised when required configuration is missing or invalid."""


def staging_enabled() -> bool:
    """Hide the bot's public channels while a server is set up before launch."""
    return os.getenv("OYB_STAGING", "").strip().lower() in ("1", "true", "yes", "on")


# The OYB server's own channels, so a deploy needs no extra setup. Another
# guild overrides them with the matching environment variable; a channel this
# bot cannot see is logged and skipped rather than treated as fatal.
MATCH_LEADERBOARD_CHANNEL = 1549082383729565696
FACTION_CHANNEL = 1549082869832359956


def _channel_id(name: str, default: int | None) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def leaderboard_channel_id() -> int | None:
    """Pin the public leaderboard to this channel id. Unset, the bot finds or
    creates a #leaderboard itself, which other guilds rely on."""
    return _channel_id("LEADERBOARD_CHANNEL_ID", None)


def weekly_winners_channel_id() -> int | None:
    """Where the weekly top 3 goes when the board resets. Unset, it goes in the leaderboard channel."""
    return _channel_id("WEEKLY_WINNERS_CHANNEL_ID", None)


def faction_channel_id() -> int | None:
    """Where the faction picker lives."""
    return _channel_id("FACTION_CHANNEL_ID", FACTION_CHANNEL)


def game_leaderboard_channel_id() -> int | None:
    """Where each finished match posts its own results board."""
    return _channel_id("GAME_LEADERBOARD_CHANNEL_ID", MATCH_LEADERBOARD_CHANNEL)


def onboarding_channel_id() -> int | None:
    """Where the three-step Start here panel lives. Unset leaves it unposted."""
    return _channel_id("ONBOARDING_CHANNEL_ID", None)


def linking_channel() -> str:
    """Where to send a member to link, written for a Discord message.

    The Start here panel carries the linking button itself, so once it is set
    up #join-oyb is redundant and the wording should point at the panel rather
    than a channel that may no longer exist.
    """
    start = onboarding_channel_id()
    return f"<#{start}>" if start else "**#join-oyb**"


def member_role_name() -> str:
    """The role that accepting the rules grants. This is what channel
    permissions should key off, so a bot outage leaves the gate shut."""
    return os.getenv("MEMBER_ROLE_NAME", "OYB Member").strip() or "OYB Member"


def unverified_role_name() -> str:
    """A label for members still at the gate. Removed once they verify. Nothing
    should depend on it for access - see MEMBER_ROLE_NAME."""
    return os.getenv("UNVERIFIED_ROLE_NAME", "Unverified").strip()


def live_board_channel_id() -> int | None:
    """Where a running match's self-updating board lives. Unset turns the live
    board off. Point it at the results channel and the live message becomes that
    match's final board, so no second results post is made there."""
    return _channel_id("LIVE_BOARD_CHANNEL_ID", None)


def heli_board_channel_id() -> int | None:
    """Where this week's heli kills board lives. Unset turns it off."""
    return _channel_id("HELI_BOARD_CHANNEL_ID", None)


def dev_channel_id() -> int | None:
    """Where the dev guide is posted. Unset turns it off."""
    return _channel_id("DEV_CHANNEL_ID", None)


def dev_update_pings() -> list[int]:
    """Who is tagged in the dev channel when the dev guide changes. Unset tags nobody."""
    return [int(part) for part in os.getenv("DEV_UPDATE_PINGS", "").replace(",", " ").split() if part.isdigit()]


def mortar_command_enabled() -> bool:
    """Offer /mortar in Discord. On unless MORTAR_COMMAND_ENABLED says off."""
    return os.getenv("MORTAR_COMMAND_ENABLED", "on").strip().lower() not in ("0", "false", "no", "off")


def mortar_site_url() -> str:
    """The public site whose /mortar page the command links to. "off" leaves
    /mortar with just the grid boxes."""
    raw = os.getenv("MORTAR_SITE_URL", "https://oybgaming.com").strip().rstrip("/")
    return "" if raw.lower() in ("", "0", "off", "none") else raw


def mortar_web_enabled() -> bool:
    """Serve the /mortar map page. Off unless a base URL is set as well."""
    return os.getenv("MORTAR_WEB_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")


def mortar_web_base_url() -> str:
    """The public address the map is reached at, e.g. https://mortar.example.com.
    Unset, the map stays off and /mortar keeps to the grid boxes."""
    if not mortar_web_enabled():
        return ""
    return os.getenv("MORTAR_WEB_BASE_URL", "").strip().rstrip("/")


def mortar_web_host() -> str:
    """Where to listen. Loopback by default: put a reverse proxy in front."""
    return os.getenv("MORTAR_WEB_HOST", "").strip() or "127.0.0.1"


def mortar_web_port() -> int:
    raw = os.getenv("MORTAR_WEB_PORT", "8085").strip()
    try:
        port = int(raw)
    except ValueError:
        return 8085
    return port if 1 <= port <= 65535 else 8085


def mortar_session_ttl() -> int:
    """How long a map link lasts. An hour by default; a minute at the least."""
    raw = os.getenv("MORTAR_SESSION_TTL", "3600").strip()
    try:
        return max(60, int(raw))
    except ValueError:
        return 3600


def mortar_map_config() -> str | None:
    """Where the map calibration lives, if not the usual assets/mortar/map.json."""
    return os.getenv("MORTAR_MAP_CONFIG", "").strip() or None


def command_auto_clear_seconds() -> int:
    """Seconds before a /rank or /stats card auto-deletes (0 = keep). Default 5 min."""
    raw = os.getenv("COMMAND_AUTO_CLEAR_SECONDS", "300").strip()
    try:
        return max(0, int(raw))
    except ValueError:
        return 300


# --- Everything else the bot reads from .env --------------------------------
# Read live on every call: channels and roles picked in OYB Control are put
# into the environment while the bot runs, so nothing here may be cached.

ON = ("1", "true", "yes", "on")
OFF = ("0", "false", "no", "off")


def _text(name: str, default: str = "") -> str:
    return os.getenv(name, "").strip() or default


def _id(name: str) -> int | None:
    raw = _text(name)
    return int(raw) if raw.isdigit() else None


def _on(name: str) -> bool:
    return _text(name).lower() in ON


def playtime_db() -> str:
    return _text("PLAYTIME_DB", "data/playtime.sqlite3")


def playtime_enabled() -> bool:
    return _on("PLAYTIME_ENABLED")


def playtime_server_id() -> str:
    return _text("PLAYTIME_SERVER_ID", "server-1")


def reforger_log_dir() -> str | None:
    return _text("REFORGER_LOG_DIR") or None


def panel_db() -> str:
    """The panel's database, read for bans, alerts and saves."""
    return _text("PANEL_DB", "data/panel.sqlite3")


def panel_bridge() -> str:
    """The file the bot writes its channel and role lists to for the panel."""
    return _text("PANEL_BRIDGE", "data/panel_bridge.json")


def panel_url() -> str:
    return _text("PANEL_URL")


def account_links_db(default: str) -> str:
    return _text("ACCOUNT_LINKS_DB", default)


def ban_dm_state() -> str:
    return _text("BAN_DM_STATE", "data/ban_dms.json")


def ban_appeal() -> str:
    return _text("BAN_APPEAL")


def ban_ticket_channel() -> int | None:
    return _id("BAN_TICKET_CHANNEL")


def ban_ticket_categories() -> list[int]:
    return [int(c.strip()) for c in _text("BAN_TICKET_CATEGORY").split(",") if c.strip().isdigit()]


def servers_channel_id() -> int | None:
    """A #servers channel picked in OYB Control, used as it is."""
    return _id("SERVERS_CHANNEL_ID")


def match_alert_channel_id() -> int | None:
    return _id("MATCH_ALERT_CHANNEL_ID")


def link_review_channel_id() -> int | None:
    return _id("LINK_REVIEW_CHANNEL_ID")


def feedback_channel_id() -> int | None:
    return _id("FEEDBACK_CHANNEL_ID")


def staff_alert_channel_id() -> int | None:
    return _id("STAFF_ALERT_CHANNEL_ID")


def rank_log_channel_id() -> int | None:
    return _id("RANK_LOG_CHANNEL_ID")


def rank_announcements_enabled() -> bool:
    return _text("RANK_ANNOUNCEMENTS").lower() not in OFF


def admin_role_id() -> int | None:
    """The role counted for the live Admins stat."""
    return _id("ADMIN_ROLE_ID")


def admin_stats_online_only() -> bool:
    return _on("ADMIN_STATS_ONLINE_ONLY")


def stat_label(server_id: str) -> str:
    return _text(f"STAT_LABEL_{server_id.replace('-', '_').upper()}")


# Settings that must be a Discord ID, a number or on/off when they are set.
IDS = ("GUILD_ID", "LEADERBOARD_CHANNEL_ID", "WEEKLY_WINNERS_CHANNEL_ID", "FACTION_CHANNEL_ID",
       "GAME_LEADERBOARD_CHANNEL_ID", "ONBOARDING_CHANNEL_ID", "LIVE_BOARD_CHANNEL_ID", "HELI_BOARD_CHANNEL_ID",
       "SERVERS_CHANNEL_ID", "MATCH_ALERT_CHANNEL_ID", "LINK_REVIEW_CHANNEL_ID", "FEEDBACK_CHANNEL_ID",
       "STAFF_ALERT_CHANNEL_ID", "RANK_LOG_CHANNEL_ID", "ADMIN_ROLE_ID", "BAN_TICKET_CHANNEL")
NUMBERS = ("SESSION_STALE_SECONDS", "COMMAND_AUTO_CLEAR_SECONDS", "MORTAR_WEB_PORT", "MORTAR_SESSION_TTL",
           "MAINTENANCE_INTERVAL_SECONDS", "POST_EVENT_RETENTION_DAYS", "COMBAT_EVENT_RETENTION_DAYS",
           "ANNOUNCEMENT_RETENTION_DAYS", "PLAYTIME_INTERVAL_RETENTION_DAYS")
SWITCHES = ("PLAYTIME_ENABLED", "OYB_STAGING", "ENABLE_MEMBERS_INTENT", "ENABLE_PRESENCE_INTENT",
            "MORTAR_WEB_ENABLED", "MORTAR_COMMAND_ENABLED", "RANK_ANNOUNCEMENTS", "ADMIN_STATS_ONLINE_ONLY")


def settings_problems() -> list[str]:
    """Settings in .env that are set but can't be used. The bot still starts:
    each falls back to what it does when the setting is missing."""
    problems = []
    for name in IDS:
        raw = _text(name)
        if raw and not raw.isdigit():
            problems.append(f"{name}={raw!r} is not a Discord ID")
    for name in NUMBERS:
        raw = _text(name)
        if raw and not raw.isdigit():
            problems.append(f"{name}={raw!r} is not a whole number")
    for name in SWITCHES:
        raw = _text(name).lower()
        if raw and raw not in ON + OFF:
            problems.append(f"{name}={raw!r} is not on or off")
    categories = [c.strip() for c in _text("BAN_TICKET_CATEGORY").split(",") if c.strip()]
    problems += [f"BAN_TICKET_CATEGORY has {c!r}, which is not a Discord ID" for c in categories if not c.isdigit()]
    return problems


def check_settings(log=None) -> list[str]:
    log = log or logging.getLogger("reforger.config")
    problems = settings_problems()
    for problem in problems:
        log.warning("Setting ignored: %s", problem)
    return problems


def configure_connection(db, *, busy_timeout_ms: int = 10000, wal: bool = True) -> None:
    """Apply shared SQLite pragmas so the many subsystems contend less.

    WAL lets readers and writers proceed concurrently (the event loop and the
    combat worker thread share the account-links file); ``synchronous=NORMAL``
    is durable under WAL with far fewer fsyncs; ``busy_timeout`` makes a
    transient writer lock wait and retry instead of failing immediately. The
    journal mode persists in the file header, so setting it on any one
    connection is enough, but applying it everywhere is harmless and explicit.
    """
    if wal:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
    db.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")


def _require(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise ConfigError(f"Required environment variable {name} is not set.")
    return value


def _require_int(name: str) -> int:
    raw = _require(name)
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}.") from exc


def _optional_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}.") from exc



def _optional_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    value = raw.strip().lower()
    if value in ("true", "1", "yes", "on"):
        return True
    if value in ("false", "0", "no", "off"):
        return False
    raise ConfigError(f"{name} must be true or false, got {raw!r}.")


def setup_logging() -> None:
    """Configure structured, timestamped logging to stdout."""
    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s %(levelname)-8s %(name)-18s %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S%z",
        )
    )

    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()
    root.addHandler(handler)

    # discord.py is chatty at INFO; keep it at WARNING unless explicitly debugging.
    logging.getLogger("discord").setLevel(
        logging.DEBUG if level <= logging.DEBUG else logging.WARNING
    )
