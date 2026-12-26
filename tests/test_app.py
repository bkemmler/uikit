"""Round trip through the Python library with a minimal WebSocket client.
Run: python3 -m unittest discover tests"""
import base64
import copy
import http.client
import json
import os
import socket
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
from uikit import App  # noqa: E402

CATALOG = ROOT / "catalog"
STATE = json.loads((CATALOG / "state.json").read_text(encoding="utf-8"))


class Client:
    """Just enough of RFC 6455 to talk to the server: masked text frames out, text frames in."""

    def __init__(self, port, origin=None, cookie=None, headers=()):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        key = base64.b64encode(os.urandom(16)).decode()
        lines = ["GET /ws HTTP/1.1", f"Host: 127.0.0.1:{port}", "Upgrade: websocket", "Connection: Upgrade",
                 f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
        if origin:
            lines.append(f"Origin: {origin}")
        if cookie:
            lines.append(f"Cookie: {cookie}")
        lines += [f"{k}: {v}" for k, v in headers]
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        self.file = self.sock.makefile("rb")
        self.status = int(self.file.readline().split()[1])
        while self.file.readline() not in (b"\r\n", b""):
            pass

    def send(self, msg):
        data = json.dumps(msg).encode()
        mask = os.urandom(4)
        head = bytes([0x81]) + (bytes([0x80 | len(data)]) if len(data) < 126 else bytes([0x80 | 126]) + struct.pack(">H", len(data)))
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        first, second = self.file.read(2)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack(">H", self.file.read(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self.file.read(8))[0]
        data = self.file.read(length)
        return json.loads(data) if first & 0x0F == 1 else {"type": "_closed"}

    def hello(self, token, **extra):
        self.send({"type": "hello", "protocol": 1, "renderer": "web", "token": token, **extra})
        return self.recv()

    def catalog_job(self, cancel=False):
        """Start the check run of a catalog, once more while it runs (refused) and, if wanted,
        cancel it at the first device; returns (phases, state below job at the end)."""
        job, phases, sent = {}, [], False
        for _ in range(2):
            self.send({"type": "event", "name": "job.start", "data": {}})
        while job.get("running", True):
            for op in self.recv()["ops"]:
                key = op["path"].removeprefix("job.")
                job[key] = op["value"]
                if key == "phase":
                    phases.append(op["value"])
            if cancel and job.get("percent") and not sent:
                sent = True
                self.send({"type": "event", "name": "job.cancel", "data": {}})
        return phases, job

    def close(self):
        self.file.close()  # the file holds the socket open too
        self.sock.close()


def png(path, width, height):
    path.write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + struct.pack(">II", width, height))
    return path


class IconTest(unittest.TestCase):
    """R14.33"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.icon = png(Path(self.tmp.name) / "icon.png", 512, 512)

    def get(self, app, path, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", app.port, timeout=5)
        conn.request("GET", path, headers={k.replace("_", "-"): v for k, v in headers.items()})
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        return resp.status, resp.getheader("Content-Type"), body

    def app(self, **options):
        app = App(CATALOG / "catalog.ui.json", state=copy.deepcopy(STATE), **options)
        app.start()
        self.addCleanup(app.close)
        return app

    def test_wrong_icons_are_refused(self):
        folder = Path(self.tmp.name)
        (folder / "text.png").write_text("GIF89a")
        for bad in (png(folder / "small.png", 256, 256), png(folder / "wide.png", 1024, 512), folder / "text.png"):
            with self.assertRaisesRegex(ValueError, "icon"):
                App(CATALOG / "catalog.ui.json", icon=bad)

    def test_with_token_only_the_tab_icon(self):
        app = self.app(icon=self.icon)
        self.assertEqual(self.get(app, "/icon.png"), (200, "image/png", self.icon.read_bytes()))
        page = self.get(app, "/")[2]
        self.assertIn(b'rel="icon"', page)
        self.assertNotIn(b"manifest", page)
        self.assertEqual(self.get(app, "/manifest.webmanifest")[0], 404)

    def test_behind_a_proxy_it_can_be_installed(self):
        app = self.app(icon=self.icon, user_header="Remote-User")
        self.assertEqual(self.get(app, "/manifest.webmanifest")[0], 401)
        self.assertEqual(self.get(app, "/icon.png")[0], 200)  # phones fetch it without cookies
        self.assertIn(b'rel="manifest"', self.get(app, "/", Remote_User="anna")[2])
        app.template = copy.deepcopy(app.template)
        app.template["root"]["title"] = "Files \u2013 {status.message}"
        status, kind, body = self.get(app, "/manifest.webmanifest", Remote_User="anna")
        manifest = json.loads(body)
        self.assertEqual((status, kind), (200, "application/manifest+json"))
        self.assertEqual((manifest["name"], manifest["theme_color"], manifest["icons"][0]["sizes"]),
                         ("Files", app.theme["light"]["primary"], "512x512"))

    def test_without_icon_everything_stays(self):
        app = self.app(user_header="Remote-User")
        self.assertEqual(self.get(app, "/", Remote_User="anna")[2], (ROOT / "web" / "index.html").read_bytes())
        self.assertEqual(self.get(app, "/manifest.webmanifest", Remote_User="anna")[0], 404)


class AppTest(unittest.TestCase):
    def setUp(self):
        self.app = App(CATALOG / "catalog.ui.json", state=copy.deepcopy(STATE))
        self.app.start()
        self.clients = []

    def tearDown(self):
        for c in self.clients:
            c.close()
        self.app.close()

    def client(self, **kw):
        c = Client(self.app.port, **kw)
        self.clients.append(c)
        return c

    def connected(self, **extra):
        c = self.client()
        init = c.hello(self.app.token, **extra)
        self.assertEqual(init["type"], "init")
        return c, init

    def http(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.app.port, timeout=5)
        conn.request("GET", path)
        resp = conn.getresponse()
        resp.read()
        conn.close()
        return resp

    def test_hello_gets_everything_the_renderer_needs(self):
        _, init = self.connected(lang="de")
        self.assertEqual(init["protocol"], 1)
        self.assertEqual(init["lang"], "de")
        self.assertEqual(init["i18n"]["btn.save"], "Speichern")
        self.assertEqual(init["state"]["form"]["name"], "nas01")
        self.assertEqual(init["template"]["root"]["type"], "window")
        self.assertIn("dark", init["theme"])

    def test_theme_with_weak_colours_still_starts(self):
        theme = json.loads((ROOT / "themes" / "default.theme.json").read_text(encoding="utf-8"))
        theme["light"]["text"] = theme["light"]["background"]
        del theme["light"]["border_input"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "weak.theme.json"
            path.write_text(json.dumps(theme), encoding="utf-8")
            App(CATALOG / "catalog.ui.json", state=copy.deepcopy(STATE), theme=path)
            theme["light"]["text"] = "no colour"
            path.write_text(json.dumps(theme), encoding="utf-8")
            with self.assertRaises(ValueError):
                App(CATALOG / "catalog.ui.json", state=copy.deepcopy(STATE), theme=path)

    def test_unknown_language_falls_back_to_default(self):
        _, init = self.connected(lang="fr")
        self.assertEqual(init["lang"], "en")

    def test_wrong_or_missing_token_is_refused(self):
        self.assertEqual(self.client().hello("wrong")["code"], "bad_token")
        c = self.client()
        c.send({"type": "hello", "protocol": 1, "renderer": "web"})
        self.assertEqual(c.recv()["code"], "bad_token")

    def test_other_protocol_version_is_refused(self):
        c = self.client()
        c.send({"type": "hello", "protocol": 2, "token": self.app.token})
        self.assertEqual(c.recv()["code"], "protocol_mismatch")

    def test_nothing_works_before_hello(self):
        c = self.client()
        c.send({"type": "change", "path": "form.name", "value": "x"})
        self.assertEqual(c.recv()["code"], "bad_message")
        self.assertEqual(self.app.get("form.name"), "nas01")

    def test_change_updates_state_and_other_renderers(self):
        a, _ = self.connected()
        b, _ = self.connected()
        a.send({"type": "change", "path": "form.name", "value": "nas02"})
        self.assertEqual(b.recv(), {"type": "patch", "ops": [{"path": "form.name", "value": "nas02"}]})
        self.assertEqual(self.app.get("form.name"), "nas02")

    def test_change_outside_input_bindings_is_refused(self):
        c, _ = self.connected()
        for path in ("devices", "status.message", "version", "form"):
            c.send({"type": "change", "path": path, "value": "x"})
            self.assertEqual(c.recv()["code"], "bad_message", path)
        self.assertEqual(self.app.get("version"), STATE["version"])

    def test_event_calls_handler_and_set_sends_patch(self):
        seen = []

        @self.app.on("device.open")
        def opened(data):
            seen.append(data)
            self.app.set("status.message", "opened")

        @self.app.on("*")
        def other(name, data):
            seen.append(name)
            self.app.remove("form.notes")  # from the handler, so the reply proves that it ran

        c, _ = self.connected()
        c.send({"type": "event", "name": "device.open", "source": "devices", "data": {"row_key": 2}})
        self.assertEqual(c.recv(), {"type": "patch", "ops": [{"path": "status.message", "value": "opened"}]})
        c.send({"type": "event", "name": "tab.changed"})
        self.assertEqual(c.recv()["ops"], [{"path": "form.notes", "remove": True}])
        self.assertEqual(seen, [{"row_key": 2}, "tab.changed"])

    def test_failing_handler_reports_without_details(self):
        @self.app.on("form.save")
        def save(data):
            raise RuntimeError("secret detail")

        c, _ = self.connected()
        with self.assertLogs("uikit", level="ERROR"):
            c.send({"type": "event", "name": "form.save"})
            msg = c.recv()
        self.assertEqual((msg["type"], msg["level"]), ("notify", "error"))
        self.assertNotIn("secret", msg["text"])

    def test_rows_request_is_answered_by_the_provider(self):
        calls = []

        @self.app.rows("log")
        def rows(offset, count, sort):
            calls.append((offset, count, sort))
            return 5000, [{"nr": offset + i} for i in range(count)]

        c, _ = self.connected()
        c.send({"type": "rows_request", "id": "log", "offset": 200, "count": 3, "sort": {"key": "nr", "dir": "desc"}})
        self.assertEqual(c.recv(), {"type": "rows", "id": "log", "offset": 200, "total": 5000,
                                    "rows": [{"nr": 200}, {"nr": 201}, {"nr": 202}]})
        c.send({"type": "rows_request", "id": "log", "offset": 0, "count": 10 ** 9})
        self.assertEqual(len(c.recv()["rows"]), 1000)  # a renderer cannot ask for everything at once
        self.assertEqual(calls[0], (200, 3, {"key": "nr", "dir": "desc"}))
        c.send({"type": "rows_request", "id": "nope", "offset": 0, "count": 1})
        self.assertEqual(c.recv()["code"], "bad_message")

    def test_notify_language_and_close_reach_the_renderer(self):
        c, _ = self.connected()
        self.app.notify("@msg.hello", "success", timeout=2)
        self.assertEqual(c.recv(), {"type": "notify", "level": "success", "text": "@msg.hello", "timeout": 2})
        self.app.notify("done", desktop=True, event="show")
        self.assertEqual(c.recv(), {"type": "notify", "level": "info", "text": "done", "desktop": True, "event": "show"})
        self.app.set_lang("de")
        german = c.recv()
        self.assertEqual((german["lang"], "region" in german), ("de", False))  # none chosen: the renderer's own
        self.app.set_region("de-CH")
        self.assertEqual(c.recv()["region"], "de-CH")
        self.app.set_region("de-CH")  # nothing new, nothing sent
        self.app.set_region(None)
        self.assertNotIn("region", c.recv())
        for bad in ("de_DE", "DE", "de-DE\n", "Germany"):
            with self.assertRaisesRegex(ValueError, "region"):
                self.app.set_region(bad)
        self.app.refresh_rows("log")
        self.assertTrue(c.recv()["reset"])
        self.app.close()
        self.assertEqual(c.recv()["type"], "close")

    def test_static_files_only_from_the_web_folder(self):
        index = self.http("/")
        self.assertEqual((index.status, index.getheader("Content-Type")), (200, "text/html"))
        self.assertEqual(index.getheader("Content-Security-Policy"), "frame-ancestors 'self'")
        self.app.frame_ancestors = "'self' https://start.example"
        self.assertEqual(self.http("/").getheader("Content-Security-Policy"), "frame-ancestors 'self' https://start.example")
        self.assertEqual(self.http("/core.js").getheader("Content-Type"), "text/javascript")
        self.assertEqual(self.http("/vendor/tabulator/tabulator.min.js").status, 200)
        # the Web Awesome loader finds its components only through this attribute
        page = (Path(__file__).resolve().parents[1] / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-webawesome="vendor/webawesome"', page)
        self.assertEqual(self.http("/vendor/webawesome/components/button/button.js").status, 200)
        for path in ("/../python/uikit/app.py", "/../catalog/state.json", "/%2e%2e/README.md", "/nope.js", "/vendor"):
            self.assertEqual(self.http(path).status, 404, path)

    def test_answers_leave_without_delay(self):
        """R14.16: TCP_NODELAY on accepted connections; without it a window takes over twice as long to build."""
        seen = []
        handler = self.app._server.RequestHandlerClass
        plain = handler.do_GET

        def do_GET(h):
            seen.append(h.connection.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY))
            plain(h)

        handler.do_GET = do_GET  # the class belongs to this app alone
        self.assertEqual(self.http("/core.js").status, 200)
        self.assertTrue(seen[0])

    def test_websocket_from_another_site_is_refused(self):
        self.assertEqual(self.client(origin="http://evil.example").status, 403)
        self.assertEqual(self.client(origin=f"http://127.0.0.1:{self.app.port}").status, 101)

    def test_token_is_not_logged(self):
        with self.assertLogs("uikit", level="DEBUG") as logs:
            c, _ = self.connected()
            self.client().hello("wrong")
        self.assertNotIn(self.app.token, "\n".join(logs.output))

    def request(self, method, path, headers=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.app.port, timeout=5)
        conn.request(method, path, body, headers or {})
        resp = conn.getresponse()
        resp.body = resp.read()
        conn.close()
        return resp

    def test_unchanged_files_are_not_sent_again(self):
        for path in ("/", "/core.js"):
            etag = self.request("GET", path).getheader("ETag")
            for known in (etag, f'"other", W/{etag}'):
                again = self.request("GET", path, {"If-None-Match": known})
                self.assertEqual((again.status, again.body, again.getheader("ETag")), (304, b"", etag))
                self.assertEqual(again.getheader("Content-Security-Policy"), "frame-ancestors 'self'")
            self.assertEqual(self.request("GET", path, {"If-None-Match": '"other"'}).status, 200)

    def test_download_goes_to_the_caller_once(self):
        self.app.on("export")(lambda data: self.app.download("a;b\n", "Geräte.csv"))
        a, _ = self.connected()
        b, _ = self.connected()
        a.send({"type": "event", "name": "export"})
        msg = a.recv()
        self.assertEqual((msg["type"], msg["name"]), ("download", "Geräte.csv"))
        resp = self.request("GET", msg["url"])
        self.assertEqual((resp.status, resp.body), (200, b"a;b\n"))
        self.assertEqual(resp.getheader("Content-Type"), "text/csv")
        self.assertIn("filename*=UTF-8''Ger%C3%A4te.csv", resp.getheader("Content-Disposition"))
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")
        self.assertEqual(self.request("GET", msg["url"]).status, 404)  # once only
        self.assertEqual(self.request("GET", "/download/made-up").status, 404)
        self.app.notify("next")
        self.assertEqual(b.recv()["type"], "notify")  # b never got the download

    def test_post_message_and_client_belong_to_the_caller(self):
        seen = []
        for name in ("uikit.connect", "hi", "uikit.disconnect"):
            self.app.on(name)(lambda data, name=name: seen.append((name, self.app.client)))
        self.app.on("ask")(lambda data: self.app.post_message({"list": [1, None]}))
        a, _ = self.connected()
        b, _ = self.connected()
        n, _ = self.connected(renderer="native")
        a.send({"type": "event", "name": "hi"})
        a.send({"type": "event", "name": "ask"})
        self.assertEqual(a.recv(), {"type": "message", "data": {"list": [1, None]}})
        with self.assertLogs("uikit", level="WARNING"):
            n.send({"type": "event", "name": "ask"})
            n.send({"type": "event", "name": "uikit.connect"})  # refused, so the answer proves that "ask" is done
            self.assertEqual(n.recv()["type"], "error")
        self.app.notify("next")
        self.assertEqual(b.recv()["type"], "notify")  # b never got the message
        self.assertIsNone(self.app.client)
        with self.assertRaises(RuntimeError):
            self.app.post_message({})
        a.close()
        until = time.monotonic() + 5
        while seen[-1][0] != "uikit.disconnect" and time.monotonic() < until:
            time.sleep(0.01)
        ids = [client for name, client in seen if name == "uikit.connect"]
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual({client for name, client in seen if name != "uikit.connect"}, {seen[-1][1]})
        self.assertIn(seen[-1][1], ids)
        self.assertEqual(seen[-1][0], "uikit.disconnect")

    def test_a_window_that_connects_right_now_is_not_missed(self):
        real, held = self.app._user_conns, []
        self.app._user_conns = lambda user=None: held.append(self.app._lock._is_owned()) or real(user)
        self.app.notify("x")
        self.app.refresh_rows("log")
        self.app.set_lang("en")
        self.assertEqual(held, [True] * 3)

    # ---- direct links (R14.28) ----

    def links(self):
        """Handlers for the link tests; returns what "uikit.link" got."""
        seen = []
        self.app.on("uikit.link")(lambda data: seen.append(data) or self.app.set("status.message", "opened"))
        self.app.on("go")(lambda data: self.app.link(**data) or self.app.notify("done"))
        return seen

    def test_opened_link_reaches_the_application(self):
        seen = self.links()
        self.app.on("uikit.connect")(lambda data: seen.append("connect"))
        c, _ = self.connected(link={"task": "12"}, opened=True)
        self.assertEqual(c.recv(), {"type": "link", "params": {"task": "12"}, "push": False})
        self.assertEqual(c.recv()["ops"], [{"path": "status.message", "value": "opened"}])
        self.assertEqual(seen, ["connect", {"task": "12"}])
        c.send({"type": "link", "params": {}})  # Back to the plain address
        self.assertEqual(c.recv()["type"], "patch")  # this tab has the address already
        self.assertEqual(seen[2:], [{}])

    def test_reconnect_keeps_the_newer_state(self):
        seen = self.links()
        first, _ = self.connected(link={"task": "12"}, opened=False)  # the application was restarted: only the link is left
        self.assertEqual([first.recv()["type"], first.recv()["type"]], ["link", "patch"])
        first.send({"type": "event", "name": "go", "data": {"task": "13"}})
        self.assertEqual([first.recv()["type"], first.recv()["type"]], ["link", "notify"])
        for extra in ({"link": {"task": "12"}, "opened": False}, {"link": {}, "opened": True}):
            c, _ = self.connected(**extra)
            self.assertEqual(c.recv(), {"type": "link", "params": {"task": "13"}, "push": False})
        self.assertEqual(seen, [{"task": "12"}])

    def test_link_adds_a_step_only_in_the_tab_that_caused_it(self):
        self.links()
        a, _ = self.connected()
        b, _ = self.connected()
        n, _ = self.connected(renderer="native")
        for _ in range(2):  # the second time nothing changes
            a.send({"type": "event", "name": "go", "data": {"view": "tasks", "task": "ä&1"}})
        self.assertEqual(a.recv(), {"type": "link", "params": {"view": "tasks", "task": "ä&1"}, "push": True})
        self.assertEqual([a.recv()["type"], a.recv()["type"]], ["notify", "notify"])
        self.assertEqual(b.recv(), {"type": "link", "params": {"view": "tasks", "task": "ä&1"}, "push": False})
        self.assertEqual([c.recv()["type"] for c in (b, b, n, n)], ["notify"] * 4)  # nothing for the native program
        self.app.link()  # outside a handler: no tab caused it
        self.assertEqual(b.recv(), {"type": "link", "params": {}, "push": False})

    def test_corrected_link_is_replaced(self):
        self.app.on("uikit.link")(lambda data: self.app.link(view="tasks"))
        c, _ = self.connected()
        c.send({"type": "link", "params": {"view": "made-up"}})
        self.assertEqual(c.recv(), {"type": "link", "params": {"view": "tasks"}, "push": False})

    def test_bad_links_are_ignored_and_never_logged(self):
        seen = self.links()
        with self.assertLogs("uikit", level="DEBUG") as logs:
            c, _ = self.connected(link={"task": "SECRET"}, opened=True)
            c.recv(), c.recv()
            for bad in ("SECRET", ["SECRET"], {"SECRET": 1}, {"": "SECRET"}, {"a": "SECRET" * 400},
                        {f"SECRET{i}": "" for i in range(21)}):
                c.send({"type": "link", "params": bad})
            c.send({"type": "event", "name": "uikit.link", "data": {"task": "1"}})  # only the library sends it
            self.assertEqual(c.recv()["type"], "error")
            self.request("GET", "/?task=SECRET")
        self.assertEqual(seen, [{"task": "SECRET"}])
        self.assertEqual(sum("link from the renderer ignored" in line for line in logs.output), 6)
        self.assertNotIn("SECRET", "\n".join(logs.output))
        for bad in ({"task": 12}, {"a": "x" * 2000}):
            with self.assertRaises(ValueError):
                self.app.link(**bad)

    def test_link_without_a_handler_changes_nothing(self):
        c, _ = self.connected(link={"task": "12"}, opened=True)
        self.app.notify("next")
        self.assertEqual(c.recv()["type"], "notify")

    def test_download_expires_and_skips_the_native_renderer(self):
        import uikit.app as module
        n, _ = self.connected(renderer="native")
        w, _ = self.connected()
        with self.assertLogs("uikit", level="WARNING"):
            self.app.download(b"x", "x.bin")  # outside a handler: all renderers
        url = w.recv()["url"]
        self.app.notify("next")
        self.assertEqual(n.recv()["type"], "notify")  # the native renderer got no download
        w.recv()
        old, module.DOWNLOAD_TTL = module.DOWNLOAD_TTL, -1
        try:
            self.app.download(b"y", "y.bin")
            late = w.recv()["url"]
        finally:
            module.DOWNLOAD_TTL = old
        self.assertEqual(self.request("GET", late).status, 404)
        self.assertEqual(self.request("GET", url).status, 200)

    def test_focus_goes_to_the_caller(self):
        self.app.on("find")(lambda data: self.app.focus("name"))
        a, _ = self.connected()
        b, _ = self.connected()
        a.send({"type": "event", "name": "find"})
        self.assertEqual(a.recv(), {"type": "focus", "id": "name"})
        self.app.focus("name")
        self.assertEqual(b.recv(), {"type": "focus", "id": "name"})

    def test_choose_file_only_for_the_native_renderer(self):
        n, _ = self.connected(renderer="native")
        w, _ = self.connected()
        with self.assertLogs("uikit", level="WARNING") as logs:
            self.app.choose_file("case.open", filters={"Case": "*.estcase"})
        self.assertIn("web renderer has no file dialog", "\n".join(logs.output))
        self.assertEqual(n.recv(), {"type": "choose_file", "event": "case.open", "mode": "open",
                                    "filters": {"Case": "*.estcase"}, "name": None})
        self.app.notify("next")
        self.assertEqual(w.recv()["type"], "notify")  # the web renderer got nothing
        for bad in ({"event": "x", "mode": "delete"}, {"event": ""}):
            with self.assertRaises(ValueError):
                self.app.choose_file(**bad)

    def test_window_only_for_the_native_renderer(self):
        n, _ = self.connected(renderer="native")
        w, _ = self.connected()
        self.app.window(visible=True, focus=True, position="pointer", size=(480, 600))
        self.assertEqual(n.recv(), {"type": "window", "visible": True, "focus": True, "position": "pointer", "size": [480, 600]})
        self.app.window(visible=False, position=(10, 20), on_top=True, maximized=True)
        self.assertEqual(n.recv(), {"type": "window", "visible": False, "position": [10, 20], "on_top": True, "maximized": True})
        self.app.notify("next")
        self.assertEqual(w.recv()["type"], "notify")  # the web renderer got nothing
        for bad in ({"visible": 1}, {"maximized": "yes"}, {"position": "mouse"}, {"size": (1, 2, 3)}, {"position": ("a", 1)}):
            with self.assertRaises(ValueError):
                self.app.window(**bad)

    def test_connect_carries_the_native_geometry(self):
        import queue
        seen = queue.Queue()
        self.app.on("uikit.connect")(seen.put)
        geometry = {"x": 10, "y": 20, "width": 480, "height": 600}
        self.connected(renderer="native", geometry=geometry)
        self.assertEqual(seen.get(timeout=5), {"renderer": "native", "user": None, "geometry": geometry})
        self.connected(geometry="bad")
        self.assertEqual(seen.get(timeout=5), {"renderer": "web", "user": None})

    def test_connect_and_disconnect_handlers_are_reserved(self):
        import threading
        seen, done = [], threading.Event()
        self.app.on("uikit.connect")(seen.append)
        self.app.on("uikit.disconnect")(lambda data: (seen.append(data), done.set()))
        self.app.on("*")(lambda name, data: seen.append(name))
        c, _ = self.connected(renderer="native")
        for name in ("uikit.connect", "uikit.disconnect"):
            c.send({"type": "event", "name": name})
            self.assertEqual(c.recv()["code"], "bad_message")  # a renderer cannot send them
        c.close()
        self.assertTrue(done.wait(5))
        self.assertEqual(seen, [{"renderer": "native", "user": None}] * 2)  # not routed to "*"

    def test_me_is_a_normal_path_without_users(self):
        self.app.set("me.filter", "open")
        self.assertEqual(self.app.state["me"], {"filter": "open"})
        with self.assertRaisesRegex(ValueError, "user="):
            self.app.set("me.filter", "x", user="anna")

    def test_own_routes(self):
        seen = []

        @self.app.route("/api/devices", methods=("GET", "POST"))
        def devices(req):
            seen.append(req)
            return (201, {"n": len(req.body), "q": req.query}) if req.method == "POST" else (200, [1, 2])

        self.app.route("/healthz", public=True)(lambda req: (200, "ok", {"X-Check": "1"}))
        self.app.route("/boom", public=True)(lambda req: 1 / 0)
        auth = {"Authorization": f"Bearer {self.app.token}"}
        health = self.request("GET", "/healthz")
        self.assertEqual((health.status, health.body, health.getheader("X-Check")), (200, b"ok", "1"))
        self.assertEqual(health.getheader("Content-Type"), "text/plain; charset=utf-8")
        self.assertEqual(self.request("GET", "/api/devices").status, 401)
        self.assertEqual(self.request("GET", "/api/devices", {"Authorization": "Bearer wrong"}).status, 401)
        ok = self.request("GET", "/api/devices", auth)
        self.assertEqual((ok.status, json.loads(ok.body)), (200, [1, 2]))
        posted = self.request("POST", "/api/devices?x=1", {**auth, "Content-Type": "application/json"}, b'{"a":1}')
        self.assertEqual(json.loads(posted.body), {"n": 7, "q": {"x": ["1"]}})
        self.assertEqual(posted.status, 201)
        self.assertEqual(self.request("POST", "/api/devices", {**auth, "Origin": "http://evil.example"}, b"{}").status, 403)
        self.assertEqual(self.request("DELETE", "/api/devices", auth).status, 405)
        self.assertEqual(self.request("PUT", "/nope", auth, b"x").status, 404)
        self.assertEqual(self.request("POST", "/api/devices", {**auth, "Content-Length": str(2 << 20)}).status, 413)
        with self.assertLogs("uikit", level="ERROR"):
            self.assertEqual(self.request("GET", "/boom").status, 500)
        self.assertEqual(len(seen), 2)
        for path in ("/", "/ws", "/login", "/download/x", "/core.js", "/vendor", "api", "/a?b"):
            with self.assertRaises(ValueError, msg=path):
                self.app.route(path)

    def test_route_placeholders_and_a_handler_per_method(self):
        def tell(name):
            return lambda req: (200, {"by": name, **req.params})

        route = self.app.route
        route("/api/devices/{id}", public=True)(tell("get"))
        route("/api/devices/{key}", methods=("DELETE",), public=True)(tell("delete"))
        route("/api/devices/export", public=True)(tell("fixed"))  # registered later, still first
        route("/api/devices/{id}/ports/{port}")(tell("port"))
        for method, path, answer in (
                ("GET", "/api/devices/7?x=1", {"by": "get", "id": "7"}),
                ("GET", "/api/devices/a%20b%2Fc", {"by": "get", "id": "a b/c"}),
                ("GET", "/api/devices/{id}", {"by": "get", "id": "{id}"}),
                ("DELETE", "/api/devices/7", {"by": "delete", "key": "7"}),
                ("GET", "/api/devices/export", {"by": "fixed"}),
                ("DELETE", "/api/devices/export", {"by": "delete", "key": "export"})):
            with self.subTest(method=method, path=path):
                self.assertEqual(json.loads(self.request(method, path).body), answer)
        for method, path, status in (("GET", "/api/devices/", 404), ("GET", "/api/devices/7/8", 404),
                                     ("PUT", "/api/devices/7", 405), ("GET", "/api/devices/7/ports/1", 401)):
            with self.subTest(method=method, path=path):
                self.assertEqual(self.request(method, path).status, status)
        port = self.request("GET", "/api/devices/7/ports/1", {"Authorization": f"Bearer {self.app.token}"})
        self.assertEqual(json.loads(port.body), {"by": "port", "id": "7", "port": "1"})
        evil = {"Origin": "http://evil.example"}
        self.assertEqual(self.request("DELETE", "/api/devices/7", evil).status, 403)
        for path in ("/{x}", "/{x}/a", "/vendor/{x}", "/download/{x}", "/a/{}", "/a/{x}y", "/a/{x", "/a/x}", "/a/{x}/{x}", "/a/{1}"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                route(path)
        for path in ("/api/devices/export", "/api/devices/{other}"):  # would silently never be called
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "GET already"):
                route(path, methods=("get", "PUT"))(tell("again"))
        self.assertEqual(self.request("PUT", "/api/devices/7").status, 405)  # a refused one leaves nothing behind

    def test_refresh_rows_for_a_user_needs_users(self):
        with self.assertRaisesRegex(ValueError, "user="):
            self.app.refresh_rows("log", user="anna")

    def test_progress_value_is_not_writable(self):
        from uikit.app import writable_paths
        doc = {"type": "window", "children": [
            {"type": "progress", "value": "{job.pct}"},
            {"type": "input", "value": "{q}"},
            {"type": "table", "selected": "{t}", "view": "{me.v.t}"},
            {"type": "select", "value": "{s}", "options": [{"value": "a", "label": "A"}]}]}
        self.assertEqual(set(writable_paths(doc)), {"q", "s", "t", "me.v.t"})

    def test_repeat_entries_are_writable_by_index(self):
        from uikit.app import writable_paths, may_write
        doc = {"type": "repeat", "items": "{rows}", "children": [{"type": "row", "children": [
            {"type": "input", "value": "{.name}"}, {"type": "checkbox", "value": "{.}"}, {"type": "input", "value": "{q}"}]}]}
        allowed = set(writable_paths(doc))
        self.assertEqual(allowed, {"rows.*.name", "rows.*", "q"})
        state = {"rows": [{"name": "a"}, {"name": "b"}]}
        self.assertTrue(may_write("rows.1.name", allowed, state))
        self.assertTrue(may_write("q", allowed, state))
        for bad in ("rows.2.name", "rows.x.name", "rows.-1.name", "rows.².name", "rows.*", "rows.1.other", "rows", None, 5):
            self.assertFalse(may_write(bad, allowed, state), bad)

    def test_repeat_inside_repeat_is_writable_by_index(self):
        from uikit.app import writable_paths, may_write
        doc = {"type": "repeat", "items": "{a}", "children": [{"type": "column", "children": [
            {"type": "repeat", "items": "{.b}", "children": [{"type": "input", "value": "{.x}"}]},
            {"type": "repeat", "items": "{.c}", "children": [
                {"type": "repeat", "items": "{.}", "children": [{"type": "input", "value": "{.}"}]}]}]}]}
        allowed = set(writable_paths(doc))
        self.assertEqual(allowed, {"a.*.b.*.x", "a.*.c.*.*"})
        state = {"a": [{"b": [{"x": "1"}], "c": [["p", "q"]]}, {"b": [], "c": []}]}
        for good in ("a.0.b.0.x", "a.0.c.0.1"):
            self.assertTrue(may_write(good, allowed, state), good)
        for bad in ("a.0.b.1.x", "a.1.b.0.x", "a.2.b.0.x", "a.0.b.x.x", "a.*.b.*.x", "a.0.b.*.x", "a.0.b.0.y",
                    "a.0.b.0", "a.0.c.0.2"):
            self.assertFalse(may_write(bad, allowed, state), bad)

    def test_invalid_template_is_refused_at_start(self):
        doc = json.loads((CATALOG / "catalog.ui.json").read_text(encoding="utf-8"))
        doc["root"]["children"].append({"type": "blink"})
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "uikit_bad.ui.json"
            bad.write_text(json.dumps(doc), encoding="utf-8")
            with self.assertRaises(ValueError):
                App(bad, state={})


class KeepTest(unittest.TestCase):
    """App.keep (R14.15): state below one path survives a restart, whatever is wrong with the file."""

    DOC = {"uikit": 1, "root": {"type": "window", "title": "t", "children": [
        {"type": "table", "id": "t", "rows": "{rows}", "view": "{me.view.t}", "columns": [{"key": "a", "title": "A"}]}]}}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "view.json"

    def app(self, state=None, **kw):
        app = App(CATALOG / "x.ui.json", doc=self.DOC, state=state or {"rows": []}, **kw)
        self.addCleanup(app.close)
        app.keep("me.view", self.file)
        return app

    def client(self, app, user=None):
        c = Client(app.port, headers=[("Remote-User", user)] if user else ())
        self.addCleanup(c.close)
        return c, c.hello(app.token)

    def kept(self):
        return json.loads(self.file.read_text(encoding="utf-8"))

    def test_a_change_is_saved_soon_and_loaded_at_the_next_start(self):
        app = self.app()
        app.start()
        c, _ = self.client(app)
        view = {"widths": {"a": 90}, "note": "ä \ud83d"}  # half a surrogate pair must not stop the saving
        c.send({"type": "change", "path": "me.view.t", "value": view})
        end = time.monotonic() + 5
        while not self.file.exists() and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(self.kept(), {"t": view})  # while the application still runs
        app.set("me.view.t", {"ratio": 0.4})
        app.close()  # at once: the end saves too
        again = self.app({"rows": [], "me": {"view": {"t": {"ratio": 0.9}}, "other": 1}})
        self.assertEqual(again.get("me"), {"view": {"t": {"ratio": 0.4}}, "other": 1})
        self.assertEqual([p.name for p in self.file.parent.iterdir()], ["view.json"])

    def test_nothing_to_keep_writes_no_file(self):
        self.app().close()
        self.assertFalse(self.file.exists())

    def test_a_broken_file_is_put_aside(self):
        self.file.write_text('{"t": ', encoding="utf-8")
        with self.assertLogs("uikit", level="ERROR"):
            app = self.app({"rows": [], "me": {"view": {"t": {"ratio": 0.9}}}})
        self.assertEqual(app.get("me.view.t"), {"ratio": 0.9})
        self.assertEqual(Path(f"{self.file}.bak").read_text(encoding="utf-8"), '{"t": ')
        app.set("me.view.t", {"ratio": 0.2})
        app.close()
        self.assertEqual(self.kept(), {"t": {"ratio": 0.2}})

    def test_too_much_is_not_saved(self):
        self.file.write_text('{"t": {"ratio": 0.4}}', encoding="utf-8")
        app = self.app()
        app.set("me.view.t", {"x": "x" * 70_000})
        with self.assertLogs("uikit", level="ERROR"):
            app.close()
        self.assertEqual(self.kept(), {"t": {"ratio": 0.4}})

    def test_a_file_that_cannot_be_read_or_written_is_only_logged(self):
        self.file.mkdir()
        with self.assertLogs("uikit", level="ERROR"):
            app = self.app()
        app.set("me.view.t", {"ratio": 0.2})
        app.close()
        self.file = self.file.parent / "gone" / "view.json"
        app = self.app()
        app.set("me.view.t", {"ratio": 0.2})
        with self.assertLogs("uikit", level="ERROR"):
            app.close()

    def test_each_user_has_an_entry_and_the_defaults_stay_open(self):
        state = {"rows": [], "me": {"view": {"t": {"ratio": 0.5}}}}
        app = self.app(copy.deepcopy(state), user_header="Remote-User")
        app.start()
        anna, _ = self.client(app, "anna")
        self.client(app, "ben")
        second, _ = self.client(app, "anna")
        anna.send({"type": "change", "path": "me.view.t", "value": {"ratio": 0.2}})
        self.assertEqual(second.recv()["ops"], [{"path": "me.view.t", "value": {"ratio": 0.2}}])  # her other window follows
        app.close()
        self.assertEqual(self.kept(), {"anna": {"t": {"ratio": 0.2}}})  # ben changed nothing

        state["me"]["view"]["t"]["ratio"] = 0.6  # new default of the application
        app = self.app(state, user_header="Remote-User")
        app.start()
        for user, ratio in (("anna", 0.2), ("ben", 0.6)):
            self.assertEqual(self.client(app, user)[1]["state"]["me"], {"view": {"t": {"ratio": ratio}}}, user)
        app.close()
        self.assertEqual(self.kept(), {"anna": {"t": {"ratio": 0.2}}})

        self.file.write_text("[1]", encoding="utf-8")  # not one entry per user
        with self.assertLogs("uikit", level="ERROR"):
            self.app(state, user_header="Remote-User")
        self.assertTrue(Path(f"{self.file}.bak").exists())


if __name__ == "__main__":
    unittest.main()
