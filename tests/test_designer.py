"""Self-test of the designer server:  python3 -m unittest tests.test_designer"""
import http.client
import json
import shutil
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "designer"))
sys.path.insert(0, str(ROOT / "python"))

import app as designer_app  # noqa: E402
from uikit import App  # noqa: E402

GOOD = json.dumps({"uikit": 1, "root": {"type": "window", "title": "T", "children": [
    {"type": "input", "label": "Name", "value": "{form.name}"},
    {"type": "tree", "nodes": "{nodes}"},
    {"type": "table", "id": "log", "paged": True, "columns": [{"key": "msg", "title": "Message"}]},
]}})
STATE = json.dumps({"form": {"name": "x"}, "nodes": []})


class DesignerTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = self.dir / "my.ui.json"
        self.d = designer_app.Designer(self.path)
        self.d.start()
        self.addCleanup(self.d.close)
        self.port = int(self.d.url.rsplit(":", 1)[1].strip("/"))

    def request(self, method, path, body=None, token=True, origin=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"X-Uikit-Token": self.d.token} if token else {}
        if origin:
            headers["Origin"] = origin
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def test_missing_file_starts_with_a_valid_starter(self):
        doc = self.d.doc()
        self.assertEqual((doc["name"], doc["state_name"]), ("my.ui.json", "my.state.json"))
        self.assertIn("template.schema.json", json.loads(doc["template"])["$schema"])
        result = self.d.draft(doc["template"], doc["state"])
        self.assertEqual((result["problems"], result["shown"]), ([], True))
        self.assertFalse(self.path.exists())  # nothing is written without Save

    def test_good_draft_is_shown_with_notes_for_web_only(self):
        result = self.d.draft(GOOD, STATE)
        self.assertTrue(result["shown"])
        self.assertEqual([(p["level"], p["path"]) for p in result["problems"]],
                         [("warning", "root.children[1]"), ("warning", "root.children[2]"), ("info", "root.children[1]")])
        self.assertIn("no label", result["problems"][0]["message"])
        self.assertIn("web only", result["problems"][2]["message"])
        self.assertEqual(self.d.preview.template["root"]["title"], "T")
        self.assertEqual(self.d.preview.state["form"]["name"], "x")
        total, rows = self.d.preview._rows["log"](0, 2, None)
        self.assertEqual((total, rows), (1000, [{"msg": "msg 1", "id": 1}, {"msg": "msg 2", "id": 2}]))

    def test_broken_draft_keeps_the_last_good_preview(self):
        self.d.draft(GOOD, STATE)
        for text in ("{ not json", json.dumps({"uikit": 1, "root": {"type": "window", "children": [{"type": "nope"}]}})):
            result = self.d.draft(text, STATE)
            self.assertFalse(result["shown"])
            self.assertEqual(result["problems"][0]["level"], "error")
            self.assertEqual(self.d.preview.template["root"]["title"], "T")
        result = self.d.draft(GOOD, "[1]")
        self.assertEqual((result["shown"], result["problems"][0]["file"]), (False, "state"))

    def test_missing_test_data_is_only_a_warning(self):
        result = self.d.draft(GOOD, "{}")
        self.assertTrue(result["shown"])
        self.assertIn(("warning", "state"), [(p["level"], p["path"]) for p in result["problems"]])

    def test_values_typed_in_the_preview_survive_template_edits(self):
        self.d.draft(GOOD, STATE)
        self.d.preview.set("form.name", "typed")
        self.d.draft(GOOD.replace('"T"', '"T2"'), STATE)
        self.assertEqual(self.d.preview.get("form.name"), "typed")
        self.d.draft(GOOD, STATE.replace('"x"', '"y"'))
        self.assertEqual(self.d.preview.get("form.name"), "y")

    def test_save_writes_and_notices_changes_on_disk(self):
        doc = self.d.doc()
        self.d.save(GOOD, "{}")
        self.assertEqual(self.path.read_text(encoding="utf-8"), GOOD + "\n")
        self.assertFalse((self.dir / "my.state.json").exists())  # empty test data creates no file
        self.d.save(GOOD, STATE)
        self.assertEqual(json.loads((self.dir / "my.state.json").read_text(encoding="utf-8")), json.loads(STATE))
        self.path.write_text(doc["template"], encoding="utf-8")
        import os
        os.utime(self.path, ns=(1, 1))  # someone else changed the file
        with self.assertRaises(designer_app.Conflict):
            self.d.save(GOOD, STATE)
        self.assertEqual(self.path.read_text(encoding="utf-8"), doc["template"])
        self.d.save(GOOD, STATE, force=True)
        self.assertEqual(self.path.read_text(encoding="utf-8"), GOOD + "\n")
        self.assertEqual(list(self.dir.glob("*.tmp")), [])

    def test_http_needs_token_and_own_origin(self):
        self.assertEqual(self.request("GET", "/api/doc", token=False)[0], 403)
        self.assertEqual(self.request("POST", "/api/save", {"template": "x", "state": ""}, token=False)[0], 403)
        self.assertEqual(self.request("POST", "/api/draft", {"template": GOOD, "state": STATE},
                                      origin="http://evil.example")[0], 403)
        self.assertFalse(self.path.exists())
        status, data = self.request("GET", "/api/doc")
        self.assertEqual((status, json.loads(data)["name"]), (200, "my.ui.json"))
        self.assertIn("#token=", json.loads(data)["preview"])

    def test_http_draft_save_view_and_bad_requests(self):
        status, data = self.request("POST", "/api/draft", {"template": GOOD, "state": STATE})
        self.assertEqual((status, json.loads(data)["shown"]), (200, True))
        status, data = self.request("POST", "/api/save", {"template": GOOD, "state": STATE})
        self.assertEqual(status, 200)
        self.assertTrue(self.path.exists())
        self.assertEqual(self.request("POST", "/api/view", {"mode": "dark"})[0], 200)
        self.assertEqual(self.d.preview.mode, "dark")
        self.assertEqual(self.request("POST", "/api/view", {"mode": "pink"})[0], 400)
        self.assertEqual(self.request("POST", "/api/view", {"lang": "xx"})[0], 400)
        self.d.preview.lang = "de"
        self.assertEqual(self.request("POST", "/api/view", {"lang": ""})[0], 200)
        self.assertIsNone(self.d.preview.lang)  # back to the default
        self.assertEqual(self.request("POST", "/api/draft", {"template": 5, "state": ""})[0], 400)
        status, data = self.request("POST", "/api/native", {})  # GOOD holds a tree, which is web only
        self.assertEqual((status, "tree" in json.loads(data)["error"]), (409, True))
        self.assertEqual(self.request("POST", "/api/nope", {})[0], 404)

    def test_static_files_schema_and_no_traversal(self):
        for path in ("/", "/designer.js", "/locate.js", "/edit.js", "/build.js", "/panel.js",
"/vendor/monaco/vs/loader.js",
                     "/vendor/monaco/vs/editor/editor.main.js", "/schema/template.schema.json"):
            self.assertEqual(self.request("GET", path, token=False)[0], 200, path)
        for path in ("/../app.py", "/%2e%2e/app.py", "/../blank.ui.json", "/nope.js"):
            self.assertEqual(self.request("GET", path, token=False)[0], 404, path)

    def test_only_the_preview_gets_the_selection_script(self):
        def get(url):
            with urllib.request.urlopen(url, timeout=5) as resp:
                return resp.read().decode()
        self.assertIn("/designer-pick.js", get(self.d.preview.url))
        self.assertIn(f"const DESIGNER = '{self.d.url.rstrip('/')}'", get(f"{self.d.preview.url}designer-pick.js"))
        normal = App(ROOT / "designer" / "blank.ui.json")
        normal.start()
        self.addCleanup(normal.close)
        self.assertNotIn("designer-pick", get(normal.url))
        self.assertEqual(self.d.doc()["rules"]["window_only"], ["dialog", "menu", "statusbar", "toolbar", "tray"])

    def test_existing_broken_file_can_be_opened(self):
        self.d.close()
        self.path.write_text("{ broken", encoding="utf-8")
        self.d = designer_app.Designer(self.path)
        self.d.start()
        doc = self.d.doc()
        self.assertEqual(doc["template"], "{ broken")
        self.assertFalse(self.d.draft(doc["template"], doc["state"])["shown"])


if __name__ == "__main__":
    unittest.main()
