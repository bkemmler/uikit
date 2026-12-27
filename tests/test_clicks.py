"""Operates the web renderer like a user: real mouse and keyboard in a headless Firefox, checked
against the application's state and the events it receives. Skipped without Firefox.
Run: python3 -m unittest discover -s tests -p 'test_clicks.py'"""
import copy
import json
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tests")]

from marionette import FIREFOX, Marionette, until  # noqa: E402
from test_app import Client  # noqa: E402
from uikit import App  # noqa: E402

PDFTOTEXT = shutil.which("pdftotext")


def uk(id, inner=""):
    return f'[data-uk="{id}"] {inner}'.strip()


def cell(row, field, table="t"):
    """The cell of the row at this position (0 = first)."""
    return uk(table, f'.tabulator-row:nth-child({row + 1}) .tabulator-cell[tabulator-field="{field}"]')


@unittest.skipUnless(sys.platform == "linux", "click tests press the keys of Linux: Ctrl+A and Home do something else on macOS")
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

    def show(self, children, state=None, setup=None, mode="light", **window):
        """Starts an App with these elements and opens it; self.events collects (name, data)."""
        self.doc = {"uikit": 1, "root": {"type": "window", "title": "t", "children": children, **window}}
        self.app = app = App(ROOT / "tests" / "clicks.ui.json", doc=self.doc, state=state or {}, lang="en", mode=mode)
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

    # ---- fields by region (R14.53) ----

    def field(self, id):
        return self.ff.js("return document.querySelector(arguments[0]).value ?? ''", uk(id, "wa-input"))

    def enter(self, id, text):
        """Replaces the text of a field and leaves it."""
        self.ff.click(uk(id, "wa-input"))
        self.ff.press("Ctrl+A")
        self.ff.press("Delete")
        self.ff.type(text)
        self.ff.press("Tab")

    def fields(self, state, region="de-DE", **more):
        self.show([
            *({"type": "input", "id": k, "label": k, "kind": k, "value": f"{{{k}}}", "on_change": k, **more} for k in ("date", "time", "datetime", "number")),
            {"type": "button", "id": "go", "text": "Go", "on_click": "go", "validate": True}],
            {"date": "", "time": "", "datetime": "", "number": None, **state}, setup=lambda app: app.set_region(region))

    def test_fields_show_the_region_and_store_the_neutral_value(self):
        self.fields({"date": "2026-12-26", "time": "14:05:30", "datetime": "2026-12-26T14:05", "number": 65535.5})
        until(lambda: [self.field(k) for k in ("date", "time", "datetime", "number")]
              == ["26.12.2026", "14:05", "26.12.2026 14:05", "65535,5"], "the region")
        self.ff.click(uk("time", "wa-input"))
        self.ff.press("Tab")
        self.ff.click(uk("go"))
        self.expect(("go", {}))  # nothing was typed: the seconds are still there
        self.assertEqual(self.app.get("time"), "14:05:30")
        for id, text, value, shown in (("date", "1.2.26", "2026-02-01", "01.02.2026"), ("date", "2026-03-04", "2026-03-04", "04.03.2026"),
                                       ("time", "8:15", "08:15", "08:15"), ("datetime", "1.2.2026 8:15", "2026-02-01T08:15", "01.02.2026 08:15"),
                                       ("number", "1.234,50", 1234.5, "1234,5"), ("number", "-3", -3, "-3")):
            self.enter(id, text)
            self.expect((id, {"value": value}))
            self.assertEqual((self.app.get(id), self.field(id)), (value, shown))
        self.app.set("date", "2027-01-02")
        until(lambda: self.field("date") == "02.01.2027", "the application changes it")
        self.app.set_region("en-US")
        until(lambda: self.field("datetime") == "02/01/2026 8:15 AM" and self.field("date") == "01/02/2027", "another region")

    def test_fields_refuse_what_they_do_not_understand(self):
        self.fields({"number": 7})
        self.assertEqual(self.ff.js("return document.querySelector(arguments[0]).placeholder", uk("datetime", "wa-input")), "DD.MM.YYYY HH:MM")
        for id, text, hint in (("date", "12/26/2026", "DD.MM.YYYY"), ("time", "25:00", "HH:MM"), ("number", "1234.5", "1234,5")):
            self.enter(id, text)
            until(lambda: self.ff.text(uk(id, ".uk-error")) == f"Invalid value ({hint})", f"the hint at {id}")
            self.assertEqual(self.field(id), text)  # stays for correcting
        # R14.56: also from the two fields that were empty before, and never with the text
        self.expect(("date", {"value": "", "invalid": True}), ("time", {"value": "", "invalid": True}), ("number", {"value": None, "invalid": True}))
        self.enter("number", "1234.5")  # the same text again
        self.ff.click(uk("go"))
        self.enter("number", "1234.6")
        self.expect(("number", {"value": None, "invalid": True}))
        self.enter("date", "26.12.2026")
        self.enter("time", "")
        self.enter("number", "1")
        self.expect(("date", {"value": "2026-12-26"}), ("time", {"value": ""}), ("number", {"value": 1}))
        until(lambda: not self.ff.visible(uk("time", ".uk-error")), "an empty field is fine")
        self.ff.click(uk("go"))
        self.expect(("go", {}))

    def test_reset_empties_a_field_with_a_refused_text(self):
        self.fields({})
        for id, text in (("date", "soon"), ("number", "12 kg")):
            for _ in range(2):  # after the reset the same text counts as a new one
                self.enter(id, text)
                until(lambda: self.ff.visible(uk(id, ".uk-error")), "refused")
                self.expect((id, {"value": self.app.get(id), "invalid": True}))
                self.app.set("other", 1)
                self.app.set(id, self.app.get(id))  # the state held nothing before, too
                until(lambda: self.field(id) == "", "the field is empty")
                self.assertFalse(self.ff.visible(uk(id, ".uk-error")))
        self.ff.click(uk("go"))
        self.expect(("go", {}))

    def test_live_fields_wait_for_the_whole_text(self):
        self.fields({}, live=True)
        self.ff.click(uk("date", "wa-input"))
        for part in ("26.12.20", "26"):
            self.ff.type(part)
            time.sleep(0.4)
        self.expect(("date", {"value": "2026-12-26"}))  # and not 2020 before
        self.assertFalse(self.ff.visible(uk("date", ".uk-error")))

    def test_calendar_of_the_browser(self):
        self.fields({"date": "2026-12-26", "datetime": "2026-12-26T14:05"})
        choose = ("const c = [...d.querySelectorAll('.days-view td, .days-view div')].find((e) => e.textContent.trim() === '15');"
                  "for (const t of ['mousedown', 'mouseup', 'click']) c.dispatchEvent(new d.defaultView.MouseEvent(t, { bubbles: true, view: d.defaultView }));")
        self.ff.click(uk("date", ".uk-calendar button"))
        until(self.ff.calendar, "the calendar is open")
        self.assertEqual(self.ff.calendar("return d.querySelector('.days-view .selection').textContent"), "26")
        self.ff.press("Escape")
        until(lambda: not self.ff.calendar(), "Escape closes it")
        self.assertTrue(self.ff.js("return document.activeElement.matches('.uk-calendar button')"))
        self.ff.press("Enter")  # by keyboard, and it does not submit the form
        until(self.ff.calendar, "open again")
        self.ff.calendar(choose)
        self.expect(("date", {"value": "2026-12-15"}))
        self.assertEqual(self.field("date"), "15.12.2026")
        self.assertTrue(self.ff.js("return document.activeElement === document.querySelector(arguments[0])", uk("date", "wa-input")))
        self.ff.click(uk("datetime", ".uk-calendar button"))
        until(self.ff.calendar, "the calendar is open")
        self.ff.calendar("const w = d.defaultView; for (const key of ['ArrowLeft', 'Enter']) "
                         "d.activeElement.dispatchEvent(new w.KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));")
        self.expect(("datetime", {"value": "2026-12-25T14:05"}))  # the time stays
        self.app.set("datetime", "")
        until(lambda: self.field("datetime") == "", "empty")
        self.ff.click(uk("datetime", ".uk-calendar button"))
        until(self.ff.calendar, "the calendar is open")
        self.ff.calendar(choose)
        until(lambda: self.field("datetime").startswith("15."), "the day is there")
        self.ff.type("9:30")  # without a time before, it is typed
        self.ff.press("Tab")
        until(lambda: self.app.get("datetime").endswith("-15T09:30"), "day and time")
        self.app.set("datetime", "")
        until(lambda: self.field("datetime") == "", "empty")
        self.ff.click(uk("datetime", ".uk-calendar button"))
        until(self.ff.calendar, "the calendar is open")
        self.ff.calendar(choose)
        until(lambda: self.field("datetime").startswith("15."), "the day is there")
        self.ff.press("Tab")
        until(lambda: self.ff.visible(uk("datetime", ".uk-error")), "a day without its time is not enough")

    def test_day_counts_when_the_calendar_closes(self):
        """Some browsers send every day the arrow keys pass."""
        self.fields({"date": "2026-12-26"})
        self.ff.js("const d = document.querySelector(arguments[0]); d.matches = () => window.open_;"
                   "window.pass = (v) => { d.value = v; d.dispatchEvent(new Event('input', { bubbles: true })); };"
                   "window.open_ = true; pass('2027-01-02'); pass('2027-01-09');", uk("date", ".uk-calendar input"))
        time.sleep(0.3)
        self.expect()
        self.assertEqual(self.field("date"), "26.12.2026")
        self.ff.js("window.open_ = false")
        self.expect(("date", {"value": "2027-01-09"}))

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

    def test_multiline_input_submits(self):
        """R14.32"""
        self.show([
            {"type": "input", "id": "note", "label": "Note", "kind": "multiline", "value": "{note}", "required": True,
             "on_submit": "send", "enter_submits": "{chat}"},
            {"type": "input", "id": "plain", "label": "Plain", "kind": "multiline", "value": "{plain}"},
            {"type": "button", "id": "go", "text": "Go", "on_click": "go", "default": True, "shortcut": "Ctrl+Enter"},
        ], {"note": "", "plain": "", "chat": False})
        self.app.on("send")(lambda data: self.events.append(("send", self.app.get("note"))))
        self.ff.click(uk("note", "wa-textarea"))
        self.ff.press("Ctrl+Enter")
        until(lambda: self.ff.visible(uk("note", ".uk-error")), "an empty required field sends nothing")
        self.ff.type("a")
        self.ff.press("Enter")
        self.ff.type("b")
        self.ff.press("Ctrl+Enter")
        self.expect(("send", "a\nb"))  # the field, not the button with the same shortcut
        self.app.set("chat", True)
        self.ff.press("Shift+Enter")
        self.ff.type("c")
        self.ff.press("Enter")
        self.expect(("send", "a\nb\nc"))
        self.ff.click(uk("plain", "wa-textarea"))
        self.ff.type("x")
        self.ff.press("Enter")
        self.ff.type("y")
        self.ff.press("Ctrl+Enter")
        self.expect(("go", {}))  # without on_submit the shortcut works as before
        self.ff.click(uk("note", "wa-textarea"))
        self.state("plain", "x\ny")

    def test_single_keys_rest_while_the_user_types(self):
        """R14.34"""
        self.show([
            {"type": "input", "id": "name", "label": "Name", "value": "{name}"},
            {"type": "select", "id": "size", "value": "{size}", "options": [{"value": "n", "label": "N"}, {"value": "o", "label": "O"}]},
            {"type": "checkbox", "id": "ok", "label": "OK", "value": "{ok}"},
            {"type": "button", "id": "go", "text": "Go", "on_click": "go"},
            {"type": "dialog", "id": "dlg", "title": "D", "open": "{dlg}", "on_close": "closed", "keys": [{"key": "7", "on_key": "seven"}],
             "children": [{"type": "text", "text": "x"}]},
        ], {"name": "", "size": "n", "ok": False, "on": True, "dlg": False},
            keys=[{"key": "N", "on_key": "new", "enabled": "{on}"}, {"key": "/", "on_key": "search"}])
        self.ff.click(uk("ok"))  # a checkbox takes no text
        self.ff.press("N")
        self.expect(("new", {}))
        self.ff.press("/")
        self.expect(("search", {}))
        self.ff.js("document.body.dispatchEvent(new KeyboardEvent('keydown', "  # German keyboard; Marionette types US
                   "{ key: '/', code: 'Digit7', shiftKey: true, bubbles: true, composed: true }))")
        self.expect(("search", {}))
        self.ff.press("Shift+N")  # another key
        self.ff.click(uk("name", "wa-input"))
        self.ff.type("n/")
        self.ff.click(uk("size"))
        self.state("name", "n/")
        for _ in "ab":  # first with the list open, then closed: there a letter opens it again
            self.ff.press("N")
            self.ff.press("Escape")
            until(lambda: not self.ff.visible("wa-option"), "the list is closed")
        self.ff.click(uk("go"))
        self.expect(("go", {}))  # nothing from the field or the select
        self.app.set("on", False)
        self.app.set("dlg", True)
        self.ff.find("wa-dialog")
        self.ff.press("N")
        self.ff.press("7")
        self.expect(("seven", {}))

    def test_icon_is_a_real_picture_for_the_browser(self):
        """R14.33"""
        doc = {"uikit": 1, "root": {"type": "window", "title": "t", "children": [{"type": "text", "text": "x"}]}}
        self.app = app = App(ROOT / "tests" / "clicks.ui.json", doc=doc, icon=ROOT / "catalog" / "icon.png")
        app.start()
        self.addCleanup(app.close)
        self.ff.open(app)
        size = self.ff.js("""
            const img = new Image();
            img.src = document.querySelector('link[rel=icon]').href;
            return img.decode().then(() => img.naturalWidth);""")
        self.assertEqual(size, 512)

    def press_then(self, css, meanwhile):
        """Mouse button down on css, meanwhile(), button up at the same place."""
        def act(*actions):
            self.ff.call("WebDriver:PerformActions", {"actions": [
                {"type": "pointer", "id": "mouse", "parameters": {"pointerType": "mouse"}, "actions": list(actions)}]})
        act({"type": "pointerMove", "x": 0, "y": 0, "origin": self.ff.find(css)}, {"type": "pointerDown", "button": 0})
        meanwhile()
        act({"type": "pointerUp", "button": 0})
        self.ff.call("WebDriver:ReleaseActions", {})

    def test_click_arrives_though_the_window_changes_while_the_button_is_down(self):
        self.show([
            {"type": "input", "id": "name", "label": "Name", "value": "{name}", "on_change": "name"},
            {"type": "text", "id": "own", "text": "own\nstate", "style": "heading", "visible": "{name}"},
            {"type": "column", "id": "more", "visible": "{more}", "children": [{"type": "input", "id": "new", "value": "{new}"}]},
            {"type": "repeat", "items": "{list}", "children": [{"type": "text", "text": "{.t}", "style": "heading"}]},
            {"type": "button", "id": "go", "text": "Go", "on_click": "go"},
        ], {"name": "", "more": False, "new": "", "list": []})

        @self.app.on("name")
        def name(data):
            self.app.set("more", True)
            self.app.set("list", [{"t": "a"}, {"t": "b"}])
            self.app.focus("new")

        def meanwhile():
            self.state("more", True)
            time.sleep(0.3)  # the page has the changes by now and must not show them
            self.assertFalse(self.ff.visible(uk("more")))

        self.ff.click(uk("name", "wa-input"))
        self.ff.type("Ada")
        self.press_then(uk("go"), meanwhile)
        self.expect(("go", {}))
        for shown in ("own", "more"):
            until(lambda: self.ff.visible(uk(shown)), f"{shown} appears after the click")
        self.assertIn("ab", self.ff.text("#app"))
        until(lambda: self.ff.js("return document.activeElement?.closest('[data-uk]')?.dataset.uk") == "new", "the focus")

    # ---- table ----

    TABLE ={"type": "table", "id": "t", "grow": 1, "rows": "{rows}", "selected": "{sel}", "on_select": "select",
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

    # ---- keyboard and screen reader (R14.21 ff) ----

    def said(self, text, region="#say"):
        until(lambda: self.ff.text(region) == text, f"{text!r} is read out, got {self.ff.text(region)!r}")

    def focused(self):
        """Text of the element with the focus."""
        return self.ff.js("return document.activeElement.textContent")

    def test_table_reads_the_row_and_sorts_by_keyboard(self):
        columns = [{"key": "name", "title": "Name", "sortable": True}, {"key": "gone", "title": "Gone", "visible": "{all}"},
                   {"key": "state", "title": "State", "badges": {"up": "success"}},
                   {"key": "ok", "title": "Checked", "edit": "checkbox"}]
        self.show([{**self.TABLE, "label": "People", "on_edit": "edit", "columns": columns}], {"all": False, "sel": None, "rows": [
            {"id": 1, "name": "Müller", "gone": "x", "state": "up", "ok": True}, {"id": 2, "name": "<b>Bern</b>", "ok": False}]})
        self.assertEqual(self.ff.js("const t = document.querySelector('.uk-table'); return [t.role, t.ariaLabel]"), ["grid", "People"])
        self.ff.js("document.querySelector('.uk-table').focus()")
        self.ff.press("ArrowDown")
        self.said("Müller, up, Checked")
        self.ff.press("ArrowDown")
        self.said("<b>Bern</b>")
        self.expect(("select", {"row_key": 1}), ("select", {"row_key": 2}))
        self.ff.press("Tab")
        self.assertEqual(self.ff.js("return document.activeElement.getAttribute('tabulator-field')"), "name")
        self.ff.press("Enter")
        self.expect(("sort", {"key": "name", "dir": "asc"}))

    def test_tree_rows_open_and_close_with_the_arrows(self):
        self.show([{**self.TABLE, "tree": True}], {"sel": 1, "rows": [
            {"id": 1, "name": "top", "n": 1, "children": [{"id": 2, "name": "child", "n": 2}]}]})
        until(lambda: self.ff.visible(uk("t", ".uk-selected")), "the row")
        self.ff.js("document.querySelector('.uk-table').focus()")
        self.ff.press("ArrowRight")
        self.said("expanded")
        self.ff.press("ArrowDown")
        self.said("child, 2")
        self.expect(("select", {"row_key": 2}))
        self.ff.press("ArrowUp")
        self.expect(("select", {"row_key": 1}))
        self.ff.press("ArrowLeft")
        self.said("collapsed")
        self.assertEqual(len(self.ff.texts(uk("t", ".tabulator-row"))), 1)

    MENU = [{"text": "Ping", "on_click": "ping"}, {"text": "Off", "on_click": "off", "enabled": "{no}"},
            {"text": "More", "items": [{"text": "Trace", "on_click": "trace"}]}]

    def test_context_menu_by_keyboard(self):
        self.show([{**self.TABLE, "context_menu": self.MENU}], {"rows": self.ROWS, "sel": 2, "no": False})
        until(lambda: self.ff.visible(uk("t", ".uk-selected")), "the row")
        self.ff.js("document.querySelector('.uk-table').focus()")
        self.ff.press("Shift+F10")
        until(lambda: self.focused() == "Ping", "the focus is in the menu")
        self.ff.press("ArrowDown")
        self.ff.press("Enter")  # disabled: nothing happens
        self.assertEqual(self.focused(), "Off")
        self.ff.press("ArrowDown")
        self.ff.press("ArrowRight")
        until(lambda: self.focused() == "Trace", "the focus is in the submenu")
        self.ff.press("ArrowLeft")
        self.assertEqual((self.focused(), len(self.ff.texts(".tabulator-menu"))), ("More", 1))
        self.ff.press("Escape")
        in_table = "return document.activeElement.classList.contains('uk-table')"
        until(lambda: self.ff.js(in_table), "the focus is back in the table")
        self.assertEqual(self.ff.texts(".tabulator-menu"), [])
        self.assertEqual(self.events, [])
        time.sleep(0.15)  # Tabulator opens no second menu within 100 ms
        self.ff.press("Shift+F10")
        until(lambda: self.focused() == "Ping", "the focus is in the menu")
        self.ff.press("ArrowUp")
        self.ff.press("Enter")
        until(lambda: self.focused() == "Trace", "the focus is in the submenu")
        self.ff.press("Enter")
        self.expect(("trace", {"row_key": 2}))
        until(lambda: self.ff.js(in_table), "the focus is back in the table")

    def test_table_in_a_dialog_has_its_menu_and_voice_there(self):
        table = {k: v for k, v in self.TABLE.items() if k != "grow"}
        self.show([{"type": "dialog", "id": "d", "title": "D", "open": "{open}", "children": [table]}],
                  {"rows": self.ROWS, "sel": None, "open": True})
        self.ff.click(cell(0, "name"), button=2)
        self.ff.click(".tabulator-menu-item")
        self.expect(("select", {"row_key": 1}), ("ping", {"row_key": 1}))
        self.ff.js("document.querySelector('.uk-table').focus()")
        self.ff.press("ArrowDown")
        self.said("row 2, 2", "wa-dialog > .uk-say")
        self.ff.press("Shift+F10")
        until(lambda: self.focused() == "Ping", "the focus is in the menu")
        self.ff.press("Escape")
        until(lambda: not self.ff.visible(".tabulator-menu"), "the menu is closed")
        self.assertTrue(self.app.get("open"))  # Escape closed only the menu

    def test_errors_and_suggestions_belong_to_the_field(self):
        self.show([
            {"type": "input", "id": "name", "label": "Name", "value": "{name}", "suggestions": "{names}"},
            {"type": "input", "id": "city", "label": "City", "value": "{city}", "required": True, "message": "missing"},
            {"type": "button", "id": "go", "text": "Go", "on_click": "go", "validate": True},
            {"type": "select", "id": "size", "label": "Size", "value": "{size}", "error": "{bad}",
             "options": [{"value": "s", "label": "Small"}]},
        ], {"name": "x", "city": "", "names": ["Ada", "Adam"], "size": "s", "bad": "too small"})
        # no shadowRoot yet: the browser has not built the element
        field = "const f = document.querySelector('%s').shadowRoot?.querySelector('[role=combobox]'); "
        name, size = field % uk("name", "wa-input"), field % uk("size", "wa-select")
        said = "return f && [f.ariaInvalid, (f.ariaDescribedByElements ?? []).map((n) => n.textContent)]"
        until(lambda: self.ff.js(size + said) == ["true", ["too small"]], "the select's error")
        self.app.set("bad", "")
        until(lambda: self.ff.js(size + said) == ["false", []], "no error")
        self.ff.click(uk("name", "wa-input"))
        self.ff.press("Ctrl+A")
        self.ff.type("Ad")
        self.ff.press("ArrowDown")
        self.ff.press("ArrowDown")
        self.assertEqual(self.ff.js(name + "return [f.ariaExpanded, f.ariaActiveDescendantElement.textContent, "
                                           "f.ariaControlsElements[0].ariaLabel]"), ["true", "Adam", "Name"])
        self.ff.press("Escape")
        self.assertEqual(self.ff.js(name + "return [f.ariaExpanded, f.ariaActiveDescendantElement]"), ["false", None])
        self.ff.click(uk("go"))
        city = "const f = document.querySelector('%s').shadowRoot.querySelector('input'); " % uk("city", "wa-input")
        until(lambda: self.ff.js(city + said) == ["true", ["missing"]], "the input's error")

    def test_chart_has_its_numbers_as_a_table(self):
        self.show([{"type": "chart", "id": "c", "kind": "line", "label": "Load", "data": "{d}", "x": "t",
                    "y": [{"key": "v", "label": "CPU"}], "y_labels": {"0": "idle", "1": "busy"}}],
                  {"d": [{"t": "10:00", "v": 0}, {"t": "<i>", "v": 1}, {"t": "10:02", "v": None}]})
        self.assertEqual(self.ff.js("return document.querySelector('canvas').ariaLabel"), "Load")
        rows = "return [...document.querySelectorAll('.uk-chart tr')].map((r) => [...r.cells].map((c) => c.textContent))"
        self.assertEqual(self.ff.js(rows), [["", "CPU"], ["10:00", "idle"], ["<i>", "busy"], ["10:02", ""]])
        self.app.set("d", [{"t": str(i), "v": i} for i in range(50)])
        until(lambda: len(self.ff.js(rows)) == 51, "the table follows the data")
        self.assertLessEqual(*self.ff.js("const c = document.querySelector('.uk-chart'); return [c.scrollHeight, c.clientHeight]"))
        self.app.set("d", [])
        until(lambda: len(self.ff.js(rows)) == 1, "the table is empty again")

    def test_chart_follows_the_region(self):
        """R14.55"""
        self.show([{"type": "chart", "id": "c", "kind": "line", "label": "Load", "data": "{d}", "x": "t", "x_format": "date",
                    "y": [{"key": "v", "label": "A"}, {"key": "w", "label": "B", "format": "number:2"}]},
                   {"type": "chart", "id": "s", "kind": "line", "label": "State", "data": "{d}", "x": "t",
                    "y": [{"key": "w", "label": "Up", "format": "number:1"}], "y_labels": {"0": "down"}},
                   {"type": "chart", "id": "f", "kind": "bar", "label": "Fixed", "data": "{d}", "x": "t",
                    "y": [{"key": "v", "label": "A", "format": "number:2"}]}],
                  {"d": [{"t": "2026-12-26", "v": 1234.5, "w": 0}, {"t": "2026-12-27", "v": 0.1234567, "w": 1.005}]},
                  setup=lambda app: app.set_region("de-DE"))
        rows = "return [...document.querySelectorAll('%s tr')].map((r) => [...r.cells].map((c) => c.textContent))"
        self.assertEqual(self.ff.js(rows % uk("c")), [["", "A", "B"], ["26.12.2026", "1.234,5", "0,00"], ["27.12.2026", "0,1234567", "1,01"]])
        self.assertEqual(self.ff.js(rows % uk("s")), [["", "Up"], ["2026-12-26", "down"], ["2026-12-27", "1,0"]])
        chart = "const c = Chart.getChart(document.querySelector('%s canvas')); "
        def ticks(id, axis):
            return self.ff.js(chart % uk(id) + "return c.scales[arguments[0]].ticks.map((t) => t.label)", axis)
        until(lambda: ticks("c", "x") == ["26.12.2026", "27.12.2026"], "dates at the axis")
        self.assertIn("1.000", ticks("c", "y"))
        self.assertIn("1.000,00", ticks("f", "y"))
        self.assertEqual(ticks("s", "y"), ["down"])
        tip = (chart + "c.tooltip.setActiveElements([0, 1].slice(0, c.data.datasets.length).map((datasetIndex) => ({ datasetIndex, index: arguments[0] })), { x: 1, y: 1 });"
               "return c.tooltip.body.map((b) => b.lines[0])")
        self.assertEqual(self.ff.js(tip % uk("c"), 1), ["A: 0,123", "B: 1,01"])
        self.assertEqual(self.ff.js(tip % uk("s"), 0), ["Up: down"])
        self.app.set("d", [{"t": "2026-12-26", "v": 0, "w": 0}, {"t": "2026-12-27", "v": 1, "w": 1}])
        until(lambda: "0,1" in ticks("c", "y") and "1,0" in ticks("c", "y"), f"small steps, all with one decimal place: {ticks('c', 'y')}")
        self.app.set_region("en-US")
        until(lambda: ticks("c", "x") == ["12/26/2026", "12/27/2026"], "another region")

    def test_split_pane_is_reached_by_keyboard_only_while_it_scrolls(self):
        self.show([{"type": "split", "id": "s", "grow": 1, "children": [
            {"type": "text", "text": "a"}, {"type": "repeat", "items": "{l}", "children": [{"type": "text", "text": "x"}]}]}],
                  {"l": [{}] * 100})
        reached = "return [...document.querySelectorAll('.uk-pane')].map((p) => p.tabIndex)"
        until(lambda: self.ff.js(reached) == [-1, 0], "the long side is reached")
        self.app.set("l", [{}])
        until(lambda: self.ff.js(reached) == [-1, -1], "nothing scrolls any more")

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

    def test_selection_mark_follows_a_scrolled_table(self):
        self.show([self.TABLE], {"rows": [{"id": i, "name": f"row {i}", "n": i} for i in range(300)], "sel": None})
        self.ff.click(cell(0, "name"))
        self.expect(("select", {"row_key": 0}))
        scroll = "document.querySelector('.tabulator-tableholder').scrollTop = arguments[0]"
        for top in (900, 5000):
            self.ff.js(scroll, top)
            self.app.set("sel", 100 if top == 900 else 200)
            until(lambda: self.ff.text(uk("t", ".uk-selected [tabulator-field=n]")) == str(self.app.get("sel")), "marked")
        self.ff.js(scroll, 0)
        until(lambda: self.ff.text(cell(0, "name")) == "row 0", "back at the top")
        self.assertEqual(self.ff.texts(uk("t", ".uk-selected")), [])
        self.app.set("sel", 0)
        self.ff.js(scroll, 900)
        self.app.set("sel", 100)  # drawn before, and out of sight at this moment
        until(lambda: self.ff.text(uk("t", ".uk-selected [tabulator-field=n]")) == "100", "marked again")

    # ---- only changed rows are drawn again (R14.38) ----

    def test_changed_rows_are_drawn_again_and_the_others_stay(self):
        columns = [*self.COLS, {"key": "on", "title": "On", "edit": "checkbox"}, {"key": "tag", "title": "Tag", "badges": {"x": "success"}}]
        rows = [{"id": i, "name": f"row {i}", "n": i, "on": False, "tag": "x"} for i in range(5)]
        self.show([{**self.TABLE, "columns": columns, "on_edit": "edit"}], {"rows": rows, "sel": 1})
        until(lambda: self.ff.text(cell(4, "name")) == "row 4", "the rows")
        # a mark on every cell: it is gone where the cell was drawn again
        self.ff.js("document.querySelectorAll('.tabulator-row .tabulator-cell').forEach((c) => c.append(document.createElement('s')))")
        marks = "return [...document.querySelectorAll('.tabulator-row')].map((r) => r.querySelectorAll('s').length)"
        self.assertEqual(self.ff.js(marks), [4] * 5)
        changed = [dict(r) for r in rows]
        changed[1].update(name="new", on=True, tag=["x", "y"])
        del changed[1]["n"]
        self.app.set("rows", changed)
        until(lambda: self.ff.text(cell(1, "name")) == "new", "the new value")
        self.assertEqual(self.ff.js(marks), [4, 0, 4, 4, 4])
        self.assertEqual(self.ff.text(cell(1, "n")).strip(), "")  # the field is gone from the row
        self.assertTrue(self.ff.js("return document.querySelector(arguments[0]).checked", cell(1, "on") + " input"))
        self.assertEqual(self.ff.texts(cell(1, "tag") + " .uk-badge"), ["x", "y"])
        self.assertEqual(self.ff.texts(uk("t", ".uk-selected [tabulator-field=name]")), ["new"])
        # other rows or another order: the whole list
        self.app.set("rows", [rows[3], rows[0]])
        self.names("row 3", "row 0")
        self.app.set("rows", rows[:3])
        self.names("row 0", "row 1", "row 2")
        self.expect()

    def test_rows_changed_in_a_hidden_tab_are_shown_afterwards(self):
        self.show([{"type": "tabs", "grow": 1, "children": [
            {"type": "tab", "title": "A", "children": [self.TABLE]},
            {"type": "tab", "title": "B", "children": [{"type": "text", "text": "b"}]}]}],
                  {"rows": self.ROWS, "sel": None})
        self.names(*[r["name"] for r in self.ROWS])
        self.ff.click("wa-tab:nth-of-type(2)")
        until(lambda: not self.ff.js("return document.querySelector('.uk-table').offsetWidth"), "the table is hidden")
        self.app.set("rows", [{**r, "name": r["name"] + "!"} for r in self.ROWS])
        time.sleep(0.3)
        self.ff.click("wa-tab:nth-of-type(1)")
        self.names(*[r["name"] + "!" for r in self.ROWS])

    # ---- remembered view (R14.15) ----

    COLS = [{"key": "name", "title": "Name", "sortable": True, "width": 150}, {"key": "n", "title": "N", "sortable": True}]
    VIEWED = {**TABLE, "columns": COLS, "view": "{me.view.t}"}

    def drag(self, script, dx, dy=0):
        """Drags the middle of the element that this JavaScript expression finds."""
        x, y = self.ff.js(f"const r = ({script}).getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]")
        def move(x, y):
            return {"type": "pointerMove", "duration": 50, "x": round(x), "y": round(y)}
        self.ff.call("WebDriver:PerformActions", {"actions": [
            {"type": "pointer", "id": "mouse", "parameters": {"pointerType": "mouse"}, "actions": [
                move(x, y), {"type": "pointerDown", "button": 0}, move(x + dx / 2, y + dy / 2), move(x + dx, y + dy),
                {"type": "pointerUp", "button": 0}]}]})
        self.ff.call("WebDriver:ReleaseActions", {})

    def width(self, field, expected, within=1):
        css = uk("t", f'.tabulator-col[tabulator-field="{field}"]')
        def ok():
            got = self.ff.js("return document.querySelector(arguments[0])?.offsetWidth ?? 0", css)
            return abs(got - expected) <= within
        until(ok, f"column {field} is {expected} wide")

    def arrow(self, field, expected):
        css = uk("t", f'.tabulator-col[tabulator-field="{field}"]')
        until(lambda: self.ff.js("return document.querySelector(arguments[0])?.getAttribute('aria-sort')", css) == expected,
              f"{field} is sorted {expected}")

    def test_view_of_a_table_is_kept_shown_and_reset(self):
        self.show([self.VIEWED], {"rows": self.ROWS, "sel": None, "me": {"view": {}}})
        self.width("name", 150)
        handle = "document.querySelectorAll('.tabulator-headers .tabulator-col-resize-handle')[{}]"
        self.drag(handle.format(0), 60)
        self.state("me.view", {"t": {"widths": {"name": 210}}})
        self.width("name", 210)
        self.drag(handle.format(1), -80)  # no width in the template: it gets a fixed one
        until(lambda: "n" in self.app.get("me.view.t.widths"), "the width of n")
        self.width("n", self.app.get("me.view.t.widths.n"))
        self.expect()  # dragging does not sort
        self.ff.click(uk("t", '.tabulator-col[tabulator-field="name"] .tabulator-col-title'))
        self.expect(("sort", {"key": "name", "dir": "asc"}))
        self.assertEqual(self.app.get("me.view.t.sort"), {"key": "name", "dir": "asc"})

        n_width = self.app.get("me.view.t.widths.n")
        self.app.set_mode("dark")  # builds the window again
        until(lambda: self.ff.js("return document.documentElement.classList.contains('wa-dark')"), "dark")
        self.width("name", 210)
        self.width("n", n_width)
        self.arrow("name", "ascending")
        self.expect(("sort", {"key": "name", "dir": "asc"}))  # once, so the application sorts its rows

        # another window or the application: shown at once, without an event
        self.app.set("me.view.t", {"widths": {"name": 100}, "sort": {"key": "n", "dir": "desc"}})
        self.width("name", 100)
        self.arrow("n", "descending")
        self.arrow("name", "none")
        self.app.set("me.view", {})
        self.width("name", 150)
        self.arrow("n", "none")
        self.assertGreater(self.ff.js("return document.querySelector('.tabulator-col[tabulator-field=n]').offsetWidth"),
                           n_width)  # fills the table again
        time.sleep(0.3)
        self.expect()
        self.assertEqual(self.app.get("me.view"), {})

    def test_view_that_does_not_fit_is_ignored(self):
        for view in ("x", 5, [1], {"widths": "x", "sort": "y"}, {"widths": {"name": "9", "gone": 50, "n": -4}, "sort": {"key": "gone", "dir": "asc"}},
                     {"widths": {"name": 1e9}, "sort": {"key": "name", "dir": "up"}}):
            with self.subTest(view=view):
                self.show([self.VIEWED], {"rows": self.ROWS, "sel": None, "me": {"view": {"t": view}}})
                self.width("name", 150)
                self.names(*[r["name"] for r in self.ROWS])
                self.expect()
                self.app.close()

    def test_view_of_a_paged_table_asks_sorted_from_the_start(self):
        asked = []

        def setup(app):
            @app.rows("t")
            def rows(offset, count, sort):
                asked.append((offset, sort))
                return 3, [{"id": i, "name": f"row {i}", "n": i} for i in range(3)]
        table = {k: v for k, v in self.VIEWED.items() if k != "rows"}
        by_name = {"key": "name", "dir": "desc"}
        self.show([{**table, "paged": True}], {"sel": None, "me": {"view": {"t": {"sort": by_name}}}}, setup)
        until(lambda: self.ff.text(cell(0, "name")) == "row 0", "the rows")
        self.assertEqual({json.dumps(s) for _, s in asked}, {json.dumps(by_name)})
        self.app.set("me.view", {})
        until(lambda: asked[-1] == (0, None), "asked again without a sort")

    def test_view_of_a_split(self):
        split = {"type": "split", "id": "s", "grow": 1, "ratio": 0.5, "view": "{me.view.s}",
                 "children": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}
        self.show([split], {"me": {"view": {"s": {"ratio": 0.3}}}})
        def position(value):
            until(lambda: abs(self.ff.js("return document.querySelector('wa-split-panel').position") - value) < 0.2, f"at {value} %")
        position(30)
        divider = "document.querySelector('wa-split-panel').divider"
        width = self.ff.js("return document.querySelector('wa-split-panel').offsetWidth")
        self.drag(divider, width / 5)
        until(lambda: self.app.get("me.view.s.ratio") != 0.3, "the ratio")
        ratio = self.app.get("me.view.s.ratio")
        self.assertAlmostEqual(ratio, 0.5, delta=0.02)
        position(ratio * 100)
        self.ff.js(f"{divider}.focus()")
        self.ff.press("ArrowRight")
        until(lambda: abs(self.app.get("me.view.s.ratio") - ratio - 0.01) < 0.002, "one step with the key")
        self.drag(divider, width * 0.45)  # to 96 %
        self.state("me.view.s", {"ratio": 0.9})
        position(90)
        self.app.set("me.view.s", {"ratio": 7})
        position(50)
        self.assertEqual(self.app.get("me.view.s"), {"ratio": 7})
        self.expect()

    # ---- narrow windows (R14.29) ----

    def resize(self, width):
        self.addCleanup(self.ff.call, "WebDriver:SetWindowRect", {"width": 1200, "height": 900})
        self.ff.call("WebDriver:SetWindowRect", {"width": width, "height": 900})

    def test_narrow_split_view_is_stacked_and_remembers_only_the_wide_ratio(self):
        split = {"type": "split", "id": "s", "grow": 1, "ratio": 0.5, "view": "{me.view.s}",
                 "children": [{"type": "text", "id": "a", "text": "a"}, {"type": "text", "id": "b", "text": "b"}]}
        self.show([split], {"me": {"view": {"s": {"ratio": 0.3}}}})
        look = "const s = document.querySelector('wa-split-panel'); return [s.orientation, Math.round(s.position)]"
        def looks(*expected):
            until(lambda: self.ff.js(look) == list(expected), f"{expected}, got {self.ff.js(look)}")
        tops = "return ['a', 'b'].map((id) => document.querySelector(`[data-uk=${id}]`).getBoundingClientRect().top)"
        looks("horizontal", 30)
        self.resize(500)
        looks("vertical", 50)
        self.assertLess(*self.ff.js(tops))
        divider = "document.querySelector('wa-split-panel').divider"
        self.drag(divider, 0, self.ff.js("return document.querySelector('wa-split-panel').offsetHeight") / 5)
        looks("vertical", 70)
        self.app.set("me.view.s", {"ratio": 0.4})  # another window
        time.sleep(0.3)
        looks("vertical", 70)
        self.assertEqual(self.app.get("me.view.s"), {"ratio": 0.4})
        self.resize(1200)
        looks("horizontal", 40)
        self.assertEqual(*self.ff.js(tops))

    def test_columns_of_a_narrow_table_keep_a_readable_width(self):
        columns = [{"key": k, "title": k} for k in "abcdef"] + [{"key": "g", "title": "g", "width": 50}]
        self.show([{**self.TABLE, "columns": columns}], {"rows": self.ROWS, "sel": None})
        self.resize(500)
        for key in "abcdef":
            self.width(key, 100)
        self.width("g", 50)
        self.assertGreater(*self.ff.js("const h = document.querySelector('.tabulator-tableholder'); return [h.scrollWidth, h.clientWidth]"))

    # ---- free colours (R14.30) ----

    def test_table_badges_take_their_colours_from_the_state(self):
        def setup(app):
            @app.rows("p")
            def rows(offset, count, sort):
                return 2, [{"id": 1, "tag": "work"}, {"id": 2, "tag": ["home", "gone"]}]
        columns = [{"key": "tag", "title": "Tag", "badges": "{colors}"}]
        self.show([{"type": "table", "id": "t", "rows": "{rows}", "columns": columns},
                   {"type": "table", "id": "p", "paged": True, "columns": columns}],
                  {"colors": {"work": "#3366cc", "home": "success", "gone": "url(x)"},
                   "rows": [{"id": 1, "tag": "work"}, {"id": 2, "tag": ["home", "gone"]}]}, setup)
        borders = """return [...document.querySelectorAll(arguments[0])].map((b) => getComputedStyle(b).borderColor)"""
        named = "const v = document.documentElement; return ['success', 'muted'].map((n) => { const d = document.createElement('i'); d.style.color = `var(--uk-${n})`; v.append(d); const c = getComputedStyle(d).color; d.remove(); return c; })"
        success, muted = self.ff.js(named)
        for table in "tp":
            until(lambda: self.ff.js(borders, uk(table, ".uk-badge")) == ["rgb(51, 102, 204)", success, muted], f"colours in {table}")
        self.app.set("colors", {"gone": "#ff0000"})
        for table in "tp":
            until(lambda: self.ff.js(borders, uk(table, ".uk-badge")) == [muted, muted, "rgb(255, 0, 0)"], f"new colours in {table}")

    def test_color_field_writes_only_what_was_picked(self):
        self.show([
            {"type": "input", "id": "c", "label": "Colour", "kind": "color", "value": "{c}", "on_change": "c"},
            {"type": "input", "id": "l", "label": "Live", "kind": "color", "value": "{l}", "live": True, "on_change": "l"},
            {"type": "button", "id": "go", "text": "Go", "on_click": "go", "validate": True},
        ], {"c": None, "l": "#ff8800"})
        shown = "return document.querySelector(arguments[0]).shadowRoot?.querySelector('input').value"
        until(lambda: self.ff.js(shown, uk("l", "wa-input")) == "#ff8800", "the colour of the state")
        self.assertEqual(self.ff.js(shown, uk("c", "wa-input")), "#000000")
        self.ff.click(uk("go"))
        self.expect(("go", {}))
        self.assertIsNone(self.app.get("c"))
        # the picker belongs to the system, so only what it does to the field is played here
        pick = """const field = document.querySelector(arguments[0]).shadowRoot.querySelector('input');
            field.value = arguments[1];
            field.dispatchEvent(new Event('input', { bubbles: true, composed: true }));
            if (arguments[2]) field.dispatchEvent(new Event('change', { bubbles: true }))"""
        self.ff.js(pick, uk("c", "wa-input"), "#3366cc", True)
        self.expect(("c", {"value": "#3366cc"}))
        self.state("c", "#3366cc")
        self.ff.js(pick, uk("l", "wa-input"), "#00ff00", False)
        self.expect(("l", {"value": "#00ff00"}))
        self.app.set("c", "#111111")
        until(lambda: self.ff.js(shown, uk("c", "wa-input")) == "#111111", "the application's colour")

    def test_view_is_back_after_a_restart_of_the_application(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "view.json"
            state = {"x": "one", "rows": self.ROWS, "sel": None}
            self.show([{"type": "text", "id": "x", "text": "{x}"}, self.VIEWED], copy.deepcopy(state), lambda app: app.keep("me.view", file))
            self.drag("document.querySelector('.tabulator-headers .tabulator-col-resize-handle')", 60)
            until(file.exists, "the view is saved")  # shortly after the change, not only at the end
            self.restart({**state, "x": "two"}, setup=lambda app: app.keep("me.view", file))
            self.width("name", 210)

    # ---- filter and CSV file ----

    FIND = {"type": "input", "id": "find", "value": "{find}", "live": True}

    def names(self, *expected, table="t"):
        """The name column shows these cells (only few rows, so all of them are drawn)."""
        css = uk(table, '.tabulator-row .tabulator-cell[tabulator-field="name"]')
        until(lambda: self.ff.texts(css) == list(expected), f"rows {expected}, got {self.ff.texts(css)}")

    def saved_csv(self, name="t"):
        """The one downloaded file, which is removed again."""
        file = self.ff.downloads / f"{name}_{time.strftime('%Y-%m-%d')}.csv"
        until(lambda: file.exists() and file.stat().st_size, f"{file.name}, got {list(self.ff.downloads.iterdir())}")
        data = file.read_bytes().decode("utf-8")
        file.unlink()
        return data

    def test_filter_while_typing_keeps_the_selection(self):
        table = {**self.TABLE, "filter": "{find}"}
        table["columns"] = [table["columns"][0], {"key": "n", "title": "N", "visible": "{show_n}"}]
        rows = [{"id": 1, "name": "Alpha", "n": 7}, {"id": 2, "name": "Beta", "n": 7}, {"id": 3, "name": "beta two", "n": 8}]
        self.show([self.FIND, table], {"rows": rows, "sel": None, "find": "", "show_n": True})
        self.ff.click(cell(0, "name"))
        self.expect(("select", {"row_key": 1}))
        self.ff.click(uk("find"))
        self.ff.type("BETA 7")
        self.names("Beta")
        self.assertEqual(self.app.get("sel"), 1)
        self.app.set("rows", [*rows, {"id": 4, "name": "beta new", "n": 7}])  # new rows are filtered too
        self.names("Beta", "beta new")
        self.app.set("show_n", False)  # a hidden column is not searched
        self.names()
        self.app.set("find", "")
        self.names("Alpha", "Beta", "beta two", "beta new")
        until(lambda: self.ff.text(uk("t", ".uk-selected [tabulator-field=name]")) == "Alpha", "still marked")
        self.expect()  # and no event for any of this

    def test_filter_opens_a_tree_only_while_filtering(self):
        tree = {**self.TABLE, "tree": True, "filter": "{find}"}
        self.show([tree], {"sel": None, "find": "", "rows": [
            {"id": 1, "name": "one", "children": [{"id": 2, "name": "hit"}, {"id": 3, "name": "miss"}]},
            {"id": 4, "name": "two", "children": [{"id": 5, "name": "other"}]}]})
        self.ff.click(uk("t", ".tabulator-row:nth-child(2) .tabulator-data-tree-control"))
        self.names("one", "two", "other")
        self.app.set("find", "hit")
        self.names("one", "hit")
        self.app.set("find", "")
        self.names("one", "two", "other")

    def test_csv_from_button_menu_and_context_menu(self):
        table = {**self.TABLE, "filter": "{find}", "context_menu": [{"text": "Save", "csv": "t", "on_click": "saved"}],
                 "columns": [*self.TABLE["columns"], {"key": "secret", "title": "Hidden", "visible": "{no}"}]}
        hidden = {"type": "table", "id": "far", "tree": True, "rows": "{tree}", "columns": [{"key": "a", "title": "Ä"}]}
        self.show([{"type": "menu", "items": [{"text": "File", "items": [{"text": "Save far", "csv": "far", "shortcut": "Ctrl+E"}]}]},
                   {"type": "button", "id": "save", "text": "Save", "csv": "t"},
                   {"type": "tabs", "grow": 1, "children": [
                       {"type": "tab", "title": "1", "children": [table]}, {"type": "tab", "title": "2", "children": [hidden]}]}],
                  {"rows": self.ROWS, "sel": None, "find": "row 4", "no": False,
                   "tree": [{"id": 1, "a": "=1", "children": [{"id": 2, "a": "x;y"}]}]})
        self.names("row 4")
        self.ff.click(uk("save"))
        self.assertEqual(self.saved_csv(), "\ufeffName;N\r\nrow 4;4\r\n")
        self.ff.click(cell(0, "name"), button=2)
        self.ff.click(".tabulator-menu-item")
        self.assertEqual(self.saved_csv(), "\ufeffName;N\r\nrow 4;4\r\n")
        self.expect(("select", {"row_key": 4}), ("saved", {"row_key": 4}))
        far = '\ufeffÄ\r\n\'=1\r\n"x;y"\r\n'
        self.ff.press("Ctrl+E")
        self.assertEqual(self.saved_csv("far"), far)
        self.ff.click("wa-dropdown wa-button")
        self.ff.click("wa-dropdown-item")
        self.assertEqual(self.saved_csv("far"), far)

    def test_region_in_texts_table_filter_csv_and_shown_rows(self):
        """R14.52: the application keeps its neutral values, the window writes them as the region does."""
        table = {**self.TABLE, "filter": "{find}", "columns": [
            {"key": "name", "title": "Name"}, {"key": "due", "title": "Due", "format": "date"}, {"key": "price", "title": "Price", "format": "number:2"}]}
        rows = [{"id": 1, "name": "a", "due": "2026-12-26", "price": 1234.5}, {"id": 2, "name": "b", "due": "2026-01-02", "price": None},
                {"id": 3, "name": "c", "due": "soon", "price": "7"}]
        self.show([{"type": "text", "id": "note", "text": "{due|date} {at|time}, {sum|number}, {due}"},
                   {"type": "button", "id": "save", "text": "Save", "csv": "t", "shown": "t", "on_click": "saved"}, self.FIND, table],
                  {"rows": rows, "sel": None, "find": "", "due": "2026-12-26", "at": "14:05", "sum": 1234567.5})
        cells = [uk("t", f'.tabulator-cell[tabulator-field="{key}"]') for key in ("due", "price")]

        def shows(note, *columns):
            until(lambda: self.ff.text(uk("note")) == note, f"{note}, got {self.ff.text(uk('note'))}")
            until(lambda: [self.ff.texts(css) for css in cells] == list(columns), f"{columns}, got {[self.ff.texts(css) for css in cells]}")
        self.app.set_region("de-DE")
        shows("26.12.2026 14:05, 1.234.567,5, 2026-12-26", ["26.12.2026", "02.01.2026", "soon"], ["1.234,50", "", "7,00"])
        self.app.set("find", "26.12. 1.234")  # the filter goes by what is seen
        self.names("a")
        self.ff.click(uk("save"))
        self.assertEqual(self.saved_csv(), "\ufeffName;Due;Price\r\na;26.12.2026;1234,50\r\n")
        self.expect(("saved", {"shown": [1]}))
        self.app.set("find", "")
        self.app.set_region("en-US")
        shows("12/26/2026 2:05 PM, 1,234,567.5, 2026-12-26", ["12/26/2026", "01/02/2026", "soon"], ["1,234.50", "", "7.00"])
        self.app.set_region("iso")
        shows("2026-12-26 14:05, 1234567.5, 2026-12-26", ["2026-12-26", "2026-01-02", "soon"], ["1234.50", "", "7.00"])
        self.assertEqual(self.app.get("rows"), rows)

    # ---- table cells with a function ----

    CELLS = {"type": "table", "id": "t", "grow": 1, "rows": "{rows}", "selected": "{sel}", "on_select": "select",
             "on_activate": "open", "on_edit": "edit", "columns": [
                 {"key": "done", "title": "Done", "edit": "checkbox"},
                 {"key": "prio", "title": "Prio", "badges": {"high": "danger"}, "on_click": "prio"},
                 {"key": "name", "title": "Name", "edit": "text"},
                 {"key": "note", "title": "Note", "edit": "text"},
                 {"key": "id", "title": "No."}]}

    def show_cells(self, accept=True):
        """The application takes over every edit, unless accept is False."""
        def edit(data):
            self.events.append(("edit", data))
            if accept:
                self.app.set("rows", [{**r, data["key"]: data["value"]} if r["id"] == data["row_key"] else r
                                      for r in self.app.get("rows")])
        self.show([self.CELLS], {"sel": None, "rows": [
            {"id": i, "done": False, "prio": "high", "name": f"task {i}", "note": f"note {i}"} for i in (1, 2, 3)]},
            lambda app: app.on("edit")(edit))

    def cell_is(self, row, field, text):
        until(lambda: self.ff.text(cell(row, field)) == text, f"cell {row}/{field} shows {text!r}, "
              f"got {self.ff.text(cell(row, field))!r}")

    def edit_event(self, row_key, key, value):
        return "edit", {"row_key": row_key, "key": key, "value": value}

    def test_checkbox_cell(self):
        self.show_cells()
        box = cell(1, "done") + " input"
        def checked():
            return self.ff.js("return document.querySelector(arguments[0]).checked", box)
        self.ff.click(box)
        self.expect(self.edit_event(2, "done", True))  # neither select nor open
        until(checked, "the box shows the new row")
        self.ff.type(" ")  # the new box has kept the focus
        self.expect(self.edit_event(2, "done", False))
        until(lambda: not checked(), "the box shows the new row")
        self.ff.click(box, count=2)
        self.assertEqual({name for name, _ in until(lambda: self.events[:], "an event")}, {"edit"})

    def test_checkbox_cell_refused(self):
        self.show_cells(accept=False)
        self.ff.click(cell(0, "done") + " input")
        self.expect(self.edit_event(1, "done", True))
        self.assertFalse(self.ff.js("return document.querySelector(arguments[0]).checked", cell(0, "done") + " input"))

    def test_button_cell(self):
        self.show_cells()
        self.ff.click(cell(2, "prio") + " button")
        self.expect(("prio", {"row_key": 3, "key": "prio"}))
        self.assertEqual(self.ff.js("return document.querySelector(arguments[0]).getAttribute('aria-label')",
                                    cell(2, "prio") + " button"), "Prio: high")
        self.ff.press("Enter")
        self.expect(("prio", {"row_key": 3, "key": "prio"}))
        self.assertIsNone(self.app.get("sel"))

    def test_text_cell_enter_escape_and_unchanged(self):
        self.show_cells()
        self.ff.click(cell(1, "name"))
        self.expect(("select", {"row_key": 2}))
        self.ff.type("ew")  # the old text is selected
        self.ff.press("Home")  # moves the cursor, not the table
        self.ff.type("n")
        self.ff.press("Enter")
        self.expect(self.edit_event(2, "name", "new"))
        self.cell_is(1, "name", "new")
        self.ff.press("F2")  # the table has the focus again
        self.ff.find(cell(1, "name") + " input")
        self.ff.type("other")
        self.ff.press("Escape")
        self.cell_is(1, "name", "new")
        self.ff.click(cell(1, "name"), count=2)  # no on_activate
        self.ff.press("Enter")
        self.ff.press("Enter")  # on the row, now that the field is closed
        self.expect(("open", {"row_key": 2}))

    def test_text_cell_refused_shows_the_old_text(self):
        self.show_cells(accept=False)
        self.ff.click(cell(0, "name"))
        self.ff.type("x")
        self.ff.press("Enter")
        self.expect(("select", {"row_key": 1}), self.edit_event(1, "name", "x"))
        self.cell_is(0, "name", "task 1")

    def test_text_cell_tab_and_leaving(self):
        self.show_cells()
        self.ff.click(cell(0, "name"))
        self.ff.type("a")
        self.ff.press("Tab")
        self.ff.find(cell(0, "note") + " input")
        self.assertEqual(self.ff.text(cell(0, "name")), "a")
        self.ff.type("b")
        self.ff.click(cell(2, "name"))  # one click: leaves the field and opens the next one
        self.ff.find(cell(2, "name") + " input")
        self.expect(("select", {"row_key": 1}), self.edit_event(1, "name", "a"),
                    self.edit_event(1, "note", "b"), ("select", {"row_key": 3}))
        self.ff.press("Tab")
        self.ff.find(cell(2, "note") + " input")
        self.ff.type("c")
        self.ff.press("Tab")  # last column: only leaves
        self.expect(self.edit_event(3, "note", "c"))
        self.cell_is(2, "note", "c")
        self.cell_is(0, "name", "a")
        self.cell_is(0, "note", "b")
        self.assertFalse(self.ff.visible(uk("t", ".uk-cell-input")))

    def show_region_cells(self):
        """R14.54: a date, a price and a text column in Germany; the application takes over every edit."""
        def edit(data):
            self.events.append(("edit", data))
            self.app.set("rows", [{**r, data["key"]: data["value"]} if r["id"] == data["row_key"] else r for r in self.app.get("rows")])
        def setup(app):
            app.set_region("de-DE")
            app.on("edit")(edit)
        self.show([{"type": "table", "id": "t", "grow": 1, "rows": "{rows}", "on_edit": "edit", "columns": [
            {"key": "due", "title": "Due", "format": "date", "edit": "text"},
            {"key": "price", "title": "Price", "format": "number:2", "edit": "text"},
            {"key": "note", "title": "Note", "edit": "text"}]}],
            {"rows": [{"id": 1, "due": "2026-12-26", "price": 1234.5, "note": "1234.5"}, {"id": 2, "due": "soon", "price": None, "note": ""}]}, setup)

    def test_cells_take_the_form_of_the_region(self):
        self.show_region_cells()
        text = "return document.querySelector(arguments[0]).value"
        self.cell_is(0, "price", "1.234,50")
        self.ff.click(cell(0, "due"))
        self.assertEqual(self.ff.js(text, cell(0, "due") + " input"), "26.12.2026")
        self.ff.type("1.2.27")
        self.ff.press("Tab")
        self.expect(self.edit_event(1, "due", "2027-02-01"))
        self.assertEqual(self.ff.text(cell(0, "due")), "01.02.2027")
        self.assertEqual(self.ff.js(text, cell(0, "price") + " input"), "1234,5")
        self.ff.type("1.234,50")  # written another way, the same number
        self.ff.press("Tab")
        self.ff.find(cell(0, "note") + " input")
        self.ff.press("Escape")
        self.assertEqual(self.events, [])
        for typed, value, shown in (("0,125", 0.125, "0,13"), ("", None, "")):
            self.ff.click(cell(0, "price"))
            self.ff.press("Delete")
            self.ff.type(typed)
            self.ff.press("Enter")
            self.expect(self.edit_event(1, "price", value))
            self.cell_is(0, "price", shown)
        self.ff.click(cell(1, "due"))  # a value that is no date is shown as it is
        self.ff.press("Enter")
        self.ff.click(cell(0, "note"))  # without format as before
        self.ff.type("7")
        self.ff.press("Enter")
        self.expect(self.edit_event(1, "note", "7"))

    def test_cell_refuses_what_it_does_not_understand(self):
        self.show_region_cells()
        field = cell(0, "due") + " input"
        said = "const i = document.querySelector(arguments[0]); return [i?.getAttribute('aria-invalid'), i?.validationMessage]"
        self.ff.click(cell(0, "due"))
        self.ff.type("12/26/2026")
        for key in ("Enter", "Tab", "Shift+Tab"):
            self.ff.press(key)
            self.assertEqual(self.ff.js(said, field), ["true", "Invalid value (DD.MM.YYYY)"], key)
        self.ff.type("x")
        self.assertEqual(self.ff.js(said, field), [None, ""])
        self.ff.press("Escape")
        self.cell_is(0, "due", "26.12.2026")
        self.assertFalse(self.ff.visible("wa-toast-item"))
        self.ff.click(cell(0, "price"))
        self.ff.type("0.125")
        self.ff.click(cell(1, "note"))
        self.cell_is(0, "price", "1.234,50")
        until(lambda: "Input not taken over: Price (1234,5)" in (self.ff.js("return document.querySelector('wa-toast-item')?.textContent") or ""), "the message")
        self.assertEqual(self.events, [])

    def show_picks(self, take=lambda row, data: {**row, data["key"]: data["value"]}, **more):
        """R14.58, R14.59: a text, two select columns and a checkbox; `take` makes the new row."""
        def edit(data):
            self.events.append(("edit", data))
            self.app.set("rows", [take(r, data) if r["id"] == data["row_key"] else r for r in self.app.get("rows")])
        self.show([{"type": "input", "id": "find", "value": "{find}", "live": True},
                   {"type": "button", "id": "csv", "text": "CSV", "csv": "t"},
                   {"type": "table", "id": "t", "grow": 1, "rows": "{rows}", "filter": "{find}", "selected": "{sel}", "on_edit": "edit", "columns": [
                       {"key": "name", "title": "Name", "edit": "text", "error": "name_error"},
                       {"key": "prio", "title": "Prio", "edit": "select", "badges": {"1": "danger"}, "error": "prio_error",
                        "options": [{"value": 1, "label": "High"}, {"value": 2, "label": "{low}"}]},
                       {"key": "who", "title": "Who", "edit": "select", "options": "{people}"},
                       {"key": "done", "title": "Done", "edit": "checkbox", "error": "done_error"},
                       {"key": "id", "title": "No."}]}],
                  {"find": "", "sel": None, "low": "Low", "people": [{"value": "", "label": "nobody"}, {"value": "a", "label": "Ada"}, {"value": "b", "label": "Bob"}],
                   "rows": [{"id": 1, "name": "x", "prio": 1, "who": "a", "done": False}, {"id": 2, "name": "y", "prio": 9, "who": "", "done": False}], **more},
                  lambda app: app.on("edit")(edit))

    def pick(self, row, field):
        return cell(row, field) + " select"

    def test_select_cell_by_mouse(self):
        self.show_picks()
        self.assertEqual([self.ff.js("return document.querySelector(arguments[0]).querySelector('.uk-badges')?.textContent ?? document.querySelector(arguments[0]).firstChild.textContent", cell(r, f))
                          for r in (0, 1) for f in ("prio", "who")], ["High", "Ada", "9", "nobody"])
        self.assertTrue(self.ff.js("return !!document.querySelector(arguments[0])", cell(0, "prio") + " .uk-badge-danger"))
        self.ff.click(self.pick(1, "who"))
        self.state("sel", 2)  # one click selects the row and opens the list
        is_open = "return !!document.querySelector('.uk-cell-select:open')"
        until(lambda: self.ff.js(is_open), "the list is open")
        self.app.set("rows", [{**r, "name": "new"} for r in self.app.get("rows")] + [{"id": 3, "name": "z", "prio": 2, "who": "b", "done": True}])
        time.sleep(0.5)
        self.assertTrue(self.ff.js(is_open), "new rows wait for the choice")
        self.ff.choose()  # closed without a choice: the new rows come, and there is no event
        self.cell_is(1, "name", "new")
        self.assertEqual(self.events, [])
        self.ff.click(self.pick(1, "who"))
        self.ff.choose("Ada")
        self.expect(self.edit_event(2, "who", "a"))
        until(lambda: self.ff.js("return document.querySelector(arguments[0])?.firstChild.textContent", cell(1, "who")) == "Ada", "the choice is shown")
        self.cell_is(1, "name", "new")
        self.app.set("low", "Tiny")
        until(lambda: self.ff.js("return document.querySelector(arguments[0])?.querySelector('.uk-badges')?.textContent", cell(2, "prio")) == "Tiny", "the label follows the state")

    def test_select_cell_by_keyboard(self):
        self.show_picks()
        self.ff.click(cell(0, "name"))
        self.ff.press("Tab")
        focused = "return document.activeElement.closest('.tabulator-cell')?.getAttribute('tabulator-field')"
        self.assertEqual(self.ff.js(focused), "prio")
        self.ff.press("ArrowDown")
        self.expect(self.edit_event(1, "prio", 2))
        until(lambda: self.ff.js(focused) == "prio", "the new cell has the focus")
        self.ff.press("Tab")
        self.assertEqual(self.ff.js(focused), "who")
        self.assertEqual(self.ff.js("return document.activeElement.getAttribute('aria-label')"), "Who")

    def test_filter_and_csv_take_the_label(self):
        self.show_picks()
        self.ff.click(uk("find", "wa-input"))
        self.ff.type("nobody")
        until(lambda: self.ff.js("return document.querySelectorAll('.tabulator-row').length") == 1, "one row left")
        self.assertEqual(self.ff.text(cell(0, "name")), "y")

    def test_refused_edit_shows_its_reason(self):
        self.show_picks(lambda row, data: {**row, f"{data['key']}_error": "not " + str(data["value"]), **({"name": data["value"]} if data["key"] == "name" else {})})
        look = ("const c = document.querySelector(arguments[0]); const i = c.querySelector('select, input') ?? c;"
                "return [c.classList.contains('uk-wrong'), c.title, i.getAttribute('aria-invalid'), i.getAttribute('aria-description')]")
        self.assertEqual(self.ff.js(look, cell(0, "name")), [False, "", None, None])
        said = "return [...document.querySelectorAll('[aria-live]')].map((e) => e.textContent).join('|')"
        self.ff.click(cell(0, "name"))
        self.ff.type("bad")
        self.ff.press("Enter")
        until(lambda: self.ff.js(look, cell(0, "name")) == [True, "not bad", "true", "not bad"], f"the reason: {self.ff.js(look, cell(0, 'name'))}")
        until(lambda: "Name: not bad" in self.ff.js(said), f"it is read out: {self.ff.js(said)}")
        self.ff.press("F2")
        self.assertEqual(self.ff.js("const i = document.querySelector(arguments[0]); return [i.value, i.validationMessage]", cell(0, "name") + " input"), ["bad", "not bad"])
        self.ff.press("Escape")
        self.ff.click(cell(0, "done") + " input")
        until(lambda: self.ff.js(look, cell(0, "done")) == [True, "not True", "true", "not True"], "at the checkbox")
        self.ff.click(self.pick(0, "prio"))
        self.ff.choose("Low")
        until(lambda: self.ff.js(look, cell(0, "prio")) == [True, "not 2", "true", "not 2"], "at the list")
        self.ff.click(self.pick(0, "prio"))  # the reason at the field does not keep the list from opening
        self.ff.choose()
        self.app.set("rows", [{k: v for k, v in r.items() if not k.endswith("_error")} for r in self.app.get("rows")])
        until(lambda: not self.ff.js("return document.querySelectorAll('.uk-wrong').length"), "the application takes the reasons back")
        self.assertEqual(self.ff.js(look, cell(0, "name")), [False, "", None, None])

    def test_locked_cells(self):
        """R14.60"""
        lock = {f"{key}_locked": True for key in ("name", "prio", "done")}
        self.show([{"type": "table", "id": "t", "grow": 1, "rows": "{rows}", "selected": "{sel}", "on_edit": "edit", "columns": [
                       {"key": "name", "title": "Name", "edit": "text", "locked": "name_locked", "error": "name_error"},
                       {"key": "prio", "title": "Prio", "edit": "select", "locked": "prio_locked", "options": [{"value": 1, "label": "High"}, {"value": 2, "label": "Low"}]},
                       {"key": "done", "title": "Done", "edit": "checkbox", "locked": "done_locked"},
                       {"key": "note", "title": "Note", "edit": "text"}]}],
                  {"sel": None, "rows": [{"id": 1, "name": "x", "prio": 1, "done": True, "note": "n", **lock, "name_error": "why"},
                                         {"id": 2, "name": "y", "prio": 2, "done": False, "note": "m"}]},
                  lambda app: app.on("edit")(lambda data: self.events.append(("edit", data))))
        look = ("return ['name', 'prio', 'done'].map((f) => { const c = document.querySelector(arguments[0] + ` [tabulator-field=${f}]`);"
                "return [c.textContent, c.matches('.uk-live'), c.matches('.uk-pick'), !!c.querySelector('select, input:not(:disabled)')]; })")
        row = uk("t", ".tabulator-row:nth-child(1)")
        shut = [["x", False, False, False], ["High", False, False, False], ["", False, False, False]]
        self.assertEqual(self.ff.js(look, row), shut)
        self.assertTrue(self.ff.js("return document.querySelector(arguments[0]).matches('.uk-wrong')", cell(0, "name")))
        for field in ("name", "prio", "done"):  # a click on it selects the row and opens nothing
            self.app.set("sel", 2)
            until(lambda: self.ff.js("return document.querySelector(arguments[0]).matches('.uk-selected')", uk("t", ".tabulator-row:nth-child(2)")), "row 2 is selected")
            self.ff.click(cell(0, field))
            self.state("sel", 1)
        self.assertEqual(self.ff.js("return document.querySelectorAll('.uk-cell-input, .uk-cell-select:open').length"), 0)
        self.ff.press("F2")  # the first cell that is not locked
        self.assertEqual(self.ff.js("return document.activeElement.closest('.tabulator-cell')?.getAttribute('tabulator-field')"), "note")
        self.ff.press("Escape")
        self.assertEqual(self.events, [])
        # only the field of the lock changes, not the value of the cell
        rows = self.app.get("rows")
        self.app.set("rows", [{k: v for k, v in rows[0].items() if not k.endswith("_locked")}, {**rows[1], **lock}])
        until(lambda: self.ff.js(look, row) != shut, "the cells are free")
        self.assertEqual([c[1:] for c in self.ff.js(look, row)], [[True, False, False], [True, True, True], [True, False, True]])
        self.assertEqual([c[1:] for c in self.ff.js(look, uk("t", ".tabulator-row:nth-child(2)"))], [[False] * 3] * 3)
        # locked while somebody types: the text still goes to the application
        self.ff.click(cell(0, "name"))
        self.ff.type("mine")
        self.app.set("rows.0.name_locked", True)
        time.sleep(0.3)
        self.ff.press("Enter")
        self.expect(self.edit_event(1, "name", "mine"))
        until(lambda: self.ff.js(look, row)[0][1] is False, "locked afterwards")

    def test_new_rows_wait_while_a_cell_is_open(self):
        self.show_cells()
        self.ff.click(cell(0, "name"))
        self.expect(("select", {"row_key": 1}))
        self.ff.type("mine")
        self.app.set("rows.1.name", "theirs")
        self.app.set("sel", 2)
        until(lambda: "2" in "".join(self.ff.texts(uk("t", ".uk-selected"))), "the patches have arrived")
        self.ff.type("s")
        self.ff.press("Enter")
        self.expect(self.edit_event(1, "name", "mines"))
        self.cell_is(0, "name", "mines")
        self.cell_is(1, "name", "theirs")

    def test_table_with_lines_wraps_cuts_and_edits(self):
        long = "<b>word</b> " * 200
        self.show([{"type": "table", "id": "t", "rows": "{rows}", "selected": "{sel}", "row_key": "id", "lines": 3, "tree": True,
                    "on_edit": "edit", "columns": [
                        {"key": "name", "title": "Name"},
                        {"key": "note", "title": "Note", "edit": "text"},
                        {"key": "long", "title": "Long", "align": "end"},
                        {"key": "go", "title": "Go", "on_click": "go"}]}],
                  {"sel": None, "rows": [
                      {"id": 1, "name": "short", "note": "one\ntwo", "long": long, "go": long, "children": [{"id": 11, "name": "x\ny"}]},
                      {"id": 2, "name": "a\nb\nc\nd", "note": "", "long": "", "go": "one"}]})
        until(lambda: self.ff.text(cell(0, "name")) == "short", "the rows are shown")

        def height(css):
            return self.ff.js("return document.querySelector(arguments[0]).getBoundingClientRect().height", css)

        theme = self.ff.js("return parseFloat(getComputedStyle(document.documentElement).fontSize)")
        row, line = height(uk("t", ".tabulator-row")), theme * 1.4
        self.assertAlmostEqual(row, height(uk("t", ".tabulator-row:nth-child(2)")), delta=1)
        for css in (cell(0, "long", "t") + " .uk-lines", cell(0, "go") + " .uk-lines", cell(1, "name") + " .uk-lines"):
            self.assertAlmostEqual(height(css), 3 * line, delta=2)  # cut
            self.assertLess(height(css), row)
        self.assertAlmostEqual(height(cell(0, "note") + " .uk-lines"), 2 * line, delta=2)
        self.assertIn("<b>", self.ff.text(cell(0, "long")))  # text, never HTML
        # the toggle is beside the text, in the middle of the row
        self.assertTrue(self.ff.js("""
            const [toggle, text] = ['.tabulator-data-tree-control', '.uk-lines'].map((s) => document.querySelector(arguments[0] + ' ' + s).getBoundingClientRect());
            return toggle.right <= text.left + 1 && Math.abs((toggle.top + toggle.bottom) - (text.top + text.bottom)) < 8""", cell(0, "name")))
        # leaving a cell with a line break is no edit
        self.ff.click(cell(0, "note"))
        until(lambda: self.ff.visible(uk("t", ".uk-cell-input")), "the cell is open")
        self.ff.press("Enter")
        until(lambda: self.ff.visible(cell(0, "note") + " .uk-lines"), "the cell is closed")
        self.ff.click(cell(1, "go") + " button")
        self.expect(("go", {"row_key": 2, "key": "go"}))

    def test_edit_of_a_deleted_row_is_dropped(self):
        self.show_cells()
        self.ff.click(cell(0, "name"))
        self.expect(("select", {"row_key": 1}))
        self.ff.type("mine")
        self.app.set("rows", self.app.get("rows")[1:])
        self.app.set("sel", 2)
        until(lambda: "2" in "".join(self.ff.texts(uk("t", ".uk-selected"))), "the patches have arrived")
        self.ff.press("Enter")
        self.cell_is(0, "name", "task 2")
        self.ff.click(cell(0, "prio") + " button")
        self.expect(("prio", {"row_key": 2, "key": "prio"}))  # and no edit before it

    def test_scrolling_away_commits(self):
        self.show_cells()
        self.app.set("rows", [{"id": i, "done": False, "prio": "", "name": f"task {i}", "note": ""} for i in range(300)])
        until(lambda: self.ff.text(cell(5, "name")) == "task 5", "the rows are there")
        self.ff.click(cell(0, "name"))
        self.ff.type("far")
        # repeated: after typing, Firefox may still scroll back once to show the cursor
        until(lambda: self.ff.js("""
            document.querySelector('.tabulator-tableholder').scrollTop = 6000;
            return !document.querySelector('.uk-cell-input')"""), "the field is closed")
        self.expect(("select", {"row_key": 0}), self.edit_event(0, "name", "far"))
        self.assertEqual(self.app.get("rows.0.name"), "far")

    def test_cells_of_a_paged_table(self):
        names = {}

        def setup(app):
            @app.rows("t")
            def rows(offset, count, sort):
                return 300, [{"id": i, "done": False, "prio": "high" if i else "", "name": names.get(i, f"task {i}"), "note": ""}
                             for i in range(offset, min(offset + count, 300))]

            @app.on("edit")
            def edit(data):
                self.events.append(("edit", data))
                names[data["row_key"]] = data["value"]
                app.refresh_rows("t")

        table = {k: v for k, v in self.CELLS.items() if k != "rows"}
        self.show([{**table, "paged": True}], {"sel": None}, setup)
        self.cell_is(1, "name", "task 1")
        self.assertEqual(len(self.ff.texts(cell(0, "prio") + " button")), 0)  # an empty cell is no button
        self.ff.click(cell(1, "name"))
        self.ff.type("new")
        self.ff.press("Enter")
        self.expect(("select", {"row_key": 1}), self.edit_event(1, "name", "new"))
        self.cell_is(1, "name", "new")

    def test_cell_events_inside_repeat_and_dialog(self):
        table = {**self.CELLS, "rows": "{.rows}"}
        for key in ("selected", "grow"):
            del table[key]
        self.show([{"type": "dialog", "id": "dlg", "title": "D", "open": "{dlg}", "on_close": "closed", "height": 400,
                    "children": [{**self.CELLS, "id": "d"}]},
            {"type": "repeat", "items": "{lists}", "children": [{"type": "column", "children": [table]}]}],
            {"dlg": False, "sel": None, "rows": [{"id": 1, "name": "in dialog"}],
             "lists": [{"rows": []}, {"rows": [{"id": 7, "name": "x"}]}]})
        self.ff.js("document.querySelectorAll('[data-uk=t]')[1].id = 'second'")
        self.ff.click('#second .tabulator-cell[tabulator-field="done"] input')
        self.expect(("edit", {"row_key": 7, "key": "done", "value": True, "index": 1, "indexes": [1]}))
        self.app.set("dlg", True)
        self.ff.click(cell(0, "name", "d"))
        self.ff.type("y")
        self.ff.press("Escape")  # closes the field only
        self.expect(("select", {"row_key": 1}))
        until(lambda: self.ff.text(cell(0, "name", "d")) == "in dialog", "the old text")
        self.assertTrue(self.app.get("dlg"))
        self.ff.press("Escape")
        self.expect(("closed", {}))

    # ---- printing (R14.5) ----

    PRINT = {"type": "table", "id": "t", "grow": 1, "rows": "{rows}", "on_edit": "edit", "columns": [
        {"key": "name", "title": "Task"}, {"key": "state", "title": "State", "badges": {"late": "danger"}},
        {"key": "done", "title": "Done", "edit": "checkbox"}, {"key": "secret", "title": "Hidden", "visible": "{all}"}]}

    @staticmethod
    def print_rows(count):
        return [{"id": i, "name": f"<b>task {i}</b>", "state": "late", "done": True, "secret": "s"} for i in range(1, count + 1)]

    @unittest.skipUnless(PDFTOTEXT, "pdftotext not installed (poppler-utils)")
    def test_print_long_table_light_and_only_the_open_tab(self):
        self.show([
            {"type": "menu", "items": [{"text": "MenuText", "on_click": "x"}]},
            {"type": "tabs", "grow": 1, "children": [
                {"type": "tab", "title": "FirstTab", "children": [
                    {"type": "input", "id": "i", "label": "Name", "value": "{name}"},
                    {"type": "button", "id": "b", "text": "ButtonText", "on_click": "x"},
                    {"type": "chart", "id": "c", "kind": "bar", "x": "x", "y": [{"key": "y", "label": "Y"}], "data": "{pts}"},
                    self.PRINT]},
                {"type": "tab", "title": "SecondTab", "children": [{"type": "text", "text": "OtherText"}, {**self.PRINT, "id": "u"}]}]},
            {"type": "statusbar", "children": [{"type": "text", "text": "StatusText"}]},
        ], {"rows": self.print_rows(150), "all": False, "name": "Ada", "pts": [{"x": "a", "y": 1}]}, mode="dark")
        self.ff.find(uk("t", ".tabulator-row"))
        look = "[document.documentElement.classList.contains('wa-dark'), document.querySelector('canvas').toDataURL()]"
        before = self.ff.js(f"return {look}")
        self.ff.js(f"addEventListener('beforeprint', () => {{ document.body.dataset.seen = JSON.stringify({look}); }}, {{ once: true }})")
        pages = self.ff.print_pages()
        during = json.loads(self.ff.js("return document.body.dataset.seen"))
        self.assertEqual((before[0], during[0]), (True, False))
        self.assertNotEqual(before[1], during[1], "the chart is drawn in the light colours")
        self.assertEqual(self.ff.js(f"return {look}"), before, "dark again")
        self.assertEqual(self.ff.js("return document.querySelectorAll('.uk-print').length"), 0)
        self.assertIn(len(pages), range(3, 8))
        text = "\n".join(pages)
        self.assertEqual(re.findall(r"<b>task (\d+)</b> +late +☑", text), [str(i) for i in range(1, 151)])
        for page in pages:
            self.assertRegex(page, r"Task +State +Done")
        for shown in ("FirstTab", "Ada"):
            self.assertIn(shown, text)
        for hidden in ("MenuText", "ButtonText", "StatusText", "SecondTab", "OtherText", "Hidden"):
            self.assertNotIn(hidden, text)

    @unittest.skipUnless(PDFTOTEXT, "pdftotext not installed (poppler-utils)")
    def test_print_an_open_dialog_alone_in_full_length(self):
        self.show([{"type": "text", "text": "Behind"},
                   {"type": "dialog", "id": "d", "title": "DialogTitle", "open": "{open}", "height": 400, "children": [
                       {"type": "input", "id": "i", "kind": "multiline", "rows": 2, "value": "{long}"}, self.PRINT]}],
                  {"rows": self.print_rows(100), "all": False, "open": True, "long": "line\n" * 20 + "lastline"})
        self.ff.find(uk("t", ".tabulator-row"))
        text = "\n".join(self.ff.print_pages())
        for shown in ("DialogTitle", "lastline", "<b>task 100</b>"):
            self.assertIn(shown, text)
        self.assertNotIn("Behind", text)
        self.assertTrue(self.ff.visible(uk("t", ".tabulator-row")), "the dialog is still there")

    @unittest.skipUnless(PDFTOTEXT, "pdftotext not installed (poppler-utils)")
    def test_print_split_tree_levels_and_the_note_of_a_paged_table(self):
        tree = {"type": "table", "id": "tree", "tree": True, "rows": "{tree}", "columns": [{"key": "name", "title": "Tree"}]}
        paged = {"type": "table", "id": "p", "paged": True, "columns": [{"key": "name", "title": "Paged"}]}

        def setup(app):
            @app.rows("p")
            def rows(offset, count, sort):
                return 100000, [{"id": i, "name": f"paged {i}"} for i in range(offset, offset + count)]
        self.show([{"type": "split", "grow": 1, "children": [tree, paged]}],
                  {"tree": [{"id": 1, "name": "root", "children": [{"id": 2, "name": "kid"}]}]}, setup)
        self.ff.find(uk("p", ".tabulator-row"))
        self.app.set_region("en-US")
        until(lambda: self.ff.js("return document.readyState") == "complete" and self.ff.visible(uk("p", ".tabulator-row")), "rebuilt")
        text = "\n".join(self.ff.print_pages())
        self.assertRegex(text, r"(?s)root.*Paged.*paged 99\n.*\d00 / 100,000")  # one below the other
        self.assertNotIn("kid", text)
        self.ff.click(uk("tree", ".tabulator-data-tree-control"))
        until(lambda: "kid" in self.ff.texts(uk("tree", ".tabulator-row"))[-1], "the level is open")
        self.assertRegex("\n".join(self.ff.print_pages()), r"root\n+ +kid")

    # ---- table height (R14.51) ----

    def test_table_height_in_every_container(self):
        field = {"type": "input", "label": "X", "kind": "multiline", "rows": 6, "value": "{x}"}

        def column(t, **more):
            return {"type": "column", "children": [field, t], **more}
        full = "full"  # what the container shares: far more than 240 here, and within the window
        contents = {  # name: (elements around the table, height without grow, with grow)
            "window": (lambda t: [t], 240, full),
            "window and field": (lambda t: [field, t], 240, full),
            "column": (lambda t: [column(t)], 240, 120),
            "growing column": (lambda t: [column(t, grow=1)], 240, full),
            "row": (lambda t: [{"type": "row", "children": [{**field, "rows": 2}, t]}], 240, 240),
            "growing row": (lambda t: [{"type": "row", "grow": 1, "children": [{**field, "rows": 2}, t]}], 240, full),
            "grid": (lambda t: [{"type": "grid", "columns": 2, "children": [field, t]}], 240, 240),
            "tab": (lambda t: [{"type": "tabs", "grow": 1, "children": [{"type": "tab", "title": "A", "children": [field, t]}]}], 240, full),
            "pane": (lambda t: [{"type": "split", "grow": 1, "children": [t, field]}], full, full),
            "column in a pane": (lambda t: [{"type": "split", "grow": 1, "children": [column(t), field]}], 240, full),
            "dialog": (lambda t: [{"type": "dialog", "id": "d", "title": "D", "open": "{open}", "children": [field, t]}], 240, 240),
        }
        box = "const r = document.querySelector(arguments[0]).getBoundingClientRect(); return [r.width, r.height, r.bottom, innerHeight]"
        for name, (around, plain, growing) in contents.items():
            for count in (3, 100):
                for grow, expected in ((0, plain), (1, growing)):
                    with self.subTest(name, rows=count, grow=grow):
                        table = {"type": "table", "id": "t", "rows": "{rows}", "grow": grow, "columns": [{"key": "name", "title": "Name"}]}
                        self.show(around(table), {"x": "", "open": True, "rows": [{"id": i, "name": f"n{i}"} for i in range(count)]})
                        self.ff.find(uk("t", ".tabulator-row"))

                        def fits():
                            width, height, bottom, window = self.ff.js(box, uk("t"))
                            return width > 90 and (300 < height and bottom < window + 1 if expected is full else abs(height - expected) < 1)
                        until(fits, f"{expected}, got {self.ff.js(box, uk('t'))}")

    # ---- dialog ----

    def test_growing_table_in_a_dialog_without_height(self):
        def table(id):
            return {**self.TABLE, "id": id}
        contents = {
            "alone": table("t"),
            "column": {"type": "column", "grow": 1, "children": [table("t")]},
            "card": {"type": "column", "grow": 1, "title": "Card", "children": [table("t")]},
            "tabs": {"type": "tabs", "grow": 1, "children": [{"type": "tab", "title": "T", "children": [table("t")]}]},
            "plain tabs": {"type": "tabs", "children": [{"type": "tab", "title": "T", "children": [table("t")]}]},
            "split": {"type": "split", "grow": 1, "children": [table("t"), {"type": "text", "text": "x"}]},
        }
        for name, content in contents.items():
            with self.subTest(name):
                self.show([{"type": "dialog", "id": "d", "title": "D", "open": "{open}", "children": [
                    content, {"type": "button", "id": "after", "text": "Close", "on_click": "x"}]}],
                    {"open": True, "rows": self.ROWS, "sel": None})
                until(lambda: self.ff.visible(uk("after")), "the dialog")
                size = "return document.querySelector(arguments[0]).getBoundingClientRect()[arguments[1]]"
                until(lambda: self.ff.js(size, uk("t"), "height") >= 150, "the table to grow")  # layout may settle after the button shows
                until(lambda: self.ff.js(size, uk("t"), "bottom") <= self.ff.js(size, uk("after"), "top"), "the button below the table")
                self.ff.click(cell(1, "name"))
                self.expect(("select", {"row_key": 2}))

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

    def restart(self, state, meanwhile=lambda: None, setup=lambda app: None):
        """Ends the application without a goodbye, as after a crash, and starts it again."""
        old = self.app
        old._server.shutdown()
        old._server.server_close()
        for conn in list(old._conns):
            conn.wfile._sock.shutdown(socket.SHUT_RDWR)
        until(lambda: self.ff.visible("#overlay"), "the overlay appears")
        old._server = None
        meanwhile()
        self.app = new = App(ROOT / "tests" / "clicks.ui.json", doc=self.doc, state=state, port=old.port)
        new.on("*")(lambda name, data: self.events.append((name, data)))
        new.token = old.token
        setup(new)
        new.start()
        self.addCleanup(new.close)
        until(lambda: self.ff.text(uk("x")) == state["x"], "the window is built again")
        self.assertFalse(self.ff.visible("#overlay"))

    def test_lost_connection_is_shown_and_recovers(self):
        self.show([{"type": "text", "id": "x", "text": "{x}"}], {"x": "one"})
        self.restart({"x": "two"})

    def test_silent_connection_is_replaced(self):
        """R14.42: a connection that hangs without closing; a slow handler is not one."""
        self.show([{"type": "text", "id": "x", "text": "{x}"}, {"type": "button", "id": "slow", "text": "Slow", "on_click": "slow"}],
                  {"x": "one"}, lambda app: app.on("slow")(lambda data: (time.sleep(11), app.set("x", "two"))))
        looks = "document.dispatchEvent(new Event('visibilitychange'))"  # as after waking up; else every 30 s
        [first] = self.app._conns
        self.ff.click(uk("slow"))
        self.ff.js(looks)
        time.sleep(10.5)  # past the limit of an idle connection
        self.assertFalse(self.ff.visible("#overlay"))
        until(lambda: self.ff.text(uk("x")) == "two", "the slow handler is done")
        self.assertEqual(self.app._conns, {first})
        time.sleep(0.3)  # the answer to the question arrives after the patch

        hang, receive = threading.Event(), first.receive
        self.addCleanup(hang.set)
        first.receive = lambda: (receive(), hang.wait(), None)[2]  # reads on and never answers
        self.ff.js(looks)  # the message already being waited for is still answered
        time.sleep(0.3)
        self.ff.js(looks)
        time.sleep(9)
        self.assertFalse(self.ff.visible("#overlay"))
        until(lambda: self.ff.visible("#overlay"), "the overlay appears")
        until(lambda: self.app._conns - {first}, "a new connection")
        until(lambda: not self.ff.visible("#overlay"), "the window is back")
        self.app.set("x", "three")
        until(lambda: self.ff.text(uk("x")) == "three", "the new connection works")

    def test_window_rebuilt_before_its_components_have_loaded(self):
        """R14.40: the first input never gets its shadow root; tearDownClass sees the error."""
        loaded = threading.Event()
        self.addCleanup(loaded.set)
        script = ROOT / "web" / "vendor" / "webawesome" / "components" / "input" / "input.js"

        def late(_request):
            loaded.wait()
            return 200, script.read_bytes(), {"Content-Type": "text/javascript"}

        def setup(app):
            app._routes["/vendor/webawesome/components/input/input.js"] = {"GET": (late, True)}
        self.show([{"type": "text", "id": "x", "text": "x"}], {"a": "", "e": "wrong"}, setup)
        doc = copy.deepcopy(self.doc)  # only now, the browser's load event would wait for the script
        doc["root"]["children"] = [{"type": "input", "id": "a", "label": "A", "value": "{a}", "error": "{e}"}]
        self.app.load(doc)
        until(lambda: self.ff.js("return document.querySelector('wa-input')?.toggleAttribute('data-first', true)"), "the first input")
        self.app.load(doc)
        until(lambda: self.ff.js("return !!document.querySelector('wa-input:not([data-first])')"), "the window is built again")
        loaded.set()
        field = "document.querySelector('wa-input').shadowRoot?.querySelector('input')"
        until(lambda: self.ff.js(f"return {field}?.getAttribute('aria-invalid')") == "true", "the new input is linked to its error")

    # ---- direct links (R14.28) ----

    def shows(self, search, text):
        """Address and window agree."""
        def now():
            return self.ff.js("return location.pathname + location.search"), self.ff.text(uk("x"))
        until(lambda: now() == ("/" + search, text), f"{search!r} and {text!r}, got {now()}")

    def start_linked(self, **options):
        """An App that shows the task named in the address; "next" goes one task further."""
        doc = {"uikit": 1, "root": {"type": "window", "title": "t", "children": [
            {"type": "text", "id": "x", "text": "{task}"}, {"type": "button", "id": "next", "text": "Next", "on_click": "next"}]}}
        self.app = app = App(ROOT / "tests" / "clicks.ui.json", doc=doc, state={"task": "none"}, lang="en", **options)
        app.on("uikit.link")(lambda data: app.set("task", data.get("task", "none")))

        def further(data):
            task = str(int(app.get("task")) + 1)
            app.set("task", task)
            app.link(view="tasks", task=task)
        app.on("next")(further)
        app.start()
        self.addCleanup(app.close)
        return app

    def test_direct_link_back_and_forward(self):
        app = self.start_linked()
        self.ff.call("WebDriver:Navigate", {"url": f"{app.url}?view=tasks&task=1#token={app.token}"})
        self.shows("?view=tasks&task=1", "1")
        for task in ("2", "3"):
            self.ff.click(uk("next"))
            self.shows(f"?view=tasks&task={task}", task)
        for command, task in (("Back", "2"), ("Back", "1"), ("Forward", "2"), ("Refresh", "2")):
            self.ff.call(f"WebDriver:{command}", {})
            self.shows(f"?view=tasks&task={task}", task)
        self.ff.call("WebDriver:Navigate", {"url": app.url})  # the plain address shows the last state
        self.shows("?view=tasks&task=2", "2")

    def test_direct_link_from_another_site_through_the_login(self):
        password = "correct horse battery"
        with self.assertLogs("uikit", level="WARNING"):  # login without TLS
            app = self.start_linked(users=lambda name, given: given == password)
        target = f"http://127.0.0.1:{app.port}/?view=tasks&task=7"

        class Elsewhere(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(f'<!doctype html><title>x</title><a href="{target}">task</a>'.encode())

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Elsewhere)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        # "localhost" is another site than 127.0.0.1, so the browser keeps the SameSite=Strict cookie back
        elsewhere = {"url": f"http://localhost:{server.server_port}/"}
        self.ff.call("WebDriver:Navigate", elsewhere)
        self.ff.click("a")
        until(lambda: self.ff.visible("input[type=password]"), "the login page")
        self.ff.click("input[name=name]")
        self.ff.type("anna")
        self.ff.click("input[type=password]")
        self.ff.type(password)
        self.ff.press("Enter")
        self.shows("?view=tasks&task=7", "7")
        app.set("task", "none")
        self.ff.call("WebDriver:Navigate", elsewhere)
        self.ff.click("a")  # logged in: no login page in between
        self.shows("?view=tasks&task=7", "7")

    # ---- diagnostics recording (R14.17) ----

    # every word that may be in the file, apart from "<browser> <number>"
    DIAG_WORDS = set("""uikit renderer browser os window build tables inputs entries script connected init built shown elements
        table rows columns input type longest_ms t kind element no drawn_ms answer_ms kb ms code error file line
        web Linux action message rows_request connection_lost text button entry submit select patch notify
        TypeError other uikit bad_message""".split()) | set(re.findall(r'^version = "(.+?)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M))

    def diagnostics(self):
        """The saved file as (text, content), which is removed again."""
        file = self.ff.downloads / f"uikit-diagnostics_{time.strftime('%Y-%m-%d')}.json"
        until(lambda: file.exists() and file.stat().st_size, f"{file.name}, got {list(self.ff.downloads.iterdir())}")
        text = file.read_text(encoding="utf-8")
        file.unlink()
        return text, json.loads(text)

    def words(self, value):
        if isinstance(value, dict):
            return set(value).union(*map(self.words, value.values()))
        if isinstance(value, list):
            return set().union(*map(self.words, value))
        return {value} if isinstance(value, str) else set()

    def test_diagnostics_contain_nothing_of_the_application(self):
        # "geheim" and 987654321 stand for everything that belongs to the application
        n = 987654321
        self.show([
            {"type": "menu", "items": [{"text": "geheim menu", "items": [{"text": "geheim entry", "on_click": "geheim_menu"}]}]},
            {"type": "button", "id": "diag", "text": "geheim diag", "diagnostics": True},
            {"type": "text", "id": "x", "text": "{geheim.x}"},
            {"type": "input", "id": "geheim_in", "label": "geheim label", "value": "{geheim.in}", "live": True, "on_change": "geheim_change"},
            {"type": "input", "id": "geheim_pin", "label": "geheim pin", "secret": True},
            {"type": "button", "id": "geheim_go", "text": "geheim go", "on_click": "geheim_go"},
            {"type": "table", "id": "geheim_t", "rows": "{geheim.rows}", "selected": "{geheim.sel}", "on_select": "geheim_select",
             "on_edit": "geheim_edit", "context_menu": [{"text": "geheim context", "on_click": "geheim_context"}],
             "columns": [{"key": "geheim_key", "title": "geheim title", "edit": "text"}, {"key": "id", "title": "geheim id"}]},
        ], {"geheim": {"x": "geheim one", "in": "", "sel": None, "rows": [{"id": f"geheim{n}", "geheim_key": f"geheim {n}"}, {"id": n, "geheim_key": "b"}]}})
        self.app.on("geheim_change")(lambda data: self.app.set("geheim.x", f"geheim {data['value']}"))
        self.app.on("geheim_go")(lambda data: (self.app.set("geheim.x", f"geheim {n}"), self.app.notify("geheim notify")))
        self.assertFalse(self.ff.js("return !!document.getElementById('diagnostics')"))
        self.ff.click(uk("diag"))
        self.assertTrue(self.ff.visible("#diagnostics"))
        self.ff.click(uk("geheim_in", "wa-input"))
        self.ff.type(f"geheim{n}")
        until(lambda: self.ff.text(uk("x")) == f"geheim geheim{n}", "the answer is shown")
        self.ff.click(uk("geheim_pin", "wa-input"))
        self.ff.type("geheim pin")
        self.ff.click(uk("geheim_go"))
        until(lambda: self.ff.text(uk("x")) == f"geheim {n}", "the answer is shown")
        self.ff.click(cell(0, "id", "geheim_t"))
        self.ff.click(cell(0, "id", "geheim_t"), button=2)
        self.ff.click(".tabulator-menu-item")
        self.ff.click("wa-dropdown wa-button")
        self.ff.click("wa-dropdown-item")
        until(lambda: len([e for e in self.events if e[0] == "geheim_menu"]) == 1, "the menu entry was clicked")
        # an error whose message holds data and looks like a place in uikit, twice
        self.ff.js("""for (let i = 0; i < 2; i++) {
            const error = new TypeError('geheim /uikit.js:987654321');
            error.stack = `TypeError: ${error.message}\\n  at geheim (http://geheim/uikit.js:12:3)`;
            dispatchEvent(new ErrorEvent('error', { error, message: error.message }));
            dispatchEvent(new ErrorEvent('error', { error: { name: 'geheim', stack: 'http://geheim/geheim.js:987654321' } }));
        }""")
        self.ff.click("#diagnostics wa-button")
        text, doc = self.diagnostics()
        self.assertFalse(self.ff.js("return !!document.getElementById('diagnostics')"))
        self.assertNotIn("geheim", text.lower())
        self.assertNotIn(str(n), text)
        self.assertRegex(doc.pop("browser"), r"^Firefox \d+$")
        self.assertEqual(self.words(doc) - self.DIAG_WORDS, set())
        # and it is of use
        self.assertEqual(doc["tables"], [{"table": 7, "rows": 2, "columns": 2}])
        self.assertEqual([(i["input"], sorted(i)) for i in doc["inputs"]], [(4, ["input", "longest_ms", "type"])])
        self.assertGreater(doc["inputs"][0]["longest_ms"], 0)
        kinds = [(e["kind"], e.get("element"), e.get("no")) for e in doc["entries"]]
        self.assertEqual([k for k in kinds if k[0] == "action"], [
            ("action", "button", 6), ("action", "table", 7), ("action", "entry", 2), ("action", "entry", 1)])
        self.assertEqual(kinds[0][0], "action")  # nothing of the typing before it
        self.assertGreater(doc["entries"][0]["answer_ms"], 0)
        self.assertEqual([(e["error"], e["file"], e["line"]) for e in doc["entries"] if e["kind"] == "error"],
                         [("TypeError", "uikit", 12), ("other", "other", 0)])
        self.assertLessEqual(doc["build"]["script"], doc["build"]["init"])
        self.assertLessEqual(doc["build"]["built"], doc["build"]["shown"])

    def test_diagnostics_survive_a_lost_connection_and_can_be_discarded(self):
        self.show([{"type": "text", "id": "x", "text": "{x}"},
                   {"type": "button", "id": "diag", "text": "Diagnostics", "diagnostics": True}], {"x": "one"})
        self.ff.click(uk("diag"))
        self.restart({"x": "two"}, meanwhile=lambda: self.assertTrue(self.ff.visible("#diagnostics")))
        self.ff.click(uk("diag"))  # the second click saves
        kinds = [e["kind"] for e in self.diagnostics()[1]["entries"]]
        self.assertIn("connection_lost", kinds)
        self.assertIn("message", kinds)  # the new init
        self.ff.click(uk("diag"))
        self.ff.click("#diagnostics wa-button:last-child")
        self.assertFalse(self.ff.js("return !!document.getElementById('diagnostics')"))
        time.sleep(0.3)
        self.assertEqual(list(self.ff.downloads.glob("uikit-diagnostics*")), [])

    # ---- messages of a browser extension (R14.9) ----

    BRIDGE = [{"type": "text", "id": "x", "text": "{x}"}, {"type": "button", "id": "go", "text": "Go", "on_click": "go"}]

    def show_bridge(self, **window):
        """The page notes every message it sees; the application answers "go" with one."""
        def setup(app):
            @app.on("go")
            def go(data):
                self.events.append(("go", data))
                app.post_message({"from": "app", "text": "answer"})
        self.show(self.BRIDGE, {"x": "one"}, setup, **window)
        self.ff.js("window.seen = []; addEventListener('message', (e) => seen.push(e.data?.from));")

    def seen(self, who):
        return self.ff.js("return window.seen.filter((x) => x === arguments[0]).length", who)

    def test_page_messages_both_ways(self):
        self.show_bridge(on_message="browser")
        data = {"from": "ext", "clientId": "c1", "list": [1, {"a": None}], "text": "ä <b>"}
        self.ff.js(f"window.postMessage({json.dumps(data)}, location.origin)")
        self.expect(("browser", data))
        self.ff.click(uk("go"))
        until(lambda: self.seen("app") == 1, "the page has the answer")
        self.ff.js("window.postMessage({from: 'ext', n: 2}, '*')")
        self.expect(("go", {}), ("browser", {"from": "ext", "n": 2}))  # the answer did not come back as an event

        other = Client(self.app.port)
        self.addCleanup(other.close)
        other.hello(self.app.token)
        other.send({"type": "event", "name": "go"})
        self.assertEqual(other.recv(), {"type": "message", "data": {"from": "app", "text": "answer"}})
        self.app.set("x", "later")
        until(lambda: self.ff.text(uk("x")) == "later", "the patch after it")
        self.assertEqual(self.seen("app"), 1)  # only the window that asked

    def test_page_messages_that_do_not_count(self):
        self.show_bridge(on_message="browser")
        self.ff.js("""
            for (const data of ['text', 7, null, [1], { big: 'ä'.repeat(8200) }]) window.postMessage(data, '*');
            const loop = {}; loop.loop = loop; window.postMessage(loop, '*');
            const frame = document.createElement('iframe');
            document.body.append(frame);
            const s = frame.contentDocument.createElement('script');
            s.textContent = "parent.postMessage({ from: 'frame' }, '*')";
            frame.contentDocument.body.append(s);""")
        until(lambda: self.seen("frame") == 1, "the message of the other window")
        self.ff.js("window.postMessage({from: 'ext'}, '*')")
        self.expect(("browser", {"from": "ext"}))

    def test_page_messages_need_the_template(self):
        self.show_bridge()
        self.ff.js("window.postMessage({from: 'ext'}, '*')")
        until(lambda: self.seen("ext") == 1, "the page's own message")
        self.ff.click(uk("go"))
        self.expect(("go", {}))
        self.app.set("x", "later")
        until(lambda: self.ff.text(uk("x")) == "later", "the patch after the answer")
        self.ff.js("window.postMessage({from: 'end'}, '*')")
        until(lambda: self.seen("end") == 1, "everything before it has arrived")
        self.assertEqual(self.seen("app"), 0)
        self.assertEqual(self.events, [])

    def test_last_page_message_is_sent_again_after_a_lost_connection(self):
        self.show_bridge(on_message="browser")
        self.ff.js("window.postMessage({n: 1}, '*')")
        self.expect(("browser", {"n": 1}))
        self.app.set_mode("dark")  # builds the window again on the same connection
        until(lambda: self.ff.js("return document.documentElement.classList.contains('wa-dark')"), "dark")
        self.ff.click(uk("go"))
        self.expect(("go", {}))  # and the message not again
        self.restart({"x": "two"})
        self.expect(("browser", {"n": 1}))
        self.restart({"x": "three"}, lambda: self.ff.js("window.postMessage({n: 2}, '*'); window.postMessage({n: 3}, '*')"))
        self.expect(("browser", {"n": 3}))

    # ---- Content-Security-Policy ----

    def catalog_under(self, policy):
        """Opens the catalog with this policy; returns the violations the browser reports, also later ones."""
        reports = set()

        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                report = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["csp-report"]
                reports.add((report["violated-directive"], report["blocked-uri"][:40]))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass

        receiver = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
        threading.Thread(target=receiver.serve_forever, daemon=True).start()
        self.addCleanup(receiver.server_close)
        self.addCleanup(receiver.shutdown)
        plain = BaseHTTPRequestHandler.end_headers

        def end_headers(handler):
            if not isinstance(handler, Receiver):
                handler.send_header("Content-Security-Policy",
                                    f"{policy}; report-uri http://127.0.0.1:{receiver.server_port}/")
            plain(handler)

        state = json.loads((ROOT / "catalog" / "state.json").read_text(encoding="utf-8"))
        patch = mock.patch.object(BaseHTTPRequestHandler, "end_headers", end_headers)
        patch.start()
        self.addCleanup(patch.stop)
        self.app = app = App(ROOT / "catalog" / "catalog.ui.json", state=state)
        app.on("*")(lambda name, data: None)
        app.rows("log")(lambda offset, count, sort: (0, []))
        app.start()
        self.addCleanup(app.close)
        self.ff.open(app)
        until(lambda: self.ff.js("return !!document.querySelector('#app > *')"), "the window is built")
        return reports

    def test_a_policy_too_strict_is_reported(self):
        """Without this the next test would also pass if no report ever arrived."""
        reports = self.catalog_under("default-src 'self'")
        until(lambda: reports, "a violation")

    def test_catalog_under_the_policy_of_the_readme(self):
        policy = re.search(r"^default-src .*$", (ROOT / "README.md").read_text(encoding="utf-8"), re.M)[0]
        reports = self.catalog_under(policy)
        for i, shown in enumerate(("wa-input", uk("devices", ".tabulator-row"), "canvas")):  # Inputs, Tables, Web only
            self.ff.click(f'wa-tab-group:not(wa-tab-group *) > wa-tab[panel="t{i}"]')
            until(lambda: self.ff.visible(shown), f"{shown} on tab {i}")
            if i == 1:  # the policy must let the browser save the file the page made
                self.ff.click(uk("export"))
                self.assertEqual(len(self.saved_csv("devices").splitlines()), len(self.app.get("devices")) + 1)
        self.app.set("ui.about_open", True)
        until(lambda: self.ff.visible("wa-dialog[open]"), "the dialog")
        self.app.notify("hi", "info")
        time.sleep(1)  # reports have no end that could be waited for
        self.assertEqual(reports, set())

    # ---- automatic accessibility check (R14.25) ----

    def axe(self, where):
        """What axe-core finds against WCAG 2.2 A and AA, one line per element."""
        source = (ROOT / "tests" / "vendor" / "axe" / "axe.min.js").read_text(encoding="utf-8")
        found = self.ff.call("WebDriver:ExecuteAsyncScript", {"args": [], "script": source + """;
            const done = arguments[arguments.length - 1];
            window.axe.run(document, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] })
              .then((r) => done({ checked: r.passes.length, bad: r.violations.flatMap((v) => v.nodes.map((n) =>
                `${v.id}: ${n.target.flat().join(' ')}: ${n.failureSummary.replace(/\\s+/g, ' ')}`)) }),
                (e) => done({ checked: 0, bad: [String(e)] }));"""})["value"]
        self.assertGreater(found["checked"], 5, where)
        return [f"{where}: {line}" for line in found["bad"]]

    def test_axe_finds_nothing_in_the_catalog(self):
        state = json.loads((ROOT / "catalog" / "state.json").read_text(encoding="utf-8"))
        for mode in ("light", "dark"):
            with self.subTest(mode=mode):
                self.app = app = App(ROOT / "catalog" / "catalog.ui.json", state=copy.deepcopy(state), mode=mode, lang="en")
                app.on("*")(lambda name, data: None)
                app.rows("log")(lambda offset, count, sort: (1, [{"id": 1, "time": "12:00", "level": "info", "msg": "m"}]))
                app.start()
                self.addCleanup(app.close)
                self.ff.open(app)
                tabs = 'wa-tab-group:not(wa-tab-group *) > wa-tab'
                until(lambda: self.ff.js("return document.querySelectorAll(arguments[0]).length", tabs), "the tabs")
                found = []
                for i in range(self.ff.js("return document.querySelectorAll(arguments[0]).length", tabs)):
                    self.ff.click(f'{tabs}[panel="t{i}"]')
                    until(lambda: self.ff.js("return document.querySelector(arguments[0]).active", f'{tabs}[panel="t{i}"]'), "the tab")
                    time.sleep(0.5)  # colours fade in, half faded ones have no contrast
                    found += self.axe(f"tab {i}")
                app.set("ui.about_open", True)
                self.ff.find("wa-dialog[open]")
                time.sleep(0.5)
                found += self.axe("dialog")
                self.assertEqual(found, [], "\n" + "\n".join(found))


if __name__ == "__main__":
    unittest.main()
