"""uikit application library for Python. Standard library only.

The application owns the state; renderers (web page or the native display program)
connect over WebSocket and speak the protocol in docs/protocol.md.

    from uikit import App
    app = App("main.ui.json", state={"count": 0})

    @app.on("count.up")
    def up(data):
        app.set("count", app.get("count") + 1)

    app.run()
"""
from __future__ import annotations  # X | None and dict[...] in hints on Python 3.9

import base64
import collections
import copy
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import re
import secrets
import shutil
import ssl
import struct
import subprocess
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Collection, Iterable, Iterator, Mapping, Sequence, TypeVar, Union
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import auth, check

log = logging.getLogger("uikit")
run_log = logging.getLogger("uikit.run")  # the full log of long runs
StrPath = Union[str, "os.PathLike[str]"]
F = TypeVar("F", bound=Callable[..., Any])  # a decorator returns the handler unchanged

PROTOCOL = 1
WEB_DIR = check.ROOT / "web"
DEFAULT_THEME = check.ROOT / "themes" / "default.theme.json"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 1 << 20  # renderer messages are small; anything bigger is refused
MAX_ROWS = 1000
WRITABLE_PROPS = ("value", "selected", "open", "view")
KEEP_MAX = 64 * 1024  # bytes that App.keep saves per user
KEEP_DELAY = 1  # seconds from a change to its saving
DOWNLOAD_TTL = 60  # seconds a download link stays valid; the browser fetches it at once
RESERVED_PATHS = ("/", "/ws", "/login")
NATIVE_NAME = "uikit-native.exe" if os.name == "nt" else "uikit-native"
RESERVED_EVENTS = ("uikit.connect", "uikit.disconnect", "uikit.link")  # only the library sends them
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
RUN_LINES = 200  # log lines of a long run kept in the state
RUN_GRACE = 10  # seconds a cancelled run gets before the application ends without it


def _link_params(params):
    """The values of a direct link, or ValueError (without the values: it goes to the log)."""
    if (not isinstance(params, dict) or len(params) > 20
            or not all(isinstance(k, str) and k and isinstance(v, str) for k, v in params.items())
            or sum(len(k) + len(v) for k, v in params.items()) > 2000):
        raise ValueError("a link has at most 20 named strings, 2000 characters together")
    return params


def _read_icon(path):
    """(bytes, width) of the icon of an application; ValueError if browsers would not install it."""
    data = Path(path).read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR" or len(data) < 24:
        raise ValueError(f"icon {path}: not a PNG file")
    width, height = struct.unpack(">II", data[16:24])
    if width != height or width < 512:
        raise ValueError(f"icon {path}: must be square and at least 512 x 512, not {width} x {height}")
    return data, width


def _region(code):
    """The region code, None for none; ValueError if it is no code such as "de-DE"."""
    if code and not re.fullmatch(r"iso|[a-z]{2,3}(-[A-Z]{2})?", code):
        raise ValueError(f"region must be a code such as 'de-DE' or 'iso', not {code!r}")
    return code or None


def _is_me(path):
    """me.* is the state of one user (login option or user_header), the rest is shared."""
    return path == "me" or path.startswith("me.")


def find_native() -> str | None:
    """Path of the native display program or None: UIKIT_NATIVE, then the build folder of
    this framework (only in the repo), then PATH (`cargo install` puts it there)."""
    for candidate in (os.environ.get("UIKIT_NATIVE"),
                      check.ROOT / "native" / "target" / "release" / NATIVE_NAME,
                      shutil.which("uikit-native")):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


class ProtocolError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _split(path):
    return path.split(".") if path else []


def get_path(state: Any, path: str, default: Any = None) -> Any:
    cur = state
    for seg in _split(path):
        if isinstance(cur, dict) and seg in cur:
            cur = cur[seg]
        elif isinstance(cur, list) and seg.isdigit() and int(seg) < len(cur):
            cur = cur[int(seg)]
        else:
            return default
    return cur


def _match_route(route, path):
    """Values of the {placeholders} if path fits the route, else None."""
    want, got, params = route.split("/"), path.split("/"), {}
    if len(want) != len(got):
        return None
    for w, g in zip(want, got):
        if w.startswith("{") and g:
            params[w[1:-1]] = unquote(g)
        elif w != g:
            return None
    return params


def set_path(state: Any, path: str, value: Any) -> None:
    """Set value at a dot path; missing parent objects are created."""
    segs = _split(path)
    if not segs:
        raise ValueError("empty path")
    cur = state
    for seg in segs[:-1]:
        if isinstance(cur, list):
            cur = cur[int(seg)]
        else:
            if not isinstance(cur.get(seg), (dict, list)):
                cur[seg] = {}
            cur = cur[seg]
    if isinstance(cur, list):
        cur[int(segs[-1])] = value
    else:
        cur[segs[-1]] = value


def writable_paths(node: Any) -> Iterator[str]:
    """State paths the renderer may change: bindings in value, selected, open and view, except in
    display-only elements (progress)."""
    if isinstance(node, dict):
        if node.get("type") == "progress":
            return
        if node.get("type") == "repeat":  # {.x} inside -> "list.*.x", * = index of an existing entry
            base = ("" if node["items"] == "{.}" else node["items"][1:-1]) + ".*"
            for p in writable_paths(node["children"]):
                yield base + ("" if p == "." else p) if p.startswith(".") else p
            return
        for k, v in node.items():
            if k in WRITABLE_PROPS and isinstance(v, str):
                if v.startswith("{"):
                    yield v[1:-1]
            else:
                yield from writable_paths(v)
    elif isinstance(node, list):
        for v in node:
            yield from writable_paths(v)


def may_write(path: object, allowed: Collection[str], state: Any) -> bool:
    """Is a renderer's change to path allowed? Each * in an allowed path (repeat, one per level)
    stands for the index of an entry that exists in state."""
    if not isinstance(path, str):
        return False
    segs = _split(path)

    def fits(i, part):
        if part != "*":
            return segs[i] == part
        entries = get_path(state, ".".join(segs[:i]))
        return (isinstance(entries, list) and re.fullmatch("[0-9]{1,9}", segs[i]) is not None
                and int(segs[i]) < len(entries))

    return any(len(parts) == len(segs) and all(fits(i, p) for i, p in enumerate(parts))
               for parts in (a.split(".") for a in allowed))


def remove_path(state: Any, path: str) -> None:
    segs = _split(path)
    parent = get_path(state, ".".join(segs[:-1])) if len(segs) > 1 else state
    if isinstance(parent, list) and segs[-1].isdigit() and int(segs[-1]) < len(parent):
        del parent[int(segs[-1])]
    elif isinstance(parent, dict):
        parent.pop(segs[-1], None)


