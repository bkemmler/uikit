"""Optional login for the web renderer: user file, password hashes, sessions, lockout and
the login page. Standard library only. Switched on with App(..., users=FILE) or, for the
application's own user database, App(..., users=check) with check(name, password) -> bool;
see the README.

User file (JSON, owner-only): {"users": {"name": {"salt": b64, "hash": b64, "n": .., "r": .., "p": ..}}}
"""
from __future__ import annotations  # X | None and dict[...] in hints on Python 3.9

import base64
import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable, Union

log =logging.getLogger("uikit")

MIN_PASSWORD = 12
NAME = re.compile(r"[a-z0-9._@-]{1,64}")
SCRYPT = {"n": 1 << 15, "r": 8, "p": 1}  # 32 MB per check
MAX_FAILS, LOCK_START, LOCK_MAX = 5, 60, 900
MAX_TRACKED = 10_000

StrPath = Union[str, "os.PathLike[str]"]
Entry = dict[str, Any]  # one user of the user file: salt, hash, n, r, p
_scrypt_lock = threading.Lock()  # one check at a time: many parallel logins cannot eat the memory


def _b64(data):
    return base64.b64encode(data).decode("ascii")


def _scrypt(password, salt, n, r, p):
    with _scrypt_lock:
        return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=1 << 27, dklen=32)


def clean_name(name: object) -> str | None:
    """Login names are case-insensitive; returns the stored form or None if not allowed."""
    name = str(name).strip().lower()
    return name if NAME.fullmatch(name) else None


def hash_password(password: str) -> Entry:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"password needs at least {MIN_PASSWORD} characters")
    salt = os.urandom(16)
    return {"salt": _b64(salt), "hash": _b64(_scrypt(password, salt, **SCRYPT)), **SCRYPT}


_DUMMY = None


def check_password(entry: Entry | None, password: str) -> bool:
    """True if the password fits the entry. entry None (unknown name) costs the same time."""
    global _DUMMY
    if entry is None:
        _DUMMY = _DUMMY or hash_password(secrets.token_urlsafe(16))
        entry, known = _DUMMY, False
    else:
        known = True
    got = _scrypt(password, base64.b64decode(entry["salt"]), entry["n"], entry["r"], entry["p"])
    return hmac.compare_digest(got, base64.b64decode(entry["hash"])) and known


# ---- user file ----------------------------------------------------------------------

def read_users(path: StrPath) -> dict[str, Entry]:
    """Users from the file; raises ValueError with a message for the operator."""
    path = Path(path)
    try:
        mode = path.stat().st_mode
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"{path}: user file not found; create it with "
                         f"'python3 tools/uikit_user.py add {path} NAME'") from None
    except (OSError, ValueError) as e:
        raise ValueError(f"{path}: cannot read user file: {e}") from None
    if os.name != "nt" and mode & 0o077:
        raise ValueError(f"{path}: user file must be readable by its owner only (chmod 600 {path})")
    users = data.get("users") if isinstance(data, dict) else None
    ok = isinstance(users, dict) and all(
        clean_name(name) == name and isinstance(e, dict)
        and all(isinstance(e.get(k), str) for k in ("salt", "hash"))
        and all(isinstance(e.get(k), int) for k in ("n", "r", "p"))
        for name, e in users.items())
    if not ok:
        raise ValueError(f"{path}: not a uikit user file")
    return users


def _write_users(path, users):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"users": users}, f, indent=2, sort_keys=True)
    os.chmod(tmp, 0o600)  # a leftover temp file keeps its old rights otherwise
    os.replace(tmp, path)


def set_user(path: StrPath, name: str, password: str) -> str:
    """Add a user or set a new password. The file is created if missing."""
    clean = clean_name(name)
    if not clean:
        raise ValueError("user name: 1 to 64 characters of a-z 0-9 . _ @ -")
    users = read_users(path) if Path(path).exists() else {}
    users[clean] = hash_password(password)
    _write_users(path, users)
    return clean


