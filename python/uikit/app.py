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
import base64
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import secrets
import shutil
import struct
import subprocess
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import check

log = logging.getLogger("uikit")

PROTOCOL = 1
WEB_DIR = check.ROOT / "web"
DEFAULT_THEME = check.ROOT / "themes" / "default.theme.json"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 1 << 20  # renderer messages are small; anything bigger is refused
MAX_ROWS = 1000
WRITABLE_PROPS = ("value", "selected", "open")
NATIVE_NAME = "uikit-native.exe" if os.name == "nt" else "uikit-native"


def find_native():
    """Path of the native display program or None: UIKIT_NATIVE, then the build folder of
    this framework, then PATH."""
    for candidate in (os.environ.get("UIKIT_NATIVE"),
                      check.ROOT / "native" / "target" / "release" / NATIVE_NAME,
                      shutil.which("uikit-native")):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


class ProtocolError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _split(path):
    return path.split(".") if path else []


def get_path(state, path, default=None):
    cur = state
    for seg in _split(path):
        if isinstance(cur, dict) and seg in cur:
            cur = cur[seg]
        elif isinstance(cur, list) and seg.isdigit() and int(seg) < len(cur):
            cur = cur[int(seg)]
        else:
            return default
    return cur


def set_path(state, path, value):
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


def remove_path(state, path):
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
        self.lang = None
        self.ready = False  # hello accepted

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