# shortcut: own minimal WebSocket server side (text frames, ping, close, no extensions) so
# that applications need no package; replace with the websockets package if more is needed.
class _Connection:
    def __init__(self, rfile, wfile):
        self.rfile, self.wfile = rfile, wfile
        self.lock = threading.Lock()
        self.lang = self.renderer = self.geometry = None
        self.ready = False  # hello accepted
        self.sid = self.user = None  # login option: session id and user name
        self.client = secrets.token_hex(8)  # App.client

    def _frame(self, opcode, payload):
        n = len(payload)
        if n < 126:
            head = struct.pack("!BB", 0x80 | opcode, n)
        elif n < 1 << 16:
            head = struct.pack("!BBH", 0x80 | opcode, 126, n)
        else:
            head = struct.pack("!BBQ", 0x80 | opcode, 127, n)
        with self.lock:
            self.wfile.write(head + payload)
            self.wfile.flush()

    def send(self, msg):
        self._frame(1, json.dumps(msg, ensure_ascii=False).encode("utf-8"))

    def _read(self, n):
        data = self.rfile.read(n)
        if len(data) < n:
            raise ConnectionError("connection closed")
        return data

    def receive(self):
        """Return the next message as dict, or None when the peer closed."""
        buf = b""
        while True:
            b1, b2 = self._read(2)
            opcode, n = b1 & 0x0F, b2 & 0x7F
            if not b2 & 0x80:
                raise ConnectionError("unmasked frame from client")
            if n == 126:
                n = struct.unpack("!H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read(8))[0]
            if n + len(buf) > MAX_MESSAGE:
                raise ConnectionError("message too large")
            mask = self._read(4)
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(self._read(n)))
            if opcode == 8:
                try:
                    self._frame(8, payload[:2])
                except OSError:
                    pass
                return None
            if opcode == 9:
                self._frame(10, payload)
            elif opcode in (0, 1):
                buf += payload
                if b1 & 0x80:
                    try:
                        msg = json.loads(buf.decode("utf-8"))
                    except ValueError:
                        raise ProtocolError("bad_message", "not valid JSON") from None
                    if not isinstance(msg, dict) or not isinstance(msg.get("type"), str):
                        raise ProtocolError("bad_message", "message needs a string field 'type'")
                    return msg
            elif opcode == 2:
                raise ProtocolError("bad_message", "binary frames are not supported")


class Run:
    """One long run, given to the function that App.start_run started. Its methods only take
    notes; the library sends them to the renderers a few times per second."""

    def __init__(self, area: str) -> None:
        self._area = area
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self._lines: collections.deque[dict[str, Any]] = collections.deque(maxlen=RUN_LINES)
        self._nr = 0
        self._news: dict[str, Any] = {}
        self._phase, self._result = "failed", ""
        self._thread: threading.Thread | None = None

    @property
    def cancelled(self) -> bool:
        """True once the user cancelled or the application ends: finish and return soon."""
        return self._cancel.is_set()

    def progress(self, percent: float | None, status: str | None = None) -> None:
        """Set the progress bar (0 to 100, None: duration unknown) and, if given, the text."""
        value = None if percent is None else round(min(100.0, max(0.0, float(percent))), 1)
        with self._lock:
            self._news["percent"] = value
            if status is not None:
                self._news["status"] = str(status)

    def log(self, text: object) -> None:
        """Add a line to the log in the window (the last 200 are kept) and to the logger
        uikit.run. Everybody who sees the window sees it."""
        run_log.info("%s: %s", self._area, text)
        with self._lock:
            self._nr += 1
            self._lines.append({"nr": self._nr, "line": str(text)})
            self._news["last"] = self._nr

    def _take(self) -> dict[str, Any]:
        """What changed since the last call, as state paths."""
        with self._lock:
            news, self._news = self._news, {}
            if "last" in news:
                news["log"] = list(self._lines)
        return {f"{self._area}.{key}": value for key, value in news.items()}

    def _work(self, func: Callable[[Run], object]) -> None:
        try:
            result = func(self)
            self._result = "" if result is None else str(result)
            self._phase = "cancelled" if self.cancelled else "done"
        except BaseException:  # sys.exit() too; the details may be secret, so only to the log
            run_log.exception("%s: the run failed", self._area)


class _Kept:
    """One area of App.keep: its file, what is in it, and per user (me.*) or for all."""

    def __init__(self, file: Path, users: bool, text: str, value: Any) -> None:
        self.file, self.users, self.text, self.value = file, users, text, value