def remove_user(path: StrPath, name: str) -> None:
    users = read_users(path)
    if users.pop(clean_name(name), None) is None:
        raise ValueError(f"no user {name!r}")
    _write_users(path, users)


# ---- sessions -----------------------------------------------------------------------

class Login:
    """Users, sessions and lockout of one application. Sessions live in memory only: a
    restart logs everybody out."""

    def __init__(self, path: StrPath | Callable[[str, str], bool], idle: float = 8 * 3600) -> None:
        """path: the user file, or a function check(name, password) -> bool of the application
        (its own user database); names reach it in the cleaned, lower-case form."""
        self.idle = idle
        self.now = time.monotonic  # replaced in tests
        self._lock = threading.Lock()
        self._sessions = {}  # sid -> [name, hash at login (None with a check function), last activity]
        self._fails = {}     # name -> [fails, locked until, last lock seconds]
        self._stamp = None
        self.check = path if callable(path) else None
        if self.check:
            return
        self.path = Path(path)
        self._users = read_users(self.path)  # a broken file stops the start
        self._stamp = self._file_stamp()

    def _verify(self, name, password):
        """(ok, hash stored with the session)."""
        if not self.check:
            entry = self._current().get(name)
            return check_password(entry, password), entry and entry["hash"]
        try:
            return self.check(name, password) is True, None
        except Exception:
            log.exception("the application's password check failed for %r", name)
            return False, None

    def _file_stamp(self):
        try:
            st = self.path.stat()
            return (st.st_mtime_ns, st.st_size, st.st_ino)
        except OSError:
            return None

    def _current(self):
        """Users as in the file now. An unreadable file means nobody may log in."""
        stamp = self._file_stamp()
        if stamp != self._stamp:
            self._stamp = stamp
            try:
                self._users = read_users(self.path)
                log.info("user file read again (%d users)", len(self._users))
            except ValueError as e:
                log.error("%s; nobody can log in until it is fixed", e)
                self._users = {}
        return self._users

    def login(self, name: str, password: str, addr: str) -> tuple[str | None, str | None]:
        """(session id, None) or (None, "wrong" | "locked")."""
        shown = repr(str(name)[:64])
        name = clean_name(name)
        with self._lock:
            now = self.now()
            fails = self._fails.get(name)
            if name is None:
                log.warning("login failed for %s from %s (name not allowed)", shown, addr)
                return None, "wrong"
            if fails and now < fails[1]:
                log.warning("login refused for %s from %s (locked)", shown, addr)
                return None, "locked"
        ok, pw_hash = self._verify(name, password)  # slow, so outside the lock
        with self._lock:
            if not ok:
                # shortcut: failures are counted per name and dropped all at once when the
                # table is full; count per address as well if lockouts get abused.
                if len(self._fails) >= MAX_TRACKED:
                    self._fails.clear()
                fails = self._fails.setdefault(name, [0, 0, 0])
                fails[0] += 1
                if fails[0] >= MAX_FAILS:
                    fails[2] = min(LOCK_MAX, fails[2] * 2 or LOCK_START)
                    fails[0], fails[1] = 0, self.now() + fails[2]
                    log.warning("login failed for %s from %s; name locked for %d s", shown, addr, fails[2])
                else:
                    log.warning("login failed for %s from %s", shown, addr)
                return None, "wrong"
            self._fails.pop(name, None)
            now = self.now()
            for sid in [s for s, v in self._sessions.items() if now - v[2] > self.idle]:
                del self._sessions[sid]
            sid = secrets.token_urlsafe(32)
            self._sessions[sid] = [name, pw_hash, now]
            log.info("login of %s from %s", shown, addr)
            return sid, None

    def user(self, sid: str | None, touch: bool = True) -> str | None:
        """Name behind a session id or None: unknown, idle too long, or the user was removed
        or got a new password since the login. touch counts this call as activity."""
        with self._lock:
            session = self._sessions.get(sid)
            if not session:
                return None
            name, pw_hash, last = session
            # with a check function only idle, logout or app.logout(name) end a session
            entry = {"hash": pw_hash} if self.check else self._current().get(name)
            if self.now() - last > self.idle or not entry or entry["hash"] != pw_hash:
                del self._sessions[sid]
                log.info("session of %r ended (%s)", name, "idle" if entry and entry["hash"] == pw_hash else "user changed")
                return None
            if touch:
                session[2] = self.now()
            return name

    def logout(self, sid: str | None) -> None:
        with self._lock:
            session = self._sessions.pop(sid, None)
        if session:
            log.info("logout of %r", session[0])

    def end(self, name: str) -> list[str]:
        """Ends all sessions of a user; returns their session ids."""
        name = clean_name(name)
        with self._lock:
            sids = [s for s, v in self._sessions.items() if v[0] == name]
            for sid in sids:
                del self._sessions[sid]
        if sids:
            log.info("%d session(s) of %r ended by the application", len(sids), name)
        return sids


