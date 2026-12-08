import hashlib
import hmac
import secrets
import time

from .db import PanelDB, now

ROLES = ("moderator", "admin", "owner", "manager")
# What each role is called on screen; the stored names stay as they are.
ROLE_NAMES = {"moderator": "moderator", "admin": "admin", "owner": "senior admin", "manager": "manager"}
# The top roles: there must always be one of these, and they can't be given "extra" access.
TOP = ("owner", "manager")
# Only given to one person at a time from Edit access, never by a role.
GRANT_ONLY = "nobody"

PERMISSIONS = {
    "view": "moderator",
    "kick": "moderator",
    "notes": "moderator",
    # Everyone edits and deletes their own notes; these are for other people's.
    "edit_notes": "owner",
    "delete_notes": "manager",
    "ban": "admin",
    "warn": "admin",
    # Admins kick and ban; taking a ban back, IPs and server power stay with owners.
    "unban": "owner",
    "edit_bans": "owner",
    "ips": "owner",
    "power": "owner",
    "audit": "manager",
    "staff_posts": "manager",
    "users": "owner",
    "discord": "owner",
    # Restarting the Discord bot on its own, without server power.
    "restart_bot": "owner",
    "website": "owner",
    "game_admins": "owner",
    "sus": "owner",
    "mortar": "owner",
    "box": "owner",
    "cards": "owner",
    "mods": "owner",
    "arsenal": "owner",
    "vehicles": "owner",
    "announcements": "owner",
    "files": "manager",
    "amp_settings": "manager",
    # Commands on the box, and deleting a whole server: ticked per person.
    "console": GRANT_ONLY,
    "delete_servers": GRANT_ONLY,
}

# Everything an owner can switch on or off for one person, whatever their role.
# "discord" is every Discord page; "discord:<page>" is just that one. Admin
# accounts stay with owners.
GRANTS = (
    ("kick", "Kick players"),
    ("notes", "Write notes on players"),
    ("edit_notes", "Edit other people's notes"),
    ("delete_notes", "Delete other people's notes"),
    ("ban", "Ban players"),
    ("warn", "Warn players (their next close-range teamkill is an automatic 10 hour ban)"),
    ("unban", "Unban players"),
    ("edit_bans", "Change any ban's reason or length"),
    ("ips", "See IPs, login attacks and other accounts on the same IP"),
    ("audit", "Read the audit log and Staff activity"),
    ("staff_posts", "Post staff notices and change the staff rules"),
    ("power", "Start, stop and restart servers"),
    ("box", "See the Box dashboard and the bot's data"),
    ("cards", "Change the server cards' pictures and words"),
    ("website", "Edit the public website"),
    ("game_admins", "Make players admin in game (through AMP)"),
    ("sus", "Change the Sus check settings"),
    ("mortar", "Use the mortar calculator (being tested)"),
    ("mods", "Change which mods each server runs"),
    ("arsenal", "Change each server's arsenal: hidden items and prices"),
    ("vehicles", "Change each server's vehicles: hidden vehicles and limits"),
    ("announcements", "Change each server's in-game announcements"),
    ("files", "Server manager: start and stop servers' AMP, files, game console"),
    ("amp_settings", "Server manager: change AMP settings"),
    ("console", "Box console: run commands on the machine"),
    ("delete_servers", "Delete whole servers in the Server manager"),
    ("discord", "Every Discord page"),
    ("restart_bot", "Restart the Discord bot"),
)

# What the Server manager can give one person on one server only, ticked per
# server on their Edit access page and stored as "sm:<server>:<permission>".
SERVER_PARTS = (
    ("power", "Power"),
    ("files", "Console and files"),
    ("amp_settings", "AMP settings"),
    ("game_admins", "Game admins"),
    ("mods", "Mods"),
    ("arsenal", "Arsenal"),
    ("vehicles", "Vehicles"),
    ("announcements", "Announcements"),
    ("delete_servers", "Delete"),
)

SESSION_SECONDS = 7 * 24 * 3600
MIN_PASSWORD = 10


def can(role: str, permission: str) -> bool:
    need = PERMISSIONS[permission.split(":")[0]]
    return role in ROLES and need in ROLES and ROLES.index(role) >= ROLES.index(need)


def allows(role: str, grants, permission: str) -> bool:
    """The role's own permissions, plus anything granted to this one person and
    minus anything taken off them ("-ban"). Plain "discord" asks whether they may
    open any Discord page at all."""
    base = permission.split(":")[0]
    # Senior admins have everything; a manager's access can be trimmed like anyone's.
    if role != "owner" and (f"-{base}" in grants or f"-{permission}" in grants):
        return False
    if can(role, permission) or base in grants or permission in grants:
        return True
    return permission == "discord" and any(g.startswith("discord:") for g in grants)


def server_grant(server: str, permission: str) -> str:
    return f"sm:{server}:{permission}"


def allows_on(role: str, grants, permission: str, server: str) -> bool:
    """Everywhere as above, or ticked for this one server."""
    return allows(role, grants, permission) or server_grant(server, permission) in grants


def granted_servers(grants) -> set[str]:
    """The servers someone has anything ticked on."""
    return {g.split(":")[1] for g in grants if g.startswith("sm:") and g.count(":") == 2}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        scheme, salt, digest = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    attempt = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return hmac.compare_digest(attempt.hex(), digest)


DUMMY_HASH = hash_password(secrets.token_hex(16))


def password_problem(password: str) -> str | None:
    if len(password) < MIN_PASSWORD:
        return f"Password must be at least {MIN_PASSWORD} characters."
    return None


def temp_password() -> str:
    return secrets.token_urlsafe(9)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(db: PanelDB, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    t = now()
    db.write("DELETE FROM sessions WHERE expires_at < ?", t)
    db.write("INSERT INTO sessions (token_hash, user_id, csrf, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
             _token_hash(token), user_id, secrets.token_urlsafe(24), t, t + SESSION_SECONDS)
    db.write("UPDATE users SET last_login = ? WHERE id = ?", t, user_id)
    return token


def session_user(db: PanelDB, token: str | None):
    if not token:
        return None, None
    row = db.one(
        "SELECT users.*, sessions.csrf AS csrf FROM sessions JOIN users ON users.id = sessions.user_id"
        " WHERE sessions.token_hash = ? AND sessions.expires_at > ? AND users.disabled = 0",
        _token_hash(token), now())
    if row is None:
        return None, None
    return row, row["csrf"]


def end_session(db: PanelDB, token: str | None):
    if token:
        db.write("DELETE FROM sessions WHERE token_hash = ?", _token_hash(token))


def end_all_sessions(db: PanelDB, user_id: int):
    db.write("DELETE FROM sessions WHERE user_id = ?", user_id)


class LoginThrottle:
    """Five wrong passwords for one account locks it for fifteen minutes."""

    def __init__(self, limit=5, window=900):
        self.limit = limit
        self.window = window
        self.failures: dict[str, list[float]] = {}

    def _recent(self, key: str) -> list[float]:
        cutoff = time.monotonic() - self.window
        recent = [t for t in self.failures.get(key, []) if t > cutoff]
        self.failures[key] = recent
        return recent

    def blocked(self, username: str) -> bool:
        return len(self._recent(username.lower())) >= self.limit

    def failed(self, username: str):
        self._recent(username.lower()).append(time.monotonic())

    def cleared(self, username: str):
        self.failures.pop(username.lower(), None)