class App:
    """One application window: template + state + event handlers.

    template  path of the template file (*.ui.json)
    state     initial state (dict); the application changes it with set()/remove()
    theme     path of a theme file; default: themes/default.theme.json
    mode      "light", "dark" or "system"
    lang      fixed language code; default: what the renderer asks for, else default_lang
    region    fixed region for dates and numbers with a format, e.g. "de-DE" or "iso"; default: the one
              of the user's browser or system
    renderer  "web" (browser) or "native" (run() opens the native display program instead);
              fixed per project. "native" refuses templates with web-only elements.
    doc       use this template (dict) instead of reading the file; language files are
              still found relative to the template path
    host/port where to listen; port 0 = any free port
    token     True = random access token (local use); False = none (behind a reverse proxy
              that does TLS and login)
    users     path of a user file (tools/uikit_user.py), or a function check(name, password)
              -> True for the application's own user database: switches the login option
              on. Web renderer only; the access token is off then. Handlers read the name of
              the user who caused the event from app.user.
    user_header  name of the header in which a reverse proxy passes the logged-in user (e.g.
              "Remote-User"); no own login, no access token. Only safe if nothing but the
              proxy reaches the port, so host must be local unless trust_proxy=True.
    tls       (certificate file, key file): serve https/wss instead of http/ws
    session_idle  seconds without activity after which a login ends (default 8 hours)
    icon      PNG file, square, at least 512 x 512: the icon of the browser tab. Without access token
              (users, user_header or token=False) the browser can also install the application, over
              https or on localhost. Web only; everybody who reaches the port can read the icon.

    With users or user_header every user has an own state under "me" (me.filter, me.role):
    state["me"] holds the defaults each user starts with. Without them "me" is a normal path.
    """

    def __init__(self, template: StrPath, state: dict[str, Any] | None = None, theme: StrPath | None = None,
                 mode: str = "system", lang: str | None = None, host: str = "127.0.0.1", port: int = 0,
                 token: bool = True, renderer: str = "web", doc: dict[str, Any] | None = None,
                 users: StrPath | Callable[[str, str], bool] | None = None,
                 tls: tuple[StrPath, StrPath] | None = None, session_idle: float = 8 * 3600,
                 user_header: str | None = None, trust_proxy: bool = False, icon: StrPath | None = None,
                 region: str | None = None) -> None:
        if renderer not in ("web", "native"):
            raise ValueError(f"renderer must be 'web' or 'native', not {renderer!r}")
        if renderer == "native" and (users or tls or user_header):
            raise ValueError("users, user_header and tls are for the web renderer only")
        if users and user_header:
            raise ValueError("users and user_header exclude each other")
        if user_header and host not in LOCAL_HOSTS and not trust_proxy:
            raise ValueError("user_header trusts whoever reaches the port: listen on 127.0.0.1 or ::1 "
                             "behind the proxy, or pass trust_proxy=True if a firewall lets only the proxy in")
        self.user_header = user_header
        if user_header:
            token = False  # the proxy decides who comes in
        self.renderer = renderer
        self.template_path = Path(template)
        self.theme_path = Path(theme) if theme else DEFAULT_THEME
        self.state = state if state is not None else {}
        self.mode, self.lang, self.region = mode, lang, _region(region)
        self.host, self.port = host, port
        self.tls = tls
        self.frame_ancestors = "'self'"  # who may show the page in a frame, as in Content-Security-Policy
        self._icon = _read_icon(icon) if icon else None
        self.login = auth.Login(users, session_idle) if users else None
        self._local = threading.local()
        if self.login:
            token = False  # a token in the address would be a way around the login
            if not tls:
                log.warning("login without TLS: passwords and session cookies cross the network unencrypted")
        self.token = secrets.token_urlsafe(32) if token else None
        if not token and not self.login and not user_header and host in LOCAL_HOSTS:
            log.warning("running without access token on %s", host)
        self._multi = bool(self.login or user_header)
        self._mine, self._langs, self._regions = {}, {}, {}  # per user: {"me": state}, language, region
        self._links: dict[str | None, dict[str, str]] = {}  # per user (None without login): what the address shows
        self._handlers, self._rows, self._routes, self._downloads = {}, {}, {}, {}
        self._conns = set()
        self._runs: dict[str, Run] = {}  # by area, only while they run
        self._kept: dict[str, _Kept] = {}  # by path
        self._keep_timer: threading.Timer | None = None
        self._lock = threading.RLock()
        self._server = None
        self.load(doc)

    # ---- template, theme, languages -------------------------------------------------

    def load(self, doc: dict[str, Any] | None = None) -> None:
        """(Re)read template, theme and language files; raises ValueError if they are invalid.
        doc: use this template (dict) instead of the file, e.g. an unsaved draft; language
        files are still found relative to the template path."""
        schema = check.load_schema("template.schema.json")
        if doc is None:
            doc = json.loads(self.template_path.read_text(encoding="utf-8"))
        problems = check.check_template(doc, self.template_path.parent, schema, self.renderer, self.state)
        errors = [p for p in problems if not p.startswith(("state:", "warning:"))]
        if errors:
            raise ValueError(f"{self.template_path}: " + "; ".join(errors))
        for p in problems:
            log.warning("%s: %s", self.template_path.name, p)
        theme_errors = [p for p in check.check_file(self.theme_path) if not p.startswith("warning:")]
        if theme_errors:
            raise ValueError(f"{self.theme_path}: " + "; ".join(theme_errors))
        i18n = {lang: json.loads((self.template_path.parent / rel).read_text(encoding="utf-8"))
                for lang, rel in doc.get("i18n", {}).items()}
        writable = set(writable_paths(doc["root"]))
        with self._lock:
            self.template = doc
            self.theme = json.loads(self.theme_path.read_text(encoding="utf-8"))
            self.i18n = i18n
            self._writable = writable
        self._reinit()

    def _lang_for(self, conn):
        for lang in (self._langs.get(conn.user), self.lang, conn.lang, self.template.get("default_lang")):
            if lang in self.i18n:
                return lang
        return self.template.get("default_lang") or "en"

    def _init_message(self, conn):
        lang = self._lang_for(conn)
        # me and {uikit.user} differ per user, so they are added here and never part of self.state
        state = self.state
        if conn.user:
            state = {**self.state, "me": self._store(conn.user)["me"], "uikit": {"user": conn.user}}
        region = self._regions.get(conn.user, self.region)
        return {"type": "init", "protocol": PROTOCOL, "template": self.template, "theme": self.theme,
                "mode": self.mode, "lang": lang, **({"region": region} if region else {}),
                "i18n": self.i18n.get(lang, {}), "state": state}

    def _reinit(self, conns=None):
        with self._lock:
            for conn in list(self._conns) if conns is None else conns:
                self._send(conn, self._init_message(conn))

    def set_lang(self, lang: str) -> None:
        """Switch to this language: inside a handler for the user who caused it (all users
        without login), otherwise for everybody."""
        if lang not in self.i18n:
            raise ValueError(f"language {lang!r} is not declared in the template")
        user = getattr(self._local, "user", None)
        if user is None:
            self.lang = lang
        else:
            self._langs[user] = lang
        with self._lock:
            self._reinit(self._user_conns())

    def set_region(self, region: str | None) -> None:
        """Show dates and numbers with a format as this region writes them, e.g. "de-CH" or "iso";
        None: as the user's browser or system says. For whom: as set_lang. A region without
        formats of its own (web/regions.js) is shown like "iso"."""
        region = _region(region)
        user = getattr(self._local, "user", None)
        with self._lock:
            if region == (self.region if user is None else self._regions.get(user, self.region)):
                return  # so it may be called with the stored choice on every uikit.connect
            if user is None:
                self.region = region
            else:
                self._regions[user] = region
            self._reinit(self._user_conns())

    def set_mode(self, mode: str) -> None:
        if mode not in ("light", "dark", "system"):
            raise ValueError("mode must be light, dark or system")
        self.mode = mode
        self._reinit()

    # ---- state ----------------------------------------------------------------------

    def _who(self, user):
        """User whose me.* state is meant: user=, else the one who caused the handler."""
        if user is not None and not self._multi:
            raise ValueError("user= needs the login option or user_header")
        user = user if user is not None else getattr(self._local, "user", None)
        if self._multi and user is None:
            raise ValueError("me.* outside a handler needs user=")
        return user

    def _store(self, user):
        """State dict that holds me.* for this user; without users it is the shared state."""
        if user is None:
            return self.state
        # shortcut: the state of a user stays in memory until the restart; drop it in a
        # uikit.disconnect handler if there are many short-lived users
        if user not in self._mine:
            self._mine[user] = {"me": copy.deepcopy(self.state.get("me", {}))}
            for path, kept in self._kept.items():
                if kept.users and user in kept.value:
                    set_path(self._mine[user], path, copy.deepcopy(kept.value[user]))
        return self._mine[user]

    def _user_conns(self, user=None):
        """Connections of this user (default: the one who caused the handler); all without."""
        user = user if user is not None else getattr(self._local, "user", None)
        return [c for c in self._conns if c.user == user] if user is not None else list(self._conns)

    def get(self, path: str, default: Any = None, user: str | None = None) -> Any:
        """A state value. me.* is the value of the user who caused the handler, or of user=."""
        with self._lock:
            return get_path(self._store(self._who(user)) if _is_me(path) else self.state, path, default)

    def set(self, path: str, value: Any, user: str | None = None) -> None:
        """Set a state value and send the change to all renderers (me.*: to that user's)."""
        self.update({path: value}, user)

    def update(self, values: Mapping[str, Any], user: str | None = None) -> None:
        """Set several state values in one patch: {path: value, ...}. me.* as in set()."""
        with self._lock:
            who = self._who(user) if any(_is_me(p) for p in values) else None
            shared, mine = [], []
            for path, value in values.items():
                set_path(self._store(who) if _is_me(path) else self.state, path, value)
                (mine if _is_me(path) else shared).append({"path": path, "value": value})
                self._touch(path)
            if shared:
                self._broadcast({"type": "patch", "ops": shared})
            if mine:
                self._broadcast({"type": "patch", "ops": mine}, conns=self._user_conns(who))

    def remove(self, path: str, user: str | None = None) -> None:
        with self._lock:
            mine = _is_me(path)
            who = self._who(user) if mine else None
            remove_path(self._store(who) if mine else self.state, path)
            self._touch(path)
            self._broadcast({"type": "patch", "ops": [{"path": path, "remove": True}]},
                            conns=self._user_conns(who) if mine else None)

    # ---- state kept in a file ---------------------------------------------------------

    def keep(self, path: str, file: StrPath) -> None:
        """Keep the state below path in a JSON file, e.g. keep("me.view", "view.json"): read
        now, written shortly after each change and at the end. Call it before run(). With users
        or user_header a me.* path has one entry per user in the file. A missing file is normal,
        a broken one is renamed to *.bak; no problem with the file stops the application, it is
        only logged. At most 64 KB per user; no secrets, the file is plain text."""
        file, users = Path(file), self._multi and _is_me(path)
        text, value = "", {}
        try:
            text = file.read_text(encoding="utf-8")
            value = json.loads(text)
            if users and not isinstance(value, dict):
                raise ValueError("not an object with one entry per user")
        except FileNotFoundError:
            pass
        except OSError as e:  # do not write either: that could destroy what is in it
            log.error("%s cannot be read, %s is not kept: %s", file, path, e)
            return
        except ValueError as e:
            log.error("%s is broken, renamed to %s.bak: %s", file, file.name, e)
            text, value = "", {}
            try:
                os.replace(file, f"{file}.bak")
            except OSError as e2:
                log.error("%s cannot be renamed, %s is not kept: %s", file, path, e2)
                return
        with self._lock:
            if text and not users:
                self.update({path: value})
            self._kept[path] = _Kept(file, users, text, value)

    def _touch(self, path):
        """path changed: save soon if it is kept."""
        if self._keep_timer is None and any(f"{path}.".startswith(f"{k}.") or k.startswith(f"{path}.")
                                            for k in self._kept):
            self._keep_timer = threading.Timer(KEEP_DELAY, self._save_kept)
            self._keep_timer.daemon = True
            self._keep_timer.start()

    def _save_kept(self):
        with self._lock:
            if self._keep_timer:
                self._keep_timer.cancel()
                self._keep_timer = None
            for path, kept in self._kept.items():
                try:
                    self._save(path, kept)
                except (OSError, TypeError, ValueError) as e:  # not JSON: a value the application set
                    log.error("%s not saved to %s: %s", path, kept.file, e)

    def _save(self, path, kept):
        def fits(value, who):
            size = len(json.dumps(value))
            if size > KEEP_MAX:
                log.error("%s%s not saved: %s bytes, at most %s", path, who, size, KEEP_MAX)
            return size <= KEEP_MAX

        if kept.users:
            default = get_path(self.state, path)
            for user, store in self._mine.items():
                value = get_path(store, path)
                # a user who changed nothing gets no entry, so that new defaults still reach them
                if (user in kept.value or value != default) and fits(value, f" of {user}"):
                    kept.value[user] = copy.deepcopy(value)
            value = kept.value
            if not value and not kept.text:
                return
        else:
            value = get_path(self.state, path)
            if (value is None and not kept.text) or not fits(value, ""):
                return
        text = json.dumps(value, indent=1)  # ASCII: half a surrogate pair from a renderer cannot stop the saving
        if text != kept.text:
            temp = Path(f"{kept.file}.tmp")
            temp.write_text(text, encoding="utf-8")
            os.replace(temp, kept.file)  # whole or not at all
            kept.text = text

    def notify(self, text: str, level: str = "info", timeout: float | None = None,
               desktop: bool = False, event: str | None = None) -> None:
        """Show a short message (toast): inside a handler to the user who caused it (all
        windows without login), otherwise in all renderers.
        desktop: as a message of the desktop instead, also while the window is hidden; a click on
        it sends event (without data). Native program on Linux only, elsewhere it stays a toast.
        The desktop may keep the text in its history and show it on the lock screen."""
        msg = {"type": "notify", "level": level, "text": text}
        if timeout is not None:
            msg["timeout"] = timeout
        if desktop:
            msg["desktop"] = True
            if event:
                msg["event"] = event
        with self._lock:  # a window that connects right now must not be missed
            self._broadcast(msg, conns=self._user_conns())

    def link(self, /, **params: str) -> None:
        """Show these values in the address of the browser, /?view=tasks&task=123, as a new
        history step in the tab that caused the handler; without values the address is / again.
        Opening such an address, and Back and Forward, call the "uikit.link" handler. Only
        identifiers, never contents: addresses end up in the logs of proxies. Values are strings.
        With several users only inside a handler. The native program has no address: no effect."""
        params, user = _link_params(params), self.user
        if self._multi and user is None:
            raise RuntimeError("link() with several users works only inside a handler")
        with self._lock:
            if params == self._links.get(user, {}):
                return
            self._links[user] = params
            # a handler that corrects a link that was just opened replaces it, else Back would lead to it again
            step = None if getattr(self._local, "opening", False) else getattr(self._local, "conn", None)
            self._show_link(user, params, step)

    def _show_link(self, user, params, step=None, skip=None):
        """Send the address to the browser tabs of the user; only the tab `step` gets a history step."""
        for conn in self._user_conns(user):
            if conn.renderer == "web" and conn is not skip:
                self._send(conn, {"type": "link", "params": params, "push": conn is step})

    def _open_link(self, conn, params, skip=None):
        """A link was opened, or Back or Forward used (the tab then has the address already: skip)."""
        try:
            params = _link_params(params)
        except ValueError as e:
            return log.warning("link from the renderer ignored: %s", e)  # never its values
        if "uikit.link" not in self._handlers:
            return None
        with self._lock:
            self._links[conn.user] = params
            self._show_link(conn.user, params, skip=skip)
        return self._reserved("uikit.link", dict(params))

    def refresh_rows(self, table_id: str, user: str | None = None) -> None:
        """Tell renderers that the rows of a paged table changed; they request them again.
        Inside a handler only those of the user who caused it (all without login), with user=
        only those of that user."""
        with self._lock:
            self._broadcast({"type": "rows", "id": table_id, "reset": True, "offset": 0, "total": 0, "rows": []},
                            conns=self._user_conns(None if user is None else self._who(user)))

    def _targets(self):
        """Inside a handler: the connection that caused it; otherwise all connections."""
        conn = getattr(self._local, "conn", None)
        return [conn] if conn in self._conns else list(self._conns)

    def focus(self, element_id: str) -> None:
        """Put the keyboard focus on the element with this id (native: input fields only).
        Inside a handler only in the window that caused the event, otherwise in all."""
        with self._lock:
            for conn in self._targets():
                self._send(conn, {"type": "focus", "id": element_id})

    def logout(self, name: str) -> int:
        """End all sessions of user name at once (after deleting or locking the user or
        resetting the password); the user's open windows get logged_out. Returns the number
        of sessions ended; 0 without the login option."""
        if not self.login:
            return 0
        sids = set(self.login.end(name))
        with self._lock:
            for conn in [c for c in self._conns if c.sid in sids]:
                self._kick(conn)
        return len(sids)

    def download(self, data: bytes | str, name: str, mime: str | None = None) -> None:
        """Let the browser save data (bytes, or str as UTF-8) as file name. Inside a handler
        only the browser that caused the event, otherwise all. Web renderer only: for the
        native program a warning is logged and nothing happens. The link works once, for
        DOWNLOAD_TTL seconds, and with the login option only in the same login."""
        if isinstance(data, str):
            data = data.encode("utf-8")
        mime = mime or mimetypes.guess_type(name)[0] or "application/octet-stream"
        now = time.monotonic()
        with self._lock:
            self._downloads = {k: v for k, v in self._downloads.items() if v[3] > now}
            for conn in self._targets():
                if conn.renderer != "web":
                    log.warning("download %r: the %s renderer cannot save files", name, conn.renderer)
                    continue
                key = secrets.token_urlsafe(32)
                self._downloads[key] = (name, mime, data, now + DOWNLOAD_TTL, conn.sid or conn.user)
                self._send(conn, {"type": "download", "url": f"/download/{key}", "name": name})

    def post_message(self, data: Mapping[str, Any]) -> None:
        """Hand a JSON object to the scripts in the page (window.postMessage), e.g. a browser
        extension. Only inside a handler and only to the window that caused the event. Needs
        on_message in the template's window; every script in that page can read it. Web renderer
        only: for the native program a warning is logged."""
        conn = getattr(self._local, "conn", None)
        if conn is None:
            raise RuntimeError("post_message works only inside a handler")
        if conn.renderer != "web":
            log.warning("post_message: the %s renderer has no page", conn.renderer)
            return
        with self._lock:
            if conn in self._conns:
                self._send(conn, {"type": "message", "data": dict(data)})

    def choose_file(self, event: str, mode: str = "open", filters: Mapping[str, str] | None = None,
                    name: str | None = None) -> None:
        """Let the user pick a file or folder in the native file dialog. The answer comes as
        event `event` with {"path": "..."}, or {"path": None} if the user cancelled.
        mode: "open", "save" or "folder". filters: {"Tax case": "*.estcase"}; name: suggested
        file name for "save". Inside a handler only the window that caused the event,
        otherwise all. Native renderer only: for the web renderer a warning is logged."""
        if mode not in ("open", "save", "folder"):
            raise ValueError(f"mode must be open, save or folder, not {mode!r}")
        if not isinstance(event, str) or not event:
            raise ValueError("event must be a non-empty event name")
        msg = {"type": "choose_file", "event": event, "mode": mode, "filters": filters or {}, "name": name}
        with self._lock:
            for conn in self._targets():
                if conn.renderer != "native":
                    log.warning("choose_file %r: the %s renderer has no file dialog", event, conn.renderer)
                    continue
                self._send(conn, msg)

    def window(self, visible: bool | None = None, focus: bool | None = None,
               position: Sequence[float] | str | None = None, size: Sequence[float] | None = None,
               on_top: bool | None = None, maximized: bool | None = None) -> None:
        """Control the native window; only the given arguments change. visible: show or hide
        (a hidden window keeps its connection); focus=True: bring it to the front; position:
        (x, y) or "pointer" (at the mouse, X11 only); size: (width, height); on_top: keep
        above other windows; maximized: maximize or restore (size is applied first, so
        restoring in the same call may undo it: call size separately). The window is kept on the screen. On Wayland position, "pointer"
        and focus have no effect (the program logs it once). Inside a handler only the window
        that caused the event, otherwise all. The web renderer ignores it (nothing is sent)."""
        def pair(name, v):
            if not (isinstance(v, (list, tuple)) and len(v) == 2 and all(isinstance(n, (int, float)) for n in v)):
                raise ValueError(f"{name} must be two numbers, not {v!r}")
            return list(v)
        msg = {"type": "window"}
        for name, v in (("visible", visible), ("focus", focus), ("on_top", on_top), ("maximized", maximized)):
            if v is not None:
                if not isinstance(v, bool):
                    raise ValueError(f"{name} must be True or False, not {v!r}")
                msg[name] = v
        if position is not None:
            msg["position"] = "pointer" if position == "pointer" else pair("position", position)
        if size is not None:
            msg["size"] = pair("size", size)
        with self._lock:
            for conn in self._targets():
                if conn.renderer == "native":
                    self._send(conn, msg)

    # ---- long runs ------------------------------------------------------------------

    def start_run(self, area: str, func: Callable[[Run], object]) -> bool:
        """Run func(run) in the background and show it in the state below area: running, phase
        (running, cancelling, done, cancelled, failed), percent, status, log (the last 200
        lines, {"nr", "line"}), last (nr of the newest) and result (what func returned, as
        text). Returns False and does nothing if a run in this area is still going. An
        exception ends in phase failed; its details are only in the application log. All users
        see the run."""
        if not area or _is_me(area):
            raise ValueError("area must be a shared state path, not me.*")
        with self._lock:
            if area in self._runs:
                return False
            run = Run(area)
            self.update({f"{area}.{key}": value for key, value in {
                "running": True, "phase": "running", "percent": None, "status": "", "log": [], "last": None,
                "result": ""}.items()})
            run._thread = threading.Thread(target=run._work, args=(func,), daemon=True, name=f"uikit-run-{area}")
            run._thread.start()
            self._runs[area] = run
        threading.Thread(target=self._watch, args=(run,), daemon=True, name="uikit-run-watch").start()
        return True

    def _watch(self, run):
        """Send what the run noted, in batches: a fast loop must not flood the renderers."""
        while run._thread.is_alive():
            run._thread.join(0.1)
            news = run._take()
            if news:
                self.update(news)
        with self._lock:
            del self._runs[run._area]
            self.update(run._take())
            # without a number the bar would go on moving after the end
            percent = 100 if run._phase == "done" else self.get(f"{run._area}.percent") or 0
            self.update({f"{run._area}.{key}": value for key, value in {
                "running": False, "phase": run._phase, "percent": percent, "result": run._result}.items()})

    def cancel_run(self, area: str) -> bool:
        """Ask the run in this area to stop: run.cancelled becomes True, the phase cancelling
        until its function returns. Returns False if nothing runs there."""
        with self._lock:
            run = self._runs.get(area)
            if run and not run.cancelled:
                run._cancel.set()
                self.set(f"{area}.phase", "cancelling")
            return run is not None

    def _end_runs(self):
        """Cancel all runs and wait for them, at most RUN_GRACE seconds."""
        deadline = time.monotonic() + RUN_GRACE
        while True:
            with self._lock:  # a run may end the application itself: do not wait for that one
                areas = [a for a, run in self._runs.items() if run._thread is not threading.current_thread()]
            if not areas:
                return
            if time.monotonic() > deadline:
                log.warning("ending without waiting longer for: %s", ", ".join(areas))
                return
            for area in areas:
                self.cancel_run(area)
            time.sleep(0.05)

    # ---- handlers -------------------------------------------------------------------

    def on(self, name: str) -> Callable[[F], F]:
        """Decorator: handler(data) for an event name from the template. "*" catches the rest;
        that handler is called as handler(name, data). Reserved, never reaching "*":
        "uikit.connect" when a window is connected and has its first picture, "uikit.disconnect"
        when it closes its connection, both with {"renderer": "web"|"native", "user": name or
        None}; the native program adds "geometry" {x, y, width, height} to "uikit.connect"
        (the window's on_close has it too). app.user is set, so app.set("me.role", ...) there reaches that user only.
        "uikit.link" with the values of the address as strings when a link such as
        /?view=tasks&task=123 is opened (after uikit.connect) and on Back and Forward; {} is the
        plain address. Anybody can write such an address: check the values, also whether the
        user may see that record, then set the state yourself. See link().
        Events from buttons and on_submit carry
        the content of secret inputs of the same window or dialog in data["secrets"][id];
        never log or store them."""
        def register(func: F) -> F:
            self._handlers[name] = func
            return func
        return register

    def rows(self, table_id: str) -> Callable[[F], F]:
        """Decorator: provider(offset, count, sort) -> (total, rows) for a paged table.
        sort is None or {"key": ..., "dir": "asc"|"desc"}."""
        def register(func: F) -> F:
            self._rows[table_id] = func
            return func
        return register

    def route(self, path: str, methods: Iterable[str] = ("GET",), public: bool = False) -> Callable[[F], F]:
        """Decorator: handler(request) for an own HTTP path beside the window, e.g. a health
        check or a JSON API. "/api/devices/{id}" takes any text in place of {id}, one segment, in
        request.params["id"]; a fixed path wins over one with placeholders, then the first
        registered. One handler per path and method. The paths of the framework (/, /ws, /login,
        /download/..., files of the web renderer) cannot be taken, nor the first segment by a placeholder.
        request: method, path, params (dict of str), query (dict of lists), headers, body (bytes), user.
        The handler returns (status, body) or (status, body, headers dict); body is bytes,
        str (text/plain), dict or list (JSON) or None.
        public=False: needs the login (login option) or, else, the access token as header
        'Authorization: Bearer <token>'. public=True: no check, the handler does its own."""
        fixed = path.split("{")[0].strip("/")  # "" for "/{x}": WEB_DIR itself, so refused
        if (not path.startswith("/") or path in RESERVED_PATHS or path.startswith("/download/")
                or "?" in path or "#" in path or (WEB_DIR / fixed).exists()):
            raise ValueError(f"route {path!r} is reserved by the framework or not a plain path")
        names = [s[1:-1] for s in path.split("/") if s.startswith("{") and s.endswith("}")]
        if (not all(n.isidentifier() for n in names) or len(set(names)) < len(names)
                or path.count("{") != len(names) or path.count("}") != len(names)):
            raise ValueError(f"route {path!r}: a placeholder is a whole segment with a name of its own, /{{id}}")
        wanted = {m.upper() for m in methods}

        def shape(p):
            return re.sub(r"\{\w+\}", "{}", p)

        def register(func: F) -> F:
            for other, handlers in self._routes.items():
                if shape(other) == shape(path) and wanted & handlers.keys():
                    raise ValueError(f"route {path!r} has a handler for {', '.join(sorted(wanted & handlers.keys()))} already")
            self._routes.setdefault(path, {}).update({m: (func, public) for m in wanted})
            return func
        return register

    def _find_route(self, method, path):
        """(handler, public, params) for a request; handler None: not with this method; None: no such path."""
        found = None
        for route in sorted(list(self._routes), key=lambda r: "{" in r):  # fixed paths first, else as registered
            params = _match_route(route, path)
            if params is not None:
                found = (*self._routes[route].get(method, (None, False)), params)
                if found[0]:
                    break
        return found

    # ---- connections ----------------------------------------------------------------

    @property
    def user(self) -> str | None:
        """Inside a handler or rows provider: name of the logged-in user who caused the call.
        None without the login option or outside a handler."""
        return getattr(self._local, "user", None)

    @property
    def client(self) -> str | None:
        """Inside a handler or rows provider: random id of the connection that caused the call,
        the same from uikit.connect to uikit.disconnect; a new one after a reconnect. None
        outside a handler. It says which window it is, not who sits there."""
        return getattr(getattr(self._local, "conn", None), "client", None)

    def _alive(self, conn, touch=False):
        return not self.login or self.login.user(conn.sid, touch) is not None

    def _kick(self, conn):
        """The login behind this connection ended: tell the renderer and stop serving it."""
        self._conns.discard(conn)
        try:
            conn.send({"type": "error", "code": "logged_out", "message": "login ended"})
        except (OSError, ValueError):  # ValueError: the connection was closed meanwhile
            pass

    def _send(self, conn, msg):
        # an ended login is noticed at the next message in either direction; the page's `ping`
        # comes every 30 s, so an idle window does not keep its last picture for long
        if not self._alive(conn):
            return self._kick(conn)
        try:
            conn.send(msg)
        except (OSError, ValueError) as e:  # ValueError: the connection was closed meanwhile
            log.debug("send failed, dropping connection: %s", e)
            self._conns.discard(conn)

    def _broadcast(self, msg, skip=None, conns=None):
        with self._lock:
            for conn in list(self._conns) if conns is None else conns:
                if conn is not skip:
                    self._send(conn, msg)

    def _hello(self, conn, msg):
        if msg["type"] != "hello":
            raise ProtocolError("bad_message", "first message must be hello")
        if msg.get("protocol") != PROTOCOL:
            raise ProtocolError("protocol_mismatch",
                                f"renderer speaks {msg.get('protocol')}, application speaks {PROTOCOL}")
        if self.token is not None and not hmac.compare_digest(str(msg.get("token", "")), self.token):
            raise ProtocolError("bad_token", "access token missing or wrong")
        conn.lang = msg.get("lang") if isinstance(msg.get("lang"), str) else None
        conn.renderer = msg.get("renderer")
        conn.geometry = msg.get("geometry") if isinstance(msg.get("geometry"), dict) else None
        with self._lock:  # init and registration together, so that no patch is lost in between
            conn.send(self._init_message(conn))
            conn.ready = True
            self._conns.add(conn)
        log.info("renderer connected (%s)", msg.get("renderer", "?"))

    def _dispatch(self, conn, msg):
        kind = msg["type"]
        if kind == "change":
            path = msg.get("path")
            mine = isinstance(path, str) and _is_me(path)
            with self._lock:
                if not may_write(path, self._writable, self._store(conn.user) if mine else self.state) or "value" not in msg:
                    raise ProtocolError("bad_message", f"change to {path!r} is not allowed by the template")
                set_path(self._store(conn.user) if mine else self.state, path, msg["value"])
                self._touch(path)
                self._broadcast({"type": "patch", "ops": [{"path": path, "value": msg["value"]}]}, skip=conn,
                                conns=self._user_conns(conn.user) if mine else None)
        elif kind == "event":
            name = msg.get("name")
            data = msg.get("data") if isinstance(msg.get("data"), dict) else {}
            if name == "uikit.logout":  # reserved: ends the own login, in all its windows
                if self.login:
                    self.login.logout(conn.sid)
                    with self._lock:
                        for c in [c for c in self._conns if c.sid == conn.sid]:
                            self._kick(c)
                return
            if name in RESERVED_EVENTS:
                raise ProtocolError("bad_message", f"event {name!r} is reserved")
            handler = self._handlers.get(name)
            try:
                if handler:
                    handler(data)
                elif "*" in self._handlers:
                    self._handlers["*"](name, data)
                else:
                    log.warning("no handler for event %r", name)
            except Exception:
                log.exception("handler for event %r failed", name)
                self._send(conn, {"type": "notify", "level": "error",
                                  "text": f"Internal error while handling '{name}'. See the application log."})
        elif kind == "rows_request":
            table_id, provider = msg.get("id"), self._rows.get(msg.get("id"))
            offset, count = msg.get("offset", 0), msg.get("count", 100)
            if provider is None or not isinstance(offset, int) or not isinstance(count, int) or offset < 0:
                raise ProtocolError("bad_message", f"rows_request for {table_id!r} cannot be answered")
            sort = msg.get("sort") if isinstance(msg.get("sort"), dict) else None
            try:
                total, rows = provider(offset, max(0, min(count, MAX_ROWS)), sort)
            except Exception:
                log.exception("rows provider for %r failed", table_id)
                total, rows = 0, []
                self._send(conn, {"type": "notify", "level": "error",
                                  "text": f"Internal error while loading '{table_id}'. See the application log."})
            self._send(conn, {"type": "rows", "id": table_id, "offset": offset, "total": total, "rows": list(rows)})
        elif kind == "link":
            self._open_link(conn, msg.get("params"), skip=conn)
        elif kind == "error":
            log.error("renderer reports %s: %s", msg.get("code"), msg.get("message"))
        else:
            self._send(conn, {"type": "error", "code": "unknown_type", "message": f"unknown message type {kind!r}"})

    def _serve_connection(self, conn):
        self._local.user, self._local.conn = conn.user, conn  # one thread per connection
        try:
            while True:
                try:
                    msg = conn.receive()
                    if msg is None:
                        return
                    if not self._alive(conn, touch=msg["type"] != "ping"):  # sent by an unused window too
                        return self._kick(conn)
                    if conn.ready:
                        self._dispatch(conn, msg)
                    else:
                        self._hello(conn, msg)
                        data = {"renderer": conn.renderer, "user": conn.user}
                        if conn.geometry:  # native: where the window is, to restore it later
                            data["geometry"] = conn.geometry
                        link = msg.get("link") or {}
                        # not after a mere reconnect: the state is newer than the address then
                        opens = link and (msg.get("opened") is True or conn.user not in self._links)
                        self._reserved("uikit.connect", data)
                        if opens:
                            self._open_link(conn, link)
                        elif conn.renderer == "web" and self._links.get(conn.user, link) != link:
                            self._send(conn, {"type": "link", "params": self._links[conn.user], "push": False})
                except ProtocolError as e:
                    log.warning("protocol error %s: %s", e.code, e)
                    conn.send({"type": "error", "code": e.code, "message": str(e)})
                    if not conn.ready or e.code in ("protocol_mismatch", "bad_token"):
                        return
        except (ConnectionError, OSError) as e:
            log.debug("connection ended: %s", e)
        finally:
            self._conns.discard(conn)
            if conn.ready:
                log.info("renderer disconnected")
                self._reserved("uikit.disconnect", {"renderer": conn.renderer, "user": conn.user})

    def _reserved(self, name, data):
        """Call the handler of a reserved event; they never reach "*"."""
        handler = self._handlers.get(name)
        self._local.opening = True  # see link()
        try:
            if handler:
                handler(data)
        except Exception:
            log.exception("handler for event %r failed", name)
        finally:
            self._local.opening = False

    # ---- server ---------------------------------------------------------------------

    def _title(self, lang):
        """The window title for pages outside the window; its {placeholders} stay as they are."""
        title = str(self.template["root"].get("title", "uikit"))
        if title.startswith("@"):
            texts = self.i18n.get(lang) or self.i18n.get(self.template.get("default_lang"), {})
            title = texts.get(title[1:], title[1:])
        return title

    def _index(self, page):
        """index.html with the icon. Never a manifest next to an access token: the installed
        application would start without it."""
        if not self._icon:
            return page
        links = '  <link rel="icon" type="image/png" href="icon.png">\n'
        if not self.token:
            links += ('  <link rel="apple-touch-icon" href="icon.png">\n'
                      '  <link rel="manifest" href="manifest.webmanifest" crossorigin="use-credentials">\n')
        return page.replace(b"</head>", links.encode() + b"</head>", 1)

    def _manifest(self, lang):
        colors = self.theme["dark" if self.mode == "dark" else "light"]
        size = self._icon[1]
        return json.dumps({
            "name": re.sub(r"\{[^{}]*\}", "", self._title(lang)).strip(" -–—|:") or "uikit",
            "start_url": "/", "scope": "/", "display": "standalone",
            "background_color": colors["background"], "theme_color": colors["primary"],
            "icons": [{"src": "icon.png", "sizes": f"{size}x{size}", "type": "image/png"}],
        }).encode()

    def start(self) -> str:
        """Start listening in a background thread; returns the URL (without token)."""
        app = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            disable_nagle_algorithm = True  # else a body waits up to 40 ms behind its header, for each of ~150 files

            def log_message(self, fmt, *args):
                # without the values of a direct link
                log.debug("http %s", re.sub(r"\?.*?(?= HTTP/|$)", "?...", fmt % args, flags=re.DOTALL))

            def to(self, path):
                """This own path with the query of the request: the values of a direct link go along."""
                query = urlsplit(self.path).query
                return path + (f"?{query}" if query else "")

            def same_origin(self):
                # a page from another site must not be able to talk to this application
                origin = self.headers.get("Origin")
                if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                    log.warning("request refused: origin %s does not match host %s", origin, self.headers.get("Host"))
                    return False
                return True

            def reply(self, status, body=b"", headers=()):
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                # not "no-referrer": with it browsers send "Origin: null" on the login POST and same_origin refuses it
                self.send_header("Referrer-Policy", "same-origin")
                self.end_headers()
                self.wfile.write(body)

            def page_lang(self):
                return app.lang or ("de" if self.headers.get("Accept-Language", "").lower().startswith("de") else "en")

            def login_page(self, status=200, problem=None):
                lang = self.page_lang()
                self.reply(status, auth.login_page(app._title(lang), app.theme, app.mode, lang, problem), [
                    ("Content-Type", "text/html; charset=utf-8"),
                    ("Content-Security-Policy",
                     "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")])

            def header_user(self):
                """user_header option: the user name the reverse proxy sent, else None."""
                name = (self.headers.get(app.user_header) or "").strip() if app.user_header else ""
                return name[:256] or None

            def session(self):
                found = re.search(rf"(?:^|;\s*){cookie_name}=([\w-]+)", self.headers.get("Cookie", ""))
                return found.group(1) if found else None

            def own_route(self, method, path):
                """Serve an app.route() path; False if there is none."""
                found = app._find_route(method, path)
                if not found:
                    return False
                func, public, params = found
                length = self.headers.get("Content-Length", "0")
                user = self.header_user()
                if not public and (app.login or app.user_header):
                    user = user or (app.login and app.login.user(self.session()))
                    allowed = user is not None
                else:
                    allowed = public or app.token is None or hmac.compare_digest(
                        self.headers.get("Authorization", ""), f"Bearer {app.token}")
                problem = (405 if not func else 401 if not allowed
                           else 403 if method != "GET" and not self.same_origin()
                           else 413 if not length.isdigit() or int(length) > MAX_MESSAGE else None)
                if problem:
                    self.close_connection = True  # the body stays unread
                    self.send_error(problem)
                    return True
                app._local.user = user
                request = SimpleNamespace(method=method, path=path, params=params,
                                          query=parse_qs(urlsplit(self.path).query), headers=self.headers,
                                          body=self.rfile.read(int(length)), user=user)
                try:
                    status, body, *rest = func(request)
                    headers = dict(rest[0]) if rest else {}
                    if isinstance(body, (dict, list)):
                        body, ctype = json.dumps(body, ensure_ascii=False).encode("utf-8"), "application/json"
                    elif isinstance(body, str):
                        body, ctype = body.encode("utf-8"), "text/plain; charset=utf-8"
                    else:
                        body, ctype = body or b"", "application/octet-stream"
                    if not any(k.lower() == "content-type" for k in headers):
                        headers["Content-Type"] = ctype
                except Exception:
                    log.exception("route %s %s failed", method, path)
                    self.send_error(500)
                    return True
                self.reply(int(status), body, headers.items())
                return True

            def other(self, method):
                if not self.own_route(method, urlsplit(self.path).path):
                    self.close_connection = True
                    self.send_error(404)

            def do_PUT(self):
                self.other("PUT")

            def do_PATCH(self):
                self.other("PATCH")

            def do_DELETE(self):
                self.other("DELETE")

            def download(self, key, sid):
                with app._lock:
                    item = app._downloads.pop(key, None)
                if not item or item[3] < time.monotonic() or item[4] != sid:
                    return self.send_error(404)
                name, mime, data = item[:3]
                plain = re.sub(r"[^A-Za-z0-9._ -]", "_", name)
                self.reply(200, data, [("Content-Type", mime), ("Content-Disposition",
                           f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}")])

            def do_POST(self):
                path = urlsplit(self.path).path
                if not app.login or path != "/login":
                    return self.other("POST")
                length = self.headers.get("Content-Length", "")
                if not self.same_origin() or not length.isdigit() or int(length) > 4096:
                    self.close_connection = True  # the body stays unread
                    return self.send_error(403)
                form = parse_qs(self.rfile.read(int(length)).decode("utf-8", "replace"))
                sid, problem = app.login.login(form.get("name", [""])[0], form.get("password", [""])[0],
                                               self.client_address[0])
                if not sid:
                    return self.login_page(429 if problem == "locked" else 401, problem)
                cookie = f"{cookie_name}={sid}; Path=/; HttpOnly; SameSite=Strict" + ("; Secure" if app.tls else "")
                self.reply(303, headers=[("Location", self.to("/")), ("Set-Cookie", cookie)])

            def do_GET(self):
                path = urlsplit(self.path).path
                sid = None
                if self.own_route("GET", path):  # does its own checks, also for the login
                    return
                if path == "/icon.png" and app._icon:  # before the login: phones fetch it without cookies
                    return self.reply(200, app._icon[0], [("Content-Type", "image/png")])
                if app.login:
                    sid = self.session()
                    known = app.login.user(sid)
                    if path == "/login":
                        return self.reply(303, headers=[("Location", self.to("/"))]) if known else self.login_page()
                    if not known:
                        if path == "/ws":
                            return self.send_error(401)
                        if path == "/" and self.headers.get("Sec-Fetch-Site") == "cross-site":
                            # a click on another site comes without the SameSite=Strict cookie; from this
                            # page of our own the browser asks again with it, and /login never does this
                            return self.reply(200, headers=[("Refresh", f"0; url={self.to('/login')}")])
                        return self.reply(303, headers=[("Location", self.to("/login") if path == "/" else "/login")])
                user = self.header_user()
                if app.user_header and not user:  # the proxy did not log in: nothing to redirect to
                    return self.send_error(401)
                if path == "/ws":
                    return self.websocket(sid, user)
                if path.startswith("/download/"):
                    return self.download(path[len("/download/"):], sid or user)
                if path == "/manifest.webmanifest" and app._icon and not app.token:
                    return self.reply(200, app._manifest(self.page_lang()), [("Content-Type", "application/manifest+json")])
                rel = "index.html" if path == "/" else path.lstrip("/")
                file = (WEB_DIR / rel).resolve()
                if WEB_DIR.resolve() not in file.parents or not file.is_file():
                    return self.send_error(404)
                body = app._index(file.read_bytes()) if rel == "index.html" else file.read_bytes()
                etag = f'"{hashlib.sha256(body).hexdigest()}"'
                # "in": the header may be a list, and proxies that compress turn the value into W/"..."
                unchanged = etag in self.headers.get("If-None-Match", "")
                self.send_response(304 if unchanged else 200)
                if not unchanged:
                    self.send_header("Content-Type", mimetypes.guess_type(file.name)[0] or "application/octet-stream")
                    self.send_header("Content-Length", str(len(body)))
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", "no-cache")  # the browser keeps the file but asks each time
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", f"frame-ancestors {app.frame_ancestors}")
                self.end_headers()
                if not unchanged:
                    self.wfile.write(body)

            def websocket(self, sid, user=None):
                key = self.headers.get("Sec-WebSocket-Key")
                if not self.same_origin():
                    return self.send_error(403)
                if not key or self.headers.get("Upgrade", "").lower() != "websocket":
                    return self.send_error(400)
                accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
                self.send_response(101)
                self.send_header("Upgrade", "websocket")
                self.send_header("Connection", "Upgrade")
                self.send_header("Sec-WebSocket-Accept", accept)
                self.end_headers()
                self.close_connection = True
                conn = _Connection(self.rfile, self.wfile)
                conn.user = user
                if sid:
                    conn.sid, conn.user = sid, app.login.user(sid)
                app._serve_connection(conn)

        mimetypes.add_type("text/javascript", ".js")
        self._server = ThreadingHTTPServer((self.host, self.port), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        # cookies ignore the port: the name keeps two applications on one host apart
        cookie_name = f"uikit_session_{self.port}"
        if self.tls:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(*self.tls)
            # handshake in the connection's thread, so a slow client cannot block the others
            self._server.socket = context.wrap_socket(self._server.socket, server_side=True,
                                                      do_handshake_on_connect=False)
        threading.Thread(target=self._server.serve_forever, daemon=True, name="uikit-server").start()
        log.info("listening on %s", self.url)
        return self.url

    @property
    def url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{'https' if self.tls else 'http'}://{host}:{self.port}/"

    def open_native(self, on_exit: Callable[[], object] | None = None) -> subprocess.Popen[bytes]:
        """Open this application in the native display program (start() must have run).
        on_exit is called when that window ends. Raises RuntimeError if the program is missing."""
        exe = find_native()
        if not exe:
            raise RuntimeError("native display program not found. Build it with "
                               "'cargo build --release --manifest-path native/Cargo.toml' "
                               "or set UIKIT_NATIVE to its path.")
        # address and token go through the environment, not the command line (visible in ps)
        proc = subprocess.Popen([exe], env={**os.environ, "UIKIT_URL": self.url, "UIKIT_TOKEN": self.token or ""})

        def wait():
            code = proc.wait()
            (log.info if code == 0 else log.error)("native window ended with exit code %s", code)
            if on_exit:
                on_exit()
        threading.Thread(target=wait, daemon=True, name="uikit-native").start()
        return proc

    def run(self, open_browser: bool = True) -> None:
        """Start, open the browser or the native window (local use) and block until close(),
        Ctrl+C or, with the native renderer, until its window is closed."""
        self._stop = threading.Event()
        self.start()
        full = self.url + (f"#token={self.token}" if self.token else "")
        if self.renderer == "native":
            self.open_native(on_exit=self._stop.set)
        elif not (open_browser and (self.token or self.login) and webbrowser.open(full)):
            print(f"Open in the browser: {full}", flush=True)  # not via logging: contains the token
        try:
            self._stop.wait()
        except KeyboardInterrupt:
            pass
        finally:
            self.close()

    def close(self) -> None:
        """End the session: cancel long runs (waits up to 10 s for them), tell the renderers
        and stop listening."""
        self._end_runs()
        self._broadcast({"type": "close"})
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
            log.info("stopped")
        self._save_kept()
        if getattr(self, "_stop", None):
            self._stop.set()
