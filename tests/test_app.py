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
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
from uikit import App  # noqa: E402

CATALOG = ROOT / "catalog"
STATE = json.loads((CATALOG / "state.json").read_text(encoding="utf-8"))


class Client:
    """Just enough of RFC 6455 to talk to the server: masked text frames out, text frames in."""

    def __init__(self, port, origin=None, cookie=None):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        key = base64.b64encode(os.urandom(16)).decode()
        lines = ["GET /ws HTTP/1.1", f"Host: 127.0.0.1:{port}", "Upgrade: websocket", "Connection: Upgrade",
                 f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
        if origin:
            lines.append(f"Origin: {origin}")
        if cookie:
            lines.append(f"Cookie: {cookie}")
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

    def close(self):
        self.sock.close()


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
        self.app.set_lang("de")
        self.assertEqual(c.recv()["lang"], "de")
        self.app.refresh_rows("log")
        self.assertTrue(c.recv()["reset"])
        self.app.close()
        self.assertEqual(c.recv()["type"], "close")

    def test_static_files_only_from_the_web_folder(self):
        index = self.http("/")
        self.assertEqual((index.status, index.getheader("Content-Type")), (200, "text/html"))
        self.assertEqual(self.http("/core.js").getheader("Content-Type"), "text/javascript")
        self.assertEqual(self.http("/vendor/tabulator/tabulator.min.js").status, 200)
        # the Web Awesome loader finds its components only through this attribute
        page = (Path(__file__).resolve().parents[1] / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-webawesome="vendor/webawesome"', page)
        self.assertEqual(self.http("/vendor/webawesome/components/button/button.js").status, 200)
        for path in ("/../python/uikit/app.py", "/../catalog/state.json", "/%2e%2e/README.md", "/nope.js", "/vendor"):
            self.assertEqual(self.http(path).status, 404, path)

    def test_websocket_from_another_site_is_refused(self):
        self.assertEqual(self.client(origin="http://evil.example").status, 403)
        self.assertEqual(self.client(origin=f"http://127.0.0.1:{self.app.port}").status, 101)

    def test_token_is_not_logged(self):
        with self.assertLogs("uikit", level="DEBUG") as logs:
            c, _ = self.connected()
            self.client().hello("wrong")
        self.assertNotIn(self.app.token, "\n".join(logs.output))

    def test_invalid_template_is_refused_at_start(self):
        doc = json.loads((CATALOG / "catalog.ui.json").read_text(encoding="utf-8"))
        doc["root"]["children"].append({"type": "blink"})
        bad = Path(os.environ.get("TMPDIR", ".")) / "uikit_bad.ui.json"
        bad.write_text(json.dumps(doc), encoding="utf-8")
        with self.assertRaises(ValueError):
            App(bad, state={})


if __name__ == "__main__":
    unittest.main()