class App:
    """One application window: template + state + event handlers.

    template  path of the template file (*.ui.json)
    state     initial state (dict); the application changes it with set()/remove()
    theme     path of a theme file; default: themes/default.theme.json
    mode      "light", "dark" or "system"
    lang      fixed language code; default: what the renderer asks for, else default_lang
    renderer  "web" (browser) or "native" (run() opens the native display program instead);
              fixed per project. "native" refuses templates with web-only elements.
    doc       use this template (dict) instead of reading the file; language files are
              still found relative to the template path
    host/port where to listen; port 0 = any free port
    token     True = random access token (local use); False = none (behind a reverse proxy
              that does TLS and login)
    """

    def __init__(self, template, state=None, theme=None, mode="system", lang=None,
                 host="127.0.0.1", port=0, token=True, renderer="web", doc=None):
        if renderer not in ("web", "native"):
            raise ValueError(f"renderer must be 'web' or 'native', not {renderer!r}")
        self.renderer = renderer
        self.template_path = Path(template)
        self.theme_path = Path(theme) if theme else DEFAULT_THEME
        self.state = state if state is not None else {}
        self.mode, self.lang = mode, lang
        self.host, self.port = host, port
        self.token = secrets.token_urlsafe(32) if token else None
        if not token and host in ("127.0.0.1", "localhost", "::1"):
            log.warning("running without access token on %s", host)
        self._handlers, self._rows = {}, {}
        self._conns = set()
        self._lock = threading.RLock()
        self._server = None
        self.load(doc)

    # ---- template, theme, languages -------------------------------------------------

    def load(self, doc=None):
        """(Re)read template, theme and language files; raises ValueError if they are invalid.
        doc: use this template (dict) instead of the file, e.g. an unsaved draft; language
        files are still found relative to the template path."""
        schema = check.load_schema("template.schema.json")
        if doc is None:
            doc = json.loads(self.template_path.read_text(encoding="utf-8"))
        problems = check.check_template(doc, self.template_path.parent, schema, self.renderer, self.state)
        errors = [p for p in problems if not p.startswith("state:")]
        if errors:
            raise ValueError(f"{self.template_path}: " + "; ".join(errors))
        for p in problems:
            log.warning("%s: %s", self.template_path.name, p)
        theme_errors = check.check_file(self.theme_path)
        if theme_errors:
            raise ValueError(f"{self.theme_path}: " + "; ".join(theme_errors))
        i18n = {lang: json.loads((self.template_path.parent / rel).read_text(encoding="utf-8"))
                for lang, rel in doc.get("i18n", {}).items()}
        writable = {v[1:-1] for k, v in check.walk(doc["root"])
                    if k in WRITABLE_PROPS and isinstance(v, str) and v.startswith("{")}
        with self._lock:
            self.template = doc
            self.theme = json.loads(self.theme_path.read_text(encoding="utf-8"))
            self.i18n = i18n
            self._writable = writable
        self._reinit()

    def _lang_for(self, conn):
        for lang in (self.lang, conn.lang, self.template.get("default_lang")):
            if lang in self.i18n:
                return lang
        return self.template.get("default_lang") or "en"

    def _init_message(self, conn):
        lang = self._lang_for(conn)
        return {"type": "init", "protocol": PROTOCOL, "template": self.template, "theme": self.theme,
                "mode": self.mode, "lang": lang, "i18n": self.i18n.get(lang, {}), "state": self.state}

    def _reinit(self):
        with self._lock:
            for conn in list(self._conns):
                self._send(conn, self._init_message(conn))

    def set_lang(self, lang):
        """Switch all connected renderers to this language."""
        if lang not in self.i18n:
            raise ValueError(f"language {lang!r} is not declared in the template")
        self.lang = lang
        self._reinit()

    def set_mode(self, mode):
        if mode not in ("light", "dark", "system"):
            raise ValueError("mode must be light, dark or system")
        self.mode = mode
        self._reinit()

    # ---- state ----------------------------------------------------------------------

    def get(self, path, default=None):
        with self._lock:
            return get_path(self.state, path, default)

    def set(self, path, value):
        """Set a state value and send the change to all renderers."""
        self.update({path: value})

    def update(self, values):
        """Set several state values in one patch: {path: value, ...}."""
        with self._lock:
            for path, value in values.items():
                set_path(self.state, path, value)
            self._broadcast({"type": "patch", "ops": [{"path": p, "value": v} for p, v in values.items()]})

    def remove(self, path):
        with self._lock:
            remove_path(self.state, path)
            self._broadcast({"type": "patch", "ops": [{"path": path, "remove": True}]})

    def notify(self, text, level="info", timeout=None):
        """Show a short message (toast) in all renderers."""
        msg = {"type": "notify", "level": level, "text": text}
        if timeout is not None:
            msg["timeout"] = timeout
        self._broadcast(msg)

    def refresh_rows(self, table_id):
        """Tell renderers that the rows of a paged table changed; they request them again."""
        self._broadcast({"type": "rows", "id": table_id, "reset": True, "offset": 0, "total": 0, "rows": []})

    # ---- handlers -------------------------------------------------------------------

    def on(self, name):
        """Decorator: handler(data) for an event name from the template. "*" catches the rest;
        that handler is called as handler(name, data)."""
        def register(func):
            self._handlers[name] = func
            return func
        return register

    def rows(self, table_id):
        """Decorator: provider(offset, count, sort) -> (total, rows) for a paged table.
        sort is None or {"key": ..., "dir": "asc"|"desc"}."""
        def register(func):
            self._rows[table_id] = func
            return func
        return register

    # ---- connections ----------------------------------------------------------------

    def _send(self, conn, msg):
        try:
            conn.send(msg)
        except OSError as e:
            log.debug("send failed, dropping connection: %s", e)
            self._conns.discard(conn)

    def _broadcast(self, msg, skip=None):
        with self._lock:
            for conn in list(self._conns):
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
        with self._lock:  # init and registration together, so that no patch is lost in between
            conn.send(self._init_message(conn))
            conn.ready = True
            self._conns.add(conn)
        log.info("renderer connected (%s)", msg.get("renderer", "?"))

    def _dispatch(self, conn, msg):
        kind = msg["type"]
        if kind == "change":
            path = msg.get("path")
            if path not in self._writable or "value" not in msg:
                raise ProtocolError("bad_message", f"change to {path!r} is not allowed by the template")
            with self._lock:
                set_path(self.state, path, msg["value"])
                self._broadcast({"type": "patch", "ops": [{"path": path, "value": msg["value"]}]}, skip=conn)
        elif kind == "event":
            name = msg.get("name")
            data = msg.get("data") if isinstance(msg.get("data"), dict) else {}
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
        elif kind == "error":
            log.error("renderer reports %s: %s", msg.get("code"), msg.get("message"))
        else:
            self._send(conn, {"type": "error", "code": "unknown_type", "message": f"unknown message type {kind!r}"})

    def _serve_connection(self, conn):
        try:
            while True:
                try:
                    msg = conn.receive()
                    if msg is None:
                        return
                    if conn.ready:
                        self._dispatch(conn, msg)
                    else:
                        self._hello(conn, msg)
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

    # ---- server ---------------------------------------------------------------------

    def start(self):
        """Start listening in a background thread; returns the URL (without token)."""
        app = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                log.debug("http %s", fmt % args)

            def do_GET(self):
                path = urlsplit(self.path).path
                if path == "/ws":
                    return self.websocket()
                rel = "index.html" if path == "/" else path.lstrip("/")
                file = (WEB_DIR / rel).resolve()
                if WEB_DIR.resolve() not in file.parents or not file.is_file():
                    return self.send_error(404)
                body = file.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", mimetypes.guess_type(file.name)[0] or "application/octet-stream")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-cache")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(body)

            def websocket(self):
                key = self.headers.get("Sec-WebSocket-Key")
                origin = self.headers.get("Origin")
                # a page from another site must not be able to talk to this application
                if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                    log.warning("websocket refused: origin %s does not match host %s", origin, self.headers.get("Host"))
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
                app._serve_connection(_Connection(self.rfile, self.wfile))

        mimetypes.add_type("text/javascript", ".js")
        self._server = ThreadingHTTPServer((self.host, self.port), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True, name="uikit-server").start()
        log.info("listening on %s", self.url)
        return self.url

    @property
    def url(self):
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}/"

    def open_native(self, on_exit=None):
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

    def run(self, open_browser=True):
        """Start, open the browser or the native window (local use) and block until close(),
        Ctrl+C or, with the native renderer, until its window is closed."""
        self._stop = threading.Event()
        self.start()
        full = self.url + (f"#token={self.token}" if self.token else "")
        if self.renderer == "native":
            self.open_native(on_exit=self._stop.set)
        elif not (open_browser and self.token and webbrowser.open(full)):
            print(f"Open in the browser: {full}", flush=True)  # not via logging: contains the token
        try:
            self._stop.wait()
        except KeyboardInterrupt:
            pass
        finally:
            self.close()

    def close(self):
        """End the session: tell the renderers and stop listening."""
        self._broadcast({"type": "close"})
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
            log.info("stopped")
        if getattr(self, "_stop", None):
            self._stop.set()