# ---- login page ---------------------------------------------------------------------

TEXTS = {
    "de": {"name": "Benutzername", "password": "Passwort", "submit": "Anmelden",
           "wrong": "Benutzername oder Passwort ist falsch.",
           "locked": "Zu viele Fehlversuche. Bitte später erneut versuchen."},
    "en": {"name": "User name", "password": "Password", "submit": "Log in",
           "wrong": "User name or password is wrong.",
           "locked": "Too many failed attempts. Please try again later."},
}

_PAGE = """<!doctype html>
<html lang="{lang}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
{vars}
*{{box-sizing:border-box}}
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--background);
color:var(--text);font:var(--size) var(--family)}}
form{{width:min(22rem,92vw);padding:1.5rem;background:var(--surface);border:1px solid var(--border);
border-radius:var(--radius);display:grid;gap:.75rem}}
h1{{margin:0 0 .25rem;font-size:1.3em}}
label{{display:grid;gap:.25rem;color:var(--muted)}}
input,button{{font:inherit;padding:.5rem .6rem;border-radius:var(--radius)}}
input{{color:var(--text);background:var(--background);border:1px solid var(--border-input)}}
button{{color:var(--on-primary);background:var(--primary);border:0;cursor:pointer}}
input:focus-visible,button:focus-visible{{outline:2px solid var(--focus);outline-offset:1px}}
p{{margin:0;color:var(--danger)}}
</style></head><body>
<form method="post" action="/login">
<h1>{title}</h1>
{message}<label>{name}<input name="name" autocomplete="username" autocapitalize="none" required autofocus maxlength="64"></label>
<label>{password}<input name="password" type="password" autocomplete="current-password" required maxlength="1024"></label>
<button type="submit">{submit}</button>
</form></body></html>
"""


def _vars(theme, palette):
    c = theme[palette]
    pairs = {"background": c["background"], "surface": c["surface"], "text": c["text"], "muted": c["text_muted"],
             "border": c["border"], "border-input": c.get("border_input", c["border"]), "primary": c["primary"], "on-primary": c["on_primary"],
             "danger": c["danger"], "focus": c["focus"], "family": theme["font"]["family"],
             "size": f"{theme['font']['size']}px", "radius": f"{theme['radius']}px"}
    return ":root{" + "".join(f"--{k}:{html.escape(str(v), quote=False)};" for k, v in pairs.items()) + "}"


def login_page(title: str, theme: dict[str, Any], mode: str, lang: str, problem: str | None = None) -> bytes:
    """The fixed login page as bytes. problem: None, "wrong" or "locked"."""
    t = TEXTS.get(lang, TEXTS["en"])
    if mode == "system":
        css = _vars(theme, "light") + "\n@media (prefers-color-scheme: dark){" + _vars(theme, "dark") + "}"
    else:
        css = _vars(theme, mode)
    message = f'<p role="alert">{t[problem]}</p>\n' if problem else ""
    return _PAGE.format(lang=lang if lang in TEXTS else "en", title=html.escape(title), vars=css, message=message,
                        name=t["name"], password=t["password"], submit=t["submit"]).encode("utf-8")
