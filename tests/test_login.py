"""Login option of the Python library: user file, sessions, lockout, logout, TLS.
Run: python3 -m unittest discover tests"""
import copy
import http.client
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))
import uikit_user  # noqa: E402
from test_app import CATALOG, STATE, Client  # noqa: E402
from uikit import App, auth  # noqa: E402

PASSWORD = "correct horse battery"




class LoginTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=os.environ.get("TMPDIR")))
        self.users = self.dir / "users.json"
        auth.set_user(self.users, "Anna", PASSWORD)
        auth.set_user(self.users, "ben", PASSWORD)
        with self.assertLogs("uikit", level="WARNING"):  # warns: login without TLS
            self.app = App(CATALOG / "catalog.ui.json", state=copy.deepcopy(STATE), users=self.users)
        self.app.start()
        self.clients = []

    def tearDown(self):
        for c in self.clients:
            c.close()
        self.app.close()
        shutil.rmtree(self.dir)

    def request(self, method, path, form=None, cookie=None, origin=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.app.port, timeout=10)
        headers = {"Content-Type": "application/x-www-form-urlencoded"} if form else {}
        if cookie:
            headers["Cookie"] = cookie
        if origin:
            headers["Origin"] = origin
        conn.request(method, path, urlencode(form) if form else None, headers)
        resp = conn.getresponse()
        resp.body = resp.read().decode("utf-8")
        conn.close()
        return resp

    def log_in(self, name="anna", password=PASSWORD):
        with self.assertLogs("uikit"):
            return self.request("POST", "/login", {"name": name, "password": password})

    def cookie(self, name="anna"):
        resp = self.log_in(name)
        self.assertEqual((resp.status, resp.getheader("Location")), (303, "/"))
        return resp.getheader("Set-Cookie").split(";")[0]

    def ws(self, cookie):
        c = Client(self.app.port, cookie=cookie)
        self.clients.append(c)
        return c

    def connected(self, cookie):
        c = self.ws(cookie)
        self.assertEqual(c.status, 101)
        return c, c.hello(None)

    def test_nothing_is_served_without_login(self):
        for path in ("/", "/core.js", "/vendor/tabulator/tabulator.min.js"):
            resp = self.request("GET", path)
            self.assertEqual((resp.status, resp.getheader("Location")), (303, "/login"), path)
        self.assertEqual(self.ws(None).status, 401)
        self.assertEqual(self.ws(f"uikit_session_{self.app.port}=made-up").status, 401)
        self.assertIsNone(self.app.token)  # no token that could get around the login

    def test_login_page_is_fixed_and_escaped(self):
        page = self.request("GET", "/login")
        self.assertEqual(page.status, 200)
        self.assertIn("frame-ancestors 'none'", page.getheader("Content-Security-Policy"))
        # "no-referrer" makes browsers post the form with "Origin: null", which same_origin refuses
        self.assertEqual(page.getheader("Referrer-Policy"), "same-origin")
        self.assertIn("<h1>uikit catalog</h1>", page.body)
        self.assertIn('autocomplete="current-password"', page.body)
        html = auth.login_page("<script>", self.app.theme, "dark", "de", "locked").decode()
        self.assertNotIn("<script>", html)
        self.assertIn("Zu viele Fehlversuche", html)

    def test_login_gives_a_session_cookie_and_the_user_name(self):
        cookie = self.cookie("ANNA ")  # names are case-insensitive
        attrs = self.log_in().getheader("Set-Cookie")
        self.assertIn("HttpOnly", attrs)
        self.assertIn("SameSite=Strict", attrs)
        self.assertEqual(self.request("GET", "/", cookie=cookie).status, 200)
        _, init = self.connected(cookie)
        self.assertEqual(init["state"]["uikit"], {"user": "anna"})
        self.assertNotIn("uikit", self.app.state)  # per connection, never shared

    def test_routes_and_downloads_under_the_login(self):
        self.app.route("/api/me")(lambda req: (200, {"user": req.user}))
        self.app.route("/healthz", public=True)(lambda req: (200, "ok"))
        self.assertEqual(self.request("GET", "/healthz").body, "ok")  # before the login gate
        self.assertEqual(self.request("GET", "/api/me").status, 401)  # no redirect for an API
        anna, ben = self.cookie(), self.cookie("ben")
        self.assertEqual(json.loads(self.request("GET", "/api/me", cookie=anna).body), {"user": "anna"})
        # a download link only works in the login that asked for it
        self.app.on("export")(lambda data: self.app.download(b"x", "a.txt"))
        c, _ = self.connected(anna)
        c.send({"type": "event", "name": "export"})
        url = c.recv()["url"]
        self.assertEqual(self.request("GET", url, cookie=ben).status, 404)
        c.send({"type": "event", "name": "export"})
        url = c.recv()["url"]
        resp = self.request("GET", url, cookie=anna)
        self.assertEqual((resp.status, resp.body), (200, "x"))

    def test_handler_sees_who_caused_the_event(self):
        seen = []
        self.app.on("form.save")(lambda data: seen.append(self.app.user) or self.app.set("status.message", "x"))
        a, _ = self.connected(self.cookie("anna"))
        b, _ = self.connected(self.cookie("ben"))
        b.send({"type": "event", "name": "form.save"})
        a.recv()
        self.assertEqual(seen, ["ben"])
        self.assertIsNone(self.app.user)  # outside a handler

    def test_wrong_password_and_unknown_user_look_the_same(self):
        for name, password in (("anna", "wrong password 123"), ("nobody", PASSWORD), ("<b>", PASSWORD), ("", "")):
            resp = self.log_in(name, password)
            self.assertEqual(resp.status, 401, name)
            self.assertIsNone(resp.getheader("Set-Cookie"))
            self.assertIn("User name or password is wrong.", resp.body)

    def test_direct_link_survives_the_login(self):
        link = "?view=tasks&task=%C3%A4"
        self.assertEqual(self.request("GET", "/" + link).getheader("Location"), "/login" + link)
        self.assertIn('<form method="post">', self.request("GET", "/login" + link).body)  # posts to the same address
        with self.assertLogs("uikit"):
            self.assertEqual(self.request("POST", "/login" + link, {"name": "anna", "password": "wrong"}).status, 401)
            resp = self.request("POST", "/login" + link, {"name": "anna", "password": PASSWORD})
            self.assertEqual((resp.status, resp.getheader("Location")), (303, "/" + link))
            # never to another site, whatever the link says
            other = self.request("POST", "/login?//evil.example", {"name": "anna", "password": PASSWORD})
            self.assertEqual(other.getheader("Location"), "/?//evil.example")
        cookie = resp.getheader("Set-Cookie").split(";")[0]
        self.assertEqual(self.request("GET", "/login" + link, cookie=cookie).getheader("Location"), "/" + link)

    def test_click_on_another_site_asks_again_with_the_cookie(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.app.port, timeout=10)
        self.addCleanup(conn.close)
        conn.request("GET", "/?task=12", headers={"Sec-Fetch-Site": "cross-site"})
        resp = conn.getresponse()
        self.assertEqual((resp.status, resp.getheader("Refresh"), resp.read()), (200, "0; url=/login?task=12", b""))

    def test_login_from_another_site_is_refused(self):
        resp = self.request("POST", "/login", {"name": "anna", "password": PASSWORD}, origin="http://evil.example")
        self.assertEqual(resp.status, 403)

    def test_five_failures_lock_the_name_with_growing_time(self):
        clock = [1000.0]
        self.app.login.now = lambda: clock[0]
        for _ in range(5):
            self.assertEqual(self.log_in("anna", "wrong password 123").status, 401)
        locked = self.log_in("anna")  # even the right password is refused now
        self.assertEqual(locked.status, 429)
        self.assertIn("Too many failed attempts", locked.body)
        self.assertEqual(self.log_in("ben").status, 303)  # other names are not affected
        clock[0] += 61
        for _ in range(5):
            self.log_in("anna", "wrong password 123")
        clock[0] += 61
        self.assertEqual(self.log_in("anna").status, 429)  # second lock lasts 120 s
        clock[0] += 60
        self.assertEqual(self.log_in("anna").status, 303)

    def test_logout_ends_only_the_own_session_in_all_its_windows(self):
        anna, ben = self.cookie("anna"), self.cookie("ben")
        a1, _ = self.connected(anna)
        a2, _ = self.connected(anna)
        b, _ = self.connected(ben)
        with self.assertLogs("uikit"):
            a1.send({"type": "event", "name": "uikit.logout"})
            self.assertEqual(a1.recv()["code"], "logged_out")
        self.assertEqual(a2.recv()["code"], "logged_out")
        self.assertEqual(self.request("GET", "/", cookie=anna).status, 303)
        self.app.set("status.message", "still here")
        self.assertEqual(b.recv()["type"], "patch")

    def test_idle_session_ends(self):
        clock = [0.0]
        self.app.login.now = lambda: clock[0]
        cookie = self.cookie()
        c, _ = self.connected(cookie)
        clock[0] += 8 * 3600 - 10
        self.assertEqual(self.request("GET", "/", cookie=cookie).status, 200)  # counts as activity
        clock[0] += 8 * 3600 - 10
        c.send({"type": "ping"})  # the page's question whether the connection lives is no activity
        self.assertEqual(c.recv()["code"], "unknown_type")
        clock[0] += 11
        with self.assertLogs("uikit"):
            c.send({"type": "ping"})
            self.assertEqual(c.recv()["code"], "logged_out")
        self.assertEqual(self.ws(cookie).status, 401)

    def test_new_password_or_removal_ends_the_sessions(self):
        anna, ben = self.cookie("anna"), self.cookie("ben")
        a, _ = self.connected(anna)
        b, _ = self.connected(ben)
        auth.set_user(self.users, "anna", "another long password")
        with self.assertLogs("uikit"):
            self.app.set("status.message", "x")  # next message to the renderers
            self.assertEqual(a.recv()["code"], "logged_out")
        self.assertEqual(b.recv()["type"], "patch")
        auth.remove_user(self.users, "ben")
        with self.assertLogs("uikit"):
            self.assertEqual(self.request("GET", "/", cookie=ben).status, 303)
        self.assertEqual(self.log_in("anna", "another long password").status, 303)

    def test_broken_user_file_lets_nobody_in(self):
        cookie = self.cookie()
        self.users.write_text("{", encoding="utf-8")
        with self.assertLogs("uikit", level="ERROR"):
            self.assertEqual(self.request("GET", "/", cookie=cookie).status, 303)


class UserFileTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=os.environ.get("TMPDIR")))
        self.users = self.dir / "users.json"

    def tearDown(self):
        shutil.rmtree(self.dir)

    def tool(self, *argv, passwords=()):
        answers = iter(passwords)
        return uikit_user.main([str(a) for a in argv], ask=lambda prompt: next(answers))

    def test_tool_adds_changes_lists_and_removes(self):
        self.assertEqual(self.tool("add", self.users, "Anna", passwords=[PASSWORD, PASSWORD]), 0)
        entry = json.loads(self.users.read_text(encoding="utf-8"))["users"]["anna"]
        self.assertNotIn(PASSWORD, self.users.read_text(encoding="utf-8"))
        self.assertTrue(auth.check_password(entry, PASSWORD))
        self.assertFalse(auth.check_password(entry, PASSWORD + "x"))
        self.assertFalse(auth.check_password(None, PASSWORD))
        if os.name != "nt":
            self.assertEqual(self.users.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.tool("passwd", self.users, "anna", passwords=["another long password"] * 2), 0)
        self.assertEqual(self.tool("list", self.users), 0)
        self.assertEqual(self.tool("remove", self.users, "anna"), 0)
        self.assertEqual(auth.read_users(self.users), {})

    def test_tool_refuses_what_would_be_a_mistake(self):
        self.tool("add", self.users, "anna", passwords=[PASSWORD, PASSWORD])
        for argv, passwords in ((("add", self.users, "anna"), [PASSWORD, PASSWORD]),      # exists
                                (("passwd", self.users, "ben"), [PASSWORD, PASSWORD]),    # does not exist
                                (("add", self.users, "ben"), ["short", "short"]),         # too short
                                (("add", self.users, "ben"), [PASSWORD, PASSWORD + "x"]),  # typo
                                (("add", self.users, "be n"), [PASSWORD, PASSWORD]),      # name
                                (("remove", self.users, "ben"), [])):
            self.assertEqual(self.tool(*argv, passwords=passwords), 1, argv)
        self.assertEqual(list(auth.read_users(self.users)), ["anna"])

    @unittest.skipIf(os.name == "nt", "file modes are not checked on Windows")
    def test_file_readable_by_others_is_refused(self):
        auth.set_user(self.users, "anna", PASSWORD)
        os.chmod(self.users, 0o644)
        with self.assertRaisesRegex(ValueError, "chmod 600"):
            App(CATALOG / "catalog.ui.json", state={}, users=self.users)

    def test_login_is_for_the_web_renderer_only(self):
        auth.set_user(self.users, "anna", PASSWORD)
        with self.assertRaisesRegex(ValueError, "web renderer only"):
            App(CATALOG / "catalog.ui.json", state={}, users=self.users, renderer="native")


