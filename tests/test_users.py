"""Several users: own state under me.*, check function as login, user from a proxy header.
Run: python3 -m unittest discover tests"""
import copy
import http.client
import os
import sys
import unittest
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "tests"))
from test_app import CATALOG, Client  # noqa: E402
from uikit import App  # noqa: E402

DOC = {"uikit": 1, "i18n": {"de": "i18n/de.json", "en": "i18n/en.json"}, "default_lang": "en",
       "root": {"type": "window", "title": "t", "children": [
           {"type": "input", "id": "f", "value": "{me.filter}"},
           {"type": "text", "text": "{shared}"},
           {"type": "button", "text": "go", "on_click": "go"}]}}
STATE = {"shared": 0, "me": {"filter": "all"}}


def check(name, password):
    if name == "boom":
        raise RuntimeError("database down")
    return "yes" if name == "odd" else password == f"pw-{name}"


class Base(unittest.TestCase):
    def setUp(self):
        self.clients = []

    def tearDown(self):
        for c in self.clients:
            c.close()
        self.app.close()

    def request(self, method, path, form=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.app.port, timeout=10)
        headers = dict(headers or {})
        if form:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        conn.request(method, path, urlencode(form) if form else None, headers)
        resp = conn.getresponse()
        resp.body = resp.read().decode("utf-8")
        conn.close()
        return resp

    def ws(self, **kw):
        c = Client(self.app.port, **kw)
        self.clients.append(c)
        return c


class CheckFunctionTest(Base):
    def setUp(self):
        super().setUp()
        with self.assertLogs("uikit", level="WARNING"):  # login without TLS
            self.app = App(CATALOG / "x.ui.json", state=copy.deepcopy(STATE), doc=copy.deepcopy(DOC), users=check)
        self.app.start()

    def log_in(self, name, password=None):
        with self.assertLogs("uikit"):
            return self.request("POST", "/login", {"name": name, "password": password or f"pw-{name}"})

    def connected(self, name):
        resp = self.log_in(name)
        self.assertEqual(resp.status, 303)
        c = self.ws(cookie=resp.getheader("Set-Cookie").split(";")[0])
        return c, c.hello(None)

    def test_only_true_from_the_check_lets_in(self):
        self.assertEqual(self.log_in("Anna", "pw-anna").status, 303)  # reaches the check as "anna"
        self.assertEqual(self.log_in("anna", "wrong").status, 401)
        self.assertEqual(self.log_in("odd").status, 401)  # "yes" is not True
        with self.assertLogs("uikit", level="ERROR"):
            self.assertEqual(self.request("POST", "/login", {"name": "boom", "password": "x"}).status, 401)

    def test_me_state_belongs_to_one_user(self):
        a1, init = self.connected("anna")
        a2, _ = self.connected("anna")
        b, init_b = self.connected("ben")
        self.assertEqual((init["state"]["me"], init["state"]["shared"]), ({"filter": "all"}, 0))
        a1.send({"type": "change", "path": "me.filter", "value": "open"})
        self.assertEqual(a2.recv()["ops"], [{"path": "me.filter", "value": "open"}])
        self.app.set("shared", 1)  # ben's next message is this, so anna's change did not reach him
        self.assertEqual(b.recv()["ops"], [{"path": "shared", "value": 1}])
        a1.recv(), a2.recv()
        self.assertEqual(self.app.get("me.filter", user="anna"), "open")
        self.assertEqual(self.app.get("me.filter", user="ben"), "all")
        self.assertEqual(self.app.state["me"], {"filter": "all"})  # the defaults stay
        with self.assertRaisesRegex(ValueError, "user="):
            self.app.get("me.filter")  # outside a handler: whose?
        self.app.set("me.filter", "mine", user="ben")
        self.assertEqual(b.recv()["ops"], [{"path": "me.filter", "value": "mine"}])
        _, again = self.connected("ben")
        self.assertEqual(again["state"]["me"], {"filter": "mine"})

    def test_handler_answers_go_to_the_user_who_caused_them(self):
        def go(data):
            self.app.set("me.count", self.app.get("me.count", 0) + 1)
            self.app.notify("done")
            self.app.set_lang("de")
            self.app.set_region("de-AT")
        self.app.on("go")(go)
        a, _ = self.connected("anna")
        b, _ = self.connected("ben")
        a.send({"type": "event", "name": "go", "data": {}})
        self.assertEqual(a.recv()["ops"], [{"path": "me.count", "value": 1}])
        self.assertEqual(a.recv()["type"], "notify")
        self.assertEqual(a.recv()["lang"], "de")
        self.assertEqual(a.recv()["region"], "de-AT")
        self.app.set("shared", 2)
        self.assertEqual(b.recv()["ops"], [{"path": "shared", "value": 2}])
        _, init = self.connected("ben")
        self.assertEqual(init["lang"], "en")  # ben's language did not change
        self.assertNotIn("region", init)

    def test_refresh_rows_reaches_only_the_named_user(self):
        a1, _ = self.connected("anna")
        a2, _ = self.connected("anna")
        b, _ = self.connected("ben")
        self.app.refresh_rows("t", user="anna")
        self.app.refresh_rows("all")
        for window, tables in ((a1, ["t", "all"]), (a2, ["t", "all"]), (b, ["all"])):
            self.assertEqual([window.recv()["id"] for _ in tables], tables)

    def test_link_belongs_to_one_user(self):
        self.app.on("go")(lambda data: self.app.link(task="12"))
        a1, _ = self.connected("anna")
        a2, _ = self.connected("anna")
        b, _ = self.connected("ben")
        a1.send({"type": "event", "name": "go"})
        self.assertEqual(a1.recv(), {"type": "link", "params": {"task": "12"}, "push": True})
        self.assertEqual(a2.recv(), {"type": "link", "params": {"task": "12"}, "push": False})
        self.app.set("shared", 1)
        self.assertEqual(b.recv()["type"], "patch")  # ben got no link
        with self.assertRaises(RuntimeError):
            self.app.link(task="13")  # outside a handler: whose?

    def test_connect_handler_sets_the_role(self):
        self.app.on("uikit.connect")(lambda d: self.app.set("me.role", "admin" if d["user"] == "anna" else "user"))
        a, _ = self.connected("anna")
        self.assertEqual(a.recv()["ops"], [{"path": "me.role", "value": "admin"}])
        self.assertEqual(self.app.get("me.role", user="anna"), "admin")

    def test_logout_ends_all_windows_of_one_user_at_once(self):
        a1, _ = self.connected("anna")
        a2, _ = self.connected("anna")
        b, _ = self.connected("ben")
        with self.assertLogs("uikit"):
            self.assertEqual(self.app.logout("Anna"), 2)
        for c in (a1, a2):
            self.assertEqual(c.recv()["code"], "logged_out")
        self.app.set("shared", 3)
        self.assertEqual(b.recv()["ops"], [{"path": "shared", "value": 3}])
        self.assertEqual(self.app.logout("anna"), 0)


