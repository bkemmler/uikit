"""Tests for the Python side of the native renderer: start of the display program, the
catalog's native template, the designer's native preview. The display program itself is
replaced by a small script; its own tests are the Rust unit tests (cargo test)."""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "designer"))
sys.path.insert(0, str(ROOT / "python"))
from uikit import App, find_native  # noqa: E402

import app as designer_app  # noqa: E402
from test_app import Client  # noqa: E402

CATALOG = ROOT / "catalog"
PLAIN = json.dumps({"uikit": 1, "root": {"type": "window", "title": "T", "children": [{"type": "text", "text": "x"}]}})
WEB_ONLY = json.dumps({"uikit": 1, "root": {"type": "window", "title": "T", "children": [{"type": "tree", "nodes": "{nodes}"}]}})


def catalog_module():
    spec = importlib.util.spec_from_file_location("catalog_app", CATALOG / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipIf(os.name == "nt", "the stand-in for the display program is a script with a shebang line")
class NativeTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.seen = self.dir / "seen.json"
        # stand-in for the display program: notes how it was called and ends
        self.fake = self.dir / "uikit-native"
        self.fake.write_text(
            f"#!{sys.executable}\nimport json, os, sys\n"
            f"json.dump({{'argv': sys.argv[1:], 'url': os.environ.get('UIKIT_URL'), 'token': os.environ.get('UIKIT_TOKEN')}},"
            f" open({str(self.seen)!r}, 'w'))\n", encoding="utf-8")
        self.fake.chmod(0o755)
        self.doc = catalog_module().native_template()

    def test_native_renderer_refuses_web_only_elements(self):
        with self.assertRaisesRegex(ValueError, "web"):
            App(CATALOG / "catalog.ui.json", state={}, renderer="native")
        with self.assertRaises(ValueError):
            App(CATALOG / "catalog.ui.json", state={}, renderer="qt")
        app = App(CATALOG / "catalog.ui.json", state={}, renderer="native", doc=self.doc)
        self.assertEqual(len(app.template["root"]["children"]), len(self.doc["root"]["children"]))

    def test_catalog_native_template_keeps_everything_but_the_web_only_tab(self):
        full = json.loads((CATALOG / "catalog.ui.json").read_text(encoding="utf-8"))
        count = lambda doc: sum(1 for _ in designer_app.check.elements(doc["root"]))  # noqa: E731
        types = {el["type"] for el, _p, _q in designer_app.check.elements(self.doc["root"])}
        self.assertFalse(types & {"tree", "chart", "embed"})
        self.assertTrue({"table", "split", "tabs", "input", "select", "dialog", "menu", "richtext"} <= types)
        self.assertLess(count(self.doc), count(full))

    def test_program_is_found_by_environment_first(self):
        with mock.patch.dict(os.environ, {"UIKIT_NATIVE": str(self.fake)}):
            self.assertEqual(find_native(), str(self.fake))
        with mock.patch.dict(os.environ, {"UIKIT_NATIVE": str(self.dir / "missing")}):
            self.assertNotEqual(find_native(), str(self.dir / "missing"))

    def test_run_starts_the_program_and_ends_with_it(self):
        app = App(CATALOG / "catalog.ui.json", state={}, renderer="native", doc=self.doc)
        with mock.patch.dict(os.environ, {"UIKIT_NATIVE": str(self.fake)}):
            runner = threading.Thread(target=app.run, daemon=True)
            runner.start()
            runner.join(15)
        self.assertFalse(runner.is_alive(), "run() must return when the native window ends")
        seen = json.loads(self.seen.read_text())
        self.assertEqual(seen["argv"], [])  # the token is not on the command line
        self.assertEqual(seen["token"], app.token)
        self.assertRegex(seen["url"], r"^http://127\.0\.0\.1:\d+/$")

    def test_two_windows_are_two_apps_that_keep_apart(self):
        """The way README.md describes under "Several windows"."""
        doc = {"uikit": 1, "root": {"type": "window", "title": "T", "children": [{"type": "input", "value": "{name}"}]}}
        main, editor = (App(CATALOG / "catalog.ui.json", state={"name": "nas01"}, renderer="native", doc=doc)
                        for _ in range(2))
        events = []
        main.on("*")(lambda name, data: (events.append(("main", name)), editor.window(focus=True)))

        @editor.on("*")
        def save(name, data):
            events.append(("editor", name))
            main.set("name", editor.get("name"))

        def connect(app, token):
            client = Client(app.port)
            self.addCleanup(client.close)
            return client, client.hello(token, renderer="native")

        for app in (main, editor):
            app.start()
            self.addCleanup(app.close)
        self.assertEqual(connect(editor, main.token)[1].get("code"), "bad_token")
        m, _ = connect(main, main.token)
        e, _ = connect(editor, editor.token)

        e.send({"type": "change", "path": "name", "value": "nas02"})
        e.send({"type": "event", "name": "save"})
        # the first thing the main window hears is the value set by the handler, not the typing
        self.assertEqual(m.recv(), {"type": "patch", "ops": [{"path": "name", "value": "nas02"}]})
        m.send({"type": "change", "path": "name", "value": "nas03"})
        m.send({"type": "event", "name": "open"})
        self.assertEqual(e.recv(), {"type": "window", "focus": True})  # and no patch before it
        self.assertEqual((main.get("name"), editor.get("name")), ("nas03", "nas02"))
        self.assertEqual(events, [("editor", "save"), ("main", "open")])

        # the stand-in ends at once, like a window closed by the user: it can be opened again
        with mock.patch.dict(os.environ, {"UIKIT_NATIVE": str(self.fake)}):
            for _ in range(2):
                self.seen.unlink(missing_ok=True)
                self.assertEqual(editor.open_native().wait(15), 0)
                self.assertEqual(json.loads(self.seen.read_text())["token"], editor.token)

        editor.close()
        self.assertEqual(e.recv(), {"type": "close"})
        main.set("name", "nas04")
        self.assertEqual(m.recv(), {"type": "patch", "ops": [{"path": "name", "value": "nas04"}]})

    def test_missing_program_is_said_clearly(self):
        app = App(CATALOG / "catalog.ui.json", state={}, renderer="native", doc=self.doc)
        self.addCleanup(app.close)
        app.start()
        with mock.patch("uikit.app.find_native", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "cargo build"):
                app.open_native()

    def test_designer_native_preview(self):
        d = designer_app.Designer(self.dir / "my.ui.json")
        d.start()
        self.addCleanup(d.close)
        self.assertTrue(d.draft(WEB_ONLY, '{"nodes": []}')["shown"])
        with self.assertRaisesRegex(ValueError, "tree"):
            d.native()
        d.draft(PLAIN, "{}")
        with mock.patch("uikit.app.find_native", return_value=None):
            with self.assertRaisesRegex(ValueError, "cargo build"):
                d.native()
        with mock.patch.dict(os.environ, {"UIKIT_NATIVE": str(self.fake)}):
            d.native()
            for _ in range(100):
                if self.seen.exists() and self.seen.stat().st_size:
                    break
                threading.Event().wait(0.1)
        self.assertEqual(json.loads(self.seen.read_text())["token"], d.preview.token)


if __name__ == "__main__":
    unittest.main()