@unittest.skipUnless(shutil.which("openssl"), "openssl is needed to make a test certificate")
class TlsTest(unittest.TestCase):
    def test_https_with_secure_cookie(self):
        tmp = Path(tempfile.mkdtemp(dir=os.environ.get("TMPDIR")))
        self.addCleanup(shutil.rmtree, tmp)
        cert, key, users = tmp / "cert.crt", tmp / "key.txt", tmp / "users.json"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
        auth.set_user(users, "anna", PASSWORD)
        with self.assertNoLogs("uikit", level="WARNING"):  # no warning about missing TLS
            app = App(CATALOG / "catalog.ui.json", state=copy.deepcopy(STATE), users=users, tls=(cert, key))
        app.start()
        self.addCleanup(app.close)
        self.assertTrue(app.url.startswith("https://"))
        conn = http.client.HTTPSConnection("127.0.0.1", app.port, timeout=10,
                                           context=ssl.create_default_context(cafile=str(cert)))
        conn.request("POST", "/login", urlencode({"name": "anna", "password": PASSWORD}),
                     {"Content-Type": "application/x-www-form-urlencoded"})
        resp = conn.getresponse()
        resp.read()
        self.assertEqual(resp.status, 303)
        self.assertIn("; Secure", resp.getheader("Set-Cookie"))
        conn.request("GET", "/", headers={"Cookie": resp.getheader("Set-Cookie").split(";")[0]})
        self.assertEqual(conn.getresponse().status, 200)
        conn.close()


if __name__ == "__main__":
    unittest.main()