class UserHeaderTest(Base):
    def setUp(self):
        super().setUp()
        self.app = App(CATALOG / "x.ui.json", state=copy.deepcopy(STATE), doc=copy.deepcopy(DOC),
                       user_header="Remote-User")
        self.app.start()

    def test_user_comes_from_the_proxy_header(self):
        self.assertIsNone(self.app.token)
        self.assertEqual(self.request("GET", "/").status, 401)
        self.assertEqual(self.request("GET", "/", headers={"Remote-User": "anna"}).status, 200)
        self.assertEqual(self.ws().status, 401)
        c = self.ws(headers=[("Remote-User", "anna")])
        init = c.hello(None)
        self.assertEqual((init["state"]["uikit"], init["state"]["me"]), ({"user": "anna"}, {"filter": "all"}))
        self.app.route("/api/me")(lambda req: (200, {"user": req.user}))
        self.assertEqual(self.request("GET", "/api/me").status, 401)
        self.assertEqual(self.request("GET", "/api/me", headers={"Remote-User": "ben"}).body, '{"user": "ben"}')

    def test_refused_where_others_could_send_the_header(self):
        def make(**kw):
            return App(CATALOG / "x.ui.json", state=copy.deepcopy(STATE), doc=copy.deepcopy(DOC),
                       user_header="Remote-User", **kw)
        with self.assertRaisesRegex(ValueError, "trust_proxy"):
            make(host="0.0.0.0")
        make(host="0.0.0.0", trust_proxy=True)
        with self.assertRaisesRegex(ValueError, "exclude"):
            make(users=check)


if __name__ == "__main__":
    unittest.main()
