"""Operates the web renderer like a user: real mouse and keyboard in a headless Firefox, checked
against the application's state and the events it receives. Skipped without Firefox.
Run: python3 -m unittest discover -s tests -p 'test_clicks.py'"""
import socket
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tests")]

from marionette import FIREFOX, Marionette, until  # noqa: E402
from uikit import App  # noqa: E402


def uk(id, inner=""):
    return f'[data-uk="{id}"] {inner}'.strip()


def cell(row, field, table="t"):
    """The cell of the row at this position (0 = first)."""
    return uk(table, f'.tabulator-row:nth-child({row + 1}) .tabulator-cell[tabulator-field="{field}"]')


@unittest.skipUnless(FIREFOX, "firefox not installed")
class ClickTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ff = Marionette()

    @classmethod
    def tearDownClass(cls):
        log = cls.ff.console.read_text(encoding="utf-8", errors="replace")
        cls.ff.close()
        # not Firefox's own errors: RSLoader looks for its settings server, resource:// are its modules
        errors = [line for line in log.splitlines() if line.startswith(("console.error", "JavaScript error: http"))
                  and "RSLoader" not in line]
        if errors:
            raise AssertionError("errors in the page's console:\n" + "\n".join(errors))

    def show(self, children, state=None, setup=None, **window):
        """Starts an App with these elements and opens it; self.events collects (name, data)."""
        doc = {"uikit": 1, "root": {"type": "window", "title": "t", "children": children, **window}}
        self.app = app = App(ROOT / "tests" / "clicks.ui.json", doc=doc, state=state or {}, lang="en", mode="light")
        self.events = []
        app.on("*")(lambda name, data: self.events.append((name, data)))
        if setup:
            setup(app)
        app.start()
        self.addCleanup(app.close)
        self.ff.open(app)
        until(lambda: self.ff.js("return !!document.querySelector('#app > *')"), "the window is built")

    def expect(self, *events):
        """Exactly these events have arrived since the last call."""
        until(lambda: len(self.events) >= len(events), f"events {events}, got {self.events}")
        got = self.events[:]
        self.events.clear()
        self.assertEqual(got, list(events))

    def state(self, path, value):
        until(lambda: self.app.get(path) == value, f"{path} == {value!r}")

    # ---- inputs ----

    def test_inputs_reach_the_state_before_the_click(self):
        self.show([
            {"type": "input", "id": "name", "label": "Name", "value": "{name}"},
            {"type": "select", "id": "size", "value": "{size}", "on_change": "size",
             "options": [{"value": "s", "label": "Small"}, {"value": "l", "label": "Large"}]},
            {"type": "checkbox", "id": "ok", "label": "OK", "value": "{ok}", "on_change": "ok"},
            {"type": "button", "id": "go", "text": "Go", "on_click": "go"},
        ], {"name": "", "size": "s", "ok": False})
        self.app.on("go")(lambda data: self.events.append(("go", self.app.get("name"))))
        self.ff.click(uk("name", "wa-input"))
        self.ff.type("Ada")
        self.ff.click(uk("go"))
        self.expect(("go", "Ada"))
        self.ff.click(uk("size"))
        self.ff.click('wa-option[value="1"]')
        self.expect(("size", {"value": "l"}))
        until(lambda: not self.ff.visible("wa-option"), "the list is closed")  # it covers the checkbox
        self.ff.click(uk("ok"))
        self.expect(("ok", {"value": True}))
        self.assertEqual((self.app.get("size"), self.app.get("ok")), ("l", True))

    def test_empty_required_input_blocks_the_click(self):
        self.show([
            {"type": "input", "id": "name", "label": "Name", "value": "{name}", "required": True, "message": "missing"},
            {"type": "button", "id": "go", "text": "Go", "on_click": "go", "validate": True},
        ], {"name": ""})
        self.ff.click(uk("go"))
        until(lambda: self.ff.text(uk("name", ".uk-error")) == "missing", "the message is shown")
        self.ff.click(uk("name", "wa-input"))
        self.ff.type("x")
        self.ff.click(uk("go"))
        self.expect(("go", {}))  # only this click, not the blocked one
        self.assertFalse(self.ff.visible(uk("name", ".uk-error")))

    def test_secret_travels_only_with_the_click(self):
        self.show([
            {"type": "input", "id": "pin", "label": "PIN", "secret": True},
            {"type": "button", "id": "go", "text": "Go", "on_click": "go"},
        ])
        self.ff.click(uk("pin", "wa-input"))
        self.ff.type("4711")
        self.ff.click(uk("go"))
        self.expect(("go", {"secrets": {"pin": "4711"}}))
        self.assertEqual(self.app.state, {})
        self.assertEqual(self.ff.js("return document.querySelector(arguments[0]).value", uk("pin", "wa-input")), "")

    # ---- table ----

    TABLE = {"type": "table", "id": "t", "grow": 1, "rows": "{rows}", "selected": "{sel}", "on_select": "select",
             "on_activate": "open", "on_sort": "sort",
             "context_menu": [{"text": "Ping", "on_click": "ping"}],
             "columns": [{"key": "name", "title": "Name", "sortable": True}, {"key": "n", "title": "N"}]}
    ROWS = [{"id": i, "name": f"row {i}", "n": i} for i in range(1, 6)]

    def test_table_select_activate_sort_menu_and_keys(self):
        self.show([self.TABLE], {"rows": self.ROWS, "sel": None})
        self.ff.click(cell(1, "name"))
        self.expect(("select", {"row_key": 2}))
        self.state("sel", 2)
        self.ff.click(cell(2, "name"), count=2)
        self.expect(("select", {"row_key": 3}), ("open", {"row_key": 3}))
        self.ff.press("ArrowDown")
        self.expect(("select", {"row_key": 4}))
        self.ff.press("Enter")
        self.expect(("open", {"row_key": 4}))
        self.ff.click(uk("t", '.tabulator-col[tabulator-field="name"]'))
        self.expect(("sort", {"key": "name", "dir": "asc"}))
        self.ff.click(cell(0, "name"), button=2)
        self.ff.click(".tabulator-menu-item")
        self.expect(("select", {"row_key": 1}), ("ping", {"row_key": 1}))

    def test_paged_table_loads_more_while_scrolling(self):
        asked = []

        def setup(app):
            @app.rows("t")
            def rows(offset, count, sort):
                asked.append(offset)
                return 1000, [{"id": i, "name": f"row {i}", "n": i} for i in range(offset, offset + count)]

        table = {k: v for k, v in self.TABLE.items() if k != "rows"}
        self.show([{**table, "paged": True}], {"sel": None}, setup)
        until(lambda: self.ff.text(cell(0, "name")) == "row 0", "the first page is shown")
        until(lambda: self.ff.js("""
            const box = document.querySelector('.tabulator-tableholder');
            box.scrollTop = box.scrollHeight;
            return arguments[0]""", 200 in asked), "the third page is asked for")
        self.assertEqual(asked[:3], [0, 100, 200])

    # ---- dialog ----

    def test_dialog_escape_and_its_own_shortcuts(self):
        self.show([
            {"type": "button", "id": "open", "text": "Open", "on_click": "open", "shortcut": "Ctrl+S"},
            {"type": "dialog", "id": "dlg", "title": "D", "open": "{dlg}", "on_close": "closed", "children": [
                {"type": "button", "id": "save", "text": "Save", "on_click": "save", "shortcut": "Ctrl+S"}]},
        ], {"dlg": False}, lambda app: app.on("open")(lambda data: (self.events.append(("open", data)), app.set("dlg", True))))
        self.ff.press("Ctrl+S")
        self.expect(("open", {}))
        self.ff.find(uk("save"))
        self.ff.press("Ctrl+S")
        self.expect(("save", {}))
        self.ff.press("Escape")
        self.expect(("closed", {}))
        self.state("dlg", False)

    # ---- repeat ----

    def test_nested_repeat_inputs_and_indexes(self):
        self.show([{"type": "repeat", "items": "{houses}", "children": [{"type": "column", "children": [
            {"type": "repeat", "items": "{.rooms}", "children": [{"type": "row", "children": [
                {"type": "input", "id": "room", "value": "{.name}"},
                {"type": "button", "id": "del", "text": "x", "on_click": "del"}]}]}]}]}],
            {"houses": [{"rooms": [{"name": "a"}]}, {"rooms": [{"name": "b"}, {"name": "c"}]}]})
        self.ff.js("document.querySelectorAll('[data-uk=room]')[2].id = 'third'; "
                   "document.querySelectorAll('[data-uk=del]')[2].id = 'third-del'")
        self.ff.click("#third wa-input")
        self.ff.type("!")
        self.ff.click("#third-del")
        self.expect(("del", {"index": 1, "indexes": [1, 1]}))
        name = self.app.get("houses.1.rooms.1.name")
        self.assertEqual(sorted(name), ["!", "c"])  # the click puts the cursor before or after the c
        self.assertEqual(self.app.get("houses.0.rooms.0.name"), "a")

    # ---- connection ----

    def test_lost_connection_is_shown_and_recovers(self):
        text = [{"type": "text", "id": "x", "text": "{x}"}]
        self.show(text, {"x": "one"})
        old = self.app
        old._server.shutdown()  # gone without a goodbye, as after a crash
        old._server.server_close()
        for conn in list(old._conns):
            conn.wfile._sock.shutdown(socket.SHUT_RDWR)
        until(lambda: self.ff.visible("#overlay"), "the overlay appears")
        old._server = None
        doc = {"uikit": 1, "root": {"type": "window", "title": "t", "children": text}}
        new = App(ROOT / "tests" / "clicks.ui.json", doc=doc, state={"x": "two"}, port=old.port)
        new.token = old.token
        new.start()
        self.addCleanup(new.close)
        until(lambda: self.ff.text(uk("x")) == "two", "the window is built again")
        self.assertFalse(self.ff.visible("#overlay"))


if __name__ == "__main__":
    unittest.main()
