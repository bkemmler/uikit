"""Operates the designer like a user: real mouse and keyboard in a headless Firefox, checked
against the draft the server shows and the files it writes. Skipped without Firefox.
Run: python3 -m unittest discover -s tests -p 'test_designer_clicks.py'"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "designer"), str(ROOT / "python"), str(ROOT / "tests")]

import app as designer_app  # noqa: E402
from marionette import FIREFOX, Marionette, until  # noqa: E402

DOC = {"uikit": 1, "i18n": {"de": "de.json", "en": "en.json"}, "default_lang": "en","root": {"type": "window", "title": "T", "children": [
    {"type": "input", "id": "name", "label": "Name", "value": "{person.name}"},
    {"type": "row", "children": [
        {"type": "button", "id": "go", "text": "Go", "on_click": "go"},
        {"type": "text", "id": "hello", "text": "{person.name}"},
    ]},
    {"type": "table", "id": "list", "label": "List", "rows": "{rows}", "columns": [{"key": "a", "title": "A"}, {"key": "b", "title": "B"}]},
]}}
STATE = {"person": {"name": "Ada"}, "rows": [{"id": 1, "a": "x", "b": "y"}]}


@unittest.skipUnless(sys.platform == "linux", "click tests press the keys of Linux: Ctrl+A and Home do something else on macOS")
@unittest.skipUnless(FIREFOX, "firefox not installed")
class DesignerClickTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ff = Marionette(1400, 900)

    @classmethod
    def tearDownClass(cls):
        log = cls.ff.console.read_text(encoding="utf-8", errors="replace")
        cls.ff.close()
        errors = [line for line in log.splitlines() if line.startswith(("console.error", "JavaScript error: http"))
                  and "RSLoader" not in line]
        if errors:
            raise AssertionError("errors in the page's console:\n" + "\n".join(errors))

    def show(self, template=None, state=None):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        self.path = folder / "my.ui.json"
        self.path.write_text(template or json.dumps(DOC, indent=2) + "\n", encoding="utf-8")
        for lang in ("de", "en"):
            folder.joinpath(f"{lang}.json").write_text("{}", encoding="utf-8")
        folder.joinpath("my.state.json").write_text(json.dumps(STATE if state is None else state, indent=2) + "\n", encoding="utf-8")
        self.d = designer_app.Designer(self.path)
        self.d.start()
        self.addCleanup(self.d.close)
        self.ff.open(self.d)  # first: a new Firefox starts on a page of its own that has no frames to switch
        self.ff.call("WebDriver:SwitchToFrame", {"id": None})

    def ready(self):
        self.status("Preview shows")
        self.assertEqual(self.ff.texts("#problems .error"), [])
        self.in_preview(lambda: until(lambda: self.ff.js("return !!document.querySelector('.uk-pick #app > *')"), "the preview is built"))

    def in_preview(self, action):
        self.ff.call("WebDriver:SwitchToFrame", {"id": self.ff.find("#preview")})
        try:
            return action()
        finally:
            self.ff.call("WebDriver:SwitchToFrame", {"id": None})

    def status(self, text):
        until(lambda: text in (self.ff.text("#status") or ""), f"status {text!r}, got {self.ff.text('#status')!r}")

    def selected(self, caption):
        until(lambda: self.ff.text('#tree [aria-selected="true"]') == caption,
              f"selected {caption!r}, got {self.ff.text('#tree [aria-selected=true]')!r}")

    def children(self):
        return self.d.preview.template["root"]["children"]

    def shown(self, get, value):
        """The draft in the preview reaches this value."""
        def now():
            try:
                return get(self.children())
            except (LookupError, TypeError):
                return None
        until(lambda: now() == value, f"{value!r}, got {now()!r}")

    def item(self, number):
        return f"#tree li:nth-child({number})"

    def field(self, key):
        return f'#panel [data-key="{key}"]'

    def retype(self, key, text):
        self.ff.click(self.field(key))
        self.ff.press("Ctrl+A")
        self.ff.type(text)

    # ---- palette ----

    def test_every_palette_entry_gives_a_valid_draft_and_undo_goes_back(self):
        self.show(json.dumps({"uikit": 1, "root": {"type": "window", "title": "T", "children": []}}), {})
        self.ready()
        types = self.ff.texts("#palette button")
        self.assertEqual(len(types), 26)
        for number, name in enumerate(types):
            with self.subTest(name):
                if name == "tab":  # goes only into the tabs inserted just before
                    self.selected("tabs")
                else:
                    self.ff.js("document.querySelector('#tree li').click()")
                    self.selected("window T")
                self.ff.js("[...document.querySelectorAll('#palette button')][arguments[0]].click()", number)
                until(lambda: self.ff.text('#tree [aria-selected="true"]').split(" ")[0] == name, f"{name} is selected")
                until(lambda: name in json.dumps(self.d.preview.template), f"{name} is shown")
                self.status("Preview shows the current draft")
                self.assertEqual(self.ff.texts("#problems .error, #problems .warning"), [])
        for _ in types:
            self.ff.click("#undo")
        until(lambda: self.children() == [], "everything undone")
        self.assertTrue(self.ff.js("return document.getElementById('undo').disabled && document.getElementById('save').disabled"))
        self.ff.click("#redo")
        self.shown(lambda c: c[0]["type"], "column")

    # ---- selection, properties ----

    def test_click_in_the_preview_selects_and_the_panel_edits(self):
        self.show()
        self.ready()
        self.in_preview(lambda: self.ff.click('[data-uk="go"]'))
        self.selected("button Go")
        self.retype("root.children.1.children.0.text", "Start")
        self.ff.press("Tab")
        self.shown(lambda c: c[1]["children"][0]["text"], "Start")
        self.selected("button Start")
        self.assertIn(self.ff.js("return document.activeElement.dataset.key ?? ''"), self.ff.js(
            "return [...document.querySelectorAll('#panel [data-key]')].slice(1).map((n) => n.dataset.key)"))
        self.assertEqual(self.d.preview.template["root"]["children"][1]["children"][0]["on_click"], "go")
        self.ff.press("Ctrl+Z")
        self.shown(lambda c: c[1]["children"][0]["text"], "Go")
        self.ff.press("Ctrl+Y")
        self.shown(lambda c: c[1]["children"][0]["text"], "Start")
        outlined = self.in_preview(lambda: self.ff.js("return document.querySelector('[data-pick]')?.textContent.trim()"))
        self.assertEqual(outlined, "Start")

    def test_renaming_a_binding_reaches_every_place_and_the_test_data(self):
        self.show()
        self.ready()
        self.ff.click(self.item(2))
        self.retype("root.children.0.value", "person.first")
        self.ff.press("Enter")
        self.shown(lambda c: (c[0]["value"], c[1]["children"][1]["text"]), ("{person.first}", "{person.first}"))
        until(lambda: self.d.preview.state["person"] == {"first": "Ada"}, "test data renamed")

    def test_wrong_value_is_refused_in_the_field_and_not_saved(self):
        self.show()
        self.ready()
        before = self.path.read_bytes()
        self.ff.click(self.item(4))
        self.retype("root.children.1.children.0.on_click", "No Name")
        self.ff.press("Ctrl+S")
        self.status("Not saved")
        self.assertTrue(self.ff.visible("#panel [aria-invalid=true]"))
        self.assertEqual(self.path.read_bytes(), before)

    def test_columns_are_edited_as_a_list_right_after_typing(self):
        self.show()
        self.ready()
        self.ff.click(self.item(6))
        self.selected("table List")
        self.retype("root.children.2.label", "Log")  # still in the field: the click below must count
        self.ff.click(self.field("root.children.2.columns.add"))
        self.shown(lambda c: (c[2]["label"], [x["key"] for x in c[2]["columns"]]), ("Log", ["a", "b", "column1"]))
        until(lambda: self.d.preview.state["rows"][0].get("column1") == "", "test data for the new column")
        self.ff.click(self.field("root.children.2.columns.2.key"))  # the new entry is open
        self.ff.click(self.field("root.children.2.columns.0#"))
        self.ff.click(self.field("root.children.2.columns.0down"))
        self.shown(lambda c: [x["key"] for x in c[2]["columns"]], ["b", "a", "column1"])

    # ---- tree ----

    def test_tree_works_with_the_keyboard_alone(self):
        self.show()
        self.ready()
        self.ff.click(self.item(1))
        self.ff.press("ArrowDown")
        self.selected("input Name")
        self.ff.press("Alt+ArrowDown")
        self.shown(lambda c: [x["type"] for x in c], ["row", "input", "table"])
        self.selected("input Name")
        self.ff.press("Alt+ArrowRight")
        self.shown(lambda c: [x["type"] for x in c[0]["children"]], ["button", "text", "input"])
        self.selected("input Name")
        self.ff.press("Alt+ArrowLeft")
        self.shown(lambda c: [x["type"] for x in c], ["row", "input", "table"])
        self.selected("input Name")
        self.ff.press("Ctrl+D")
        self.shown(lambda c: [x["type"] for x in c], ["row", "input", "input", "table"])
        self.shown(lambda c: c[1]["value"] != c[2]["value"], True)
        self.ff.press("Delete")
        self.shown(lambda c: [x["type"] for x in c], ["row", "input", "table"])
        self.ff.press("Home")
        self.selected("window T")
        self.ff.press("Delete")
        self.status("cannot be deleted")

    def test_a_refusal_stays_when_the_answer_to_the_change_before_arrives(self):
        self.show()
        self.ready()
        count = "return performance.getEntriesByType('resource').filter((e) => e.name.endsWith('/api/draft')).length"
        before = self.ff.js(count)
        self.ff.js("document.querySelector('#palette button').click(); document.querySelector('#tree li').click();"
                   "document.getElementById('delete').click()")  # all before the server can answer
        until(lambda: self.ff.js(count) > before, "the answer")
        self.status("cannot be deleted")
        self.in_preview(lambda: until(lambda: self.ff.js("return !!document.querySelector('[data-pick]')"), "the answer is shown"))
        self.status("cannot be deleted")

    # ---- dragging ----

    def at(self, css, down=0.5, right=0.5, number=0):
        """A point of an element, as parts of its height and width."""
        x, y, w, h = self.ff.js("const r = document.querySelectorAll(arguments[0])[arguments[1]].getBoundingClientRect();"
                                "return [r.x, r.y, r.width, r.height]", css, number)
        return x + w * right, y + h * down

    def inside(self, css, down=0.5, right=0.5):
        """The same for an element in the preview, as a point of the whole window."""
        x, y = self.at("#preview", 0, 0)
        dx, dy = self.in_preview(lambda: self.at(css, down, right))
        return x + dx, y + dy

    def palette(self, name):
        return self.at("#palette button", number=self.ff.texts("#palette button").index(name))

    def drag(self, *points):
        """Drags and waits for the hint that it can be dropped here, then releases."""
        (x, y), *_ = points
        self.ff.pull(points[0], (x + 4, y + 8), *points[1:])
        self.status("Drop it here")
        self.ff.release()

    def types(self, value, get=lambda c: c):
        self.shown(lambda c: [x["type"] for x in get(c)], value)

    def test_dragging_in_the_list(self):
        self.show()
        self.ready()
        self.ff.pull(self.at(self.item(2)), self.at(self.item(3)), self.at(self.item(6), 0.9))
        until(lambda: self.ff.js("return document.querySelector('[data-drop=after]')?.textContent") == "table List", "the line")
        self.assertEqual(self.ff.texts("[data-drop]"), ["table List"])
        self.in_preview(lambda: until(lambda: self.ff.visible("#uk-drop"), "the line in the preview"))
        self.ff.release()
        self.types(["row", "table", "input"])
        self.selected("input Name")
        self.assertEqual(self.ff.texts("[data-drop]"), [])
        self.in_preview(lambda: until(lambda: not self.ff.visible("#uk-drop"), "no line any more"))
        self.ready()
        self.drag(self.at(self.item(6)), self.at(self.item(2)))  # on the row: into it
        self.types(["button", "text", "input"], lambda c: c[0]["children"])
        self.ff.press("Ctrl+Z")
        self.types(["row", "table", "input"])
        self.drag(self.palette("checkbox"), self.at(self.item(2), 0.9))  # between the row and its first child
        self.types(["checkbox", "button", "text"], lambda c: c[0]["children"])

    def test_dragging_that_changes_nothing(self):
        self.show()
        self.ready()
        before = self.ff.js("return document.getElementById('undo').disabled")
        self.ff.pull(self.at(self.item(2)), self.at(self.item(3)), self.at(self.item(6)))
        self.status("Drop it here")
        self.ff.press("Escape")
        self.status("Nothing changed")
        self.ff.release()
        self.ff.pull(self.at(self.item(3)), self.at(self.item(4)), self.at(self.item(5)))
        self.status("It stays where it is")
        self.ff.release()
        self.ff.pull(self.palette("tab"), self.at(self.item(1)), self.at(self.item(3)))
        self.status('only goes into "tabs"')
        self.ff.release()
        self.assertTrue(before and self.ff.js("return document.getElementById('undo').disabled"))
        self.ff.click(self.item(4))  # the next click counts again
        self.selected("button Go")

    def test_dragging_into_and_inside_the_preview(self):
        self.show()
        self.ready()
        self.drag(self.palette("checkbox"), self.inside('[data-uk="go"]', right=0.2))
        self.types(["checkbox", "button", "text"], lambda c: c[1]["children"])
        self.ready()
        self.drag(self.inside('[data-uk="go"]'), self.inside('[data-uk="name"]', 0.1))
        self.types(["button", "input", "row", "table"])
        self.selected("button Go")
        self.ready()
        self.drag(self.at(self.item(2)), self.inside('[data-uk="list"]', 0.01))
        self.types(["input", "row", "button", "table"])
        self.ready()
        self.drag(self.inside('[data-uk="go"]'), self.at(self.item(2), 0.1))  # out of the preview into the list
        self.types(["button", "input", "row", "table"])
        self.ff.press("Delete")  # the keyboard works on it at once
        self.types(["input", "row", "table"])

    # ---- edit, try ----

    def test_try_works_like_the_application_and_edit_does_not(self):
        self.show()
        self.ready()
        events = []
        self.d.preview.on("go")(lambda data: events.append("go"))
        self.in_preview(lambda: self.ff.click('[data-uk="go"]'))
        self.selected("button Go")
        self.assertEqual(events, [])
        self.ff.click("#try")
        self.in_preview(lambda: until(lambda: self.ff.js(
            "return !!document.querySelector('#app > *') && !document.querySelector('.uk-pick')"), "the preview starts again"))
        self.in_preview(lambda: self.ff.click('[data-uk="go"]'))
        until(lambda: events == ["go"], "the event arrives")
        self.ff.click("#edit")
        self.ready()

    def test_selected_dialog_opens_and_the_application_notices_nothing(self):
        self.show(json.dumps({"uikit": 1, "root": {"type": "window", "title": "T", "on_blur": "left", "children": [
            {"type": "text", "id": "behind", "text": "Behind"},
            {"type": "dialog", "id": "about", "title": "About", "open": "{open}", "on_close": "closed", "children": [
                {"type": "text", "id": "inside", "text": "Inside"}]},
        ]}}), {"open": False})
        self.ready()
        events = []
        for name in ("left", "closed"):
            self.d.preview.on(name)(lambda data, name=name: events.append(name))
        inside = "return !!document.querySelector('[data-uk=inside]')?.checkVisibility()"
        self.in_preview(lambda: self.assertFalse(self.ff.js(inside)))
        self.ff.click(self.item(3))
        self.selected("dialog About")
        self.in_preview(lambda: until(lambda: self.ff.js(inside), "the dialog opens"))
        self.in_preview(lambda: self.ff.click('[data-uk="inside"]'))
        self.selected("text Inside")
        self.ff.click(self.item(2))
        self.in_preview(lambda: until(lambda: not self.ff.js(inside), "the dialog closes"))
        self.assertEqual((events, self.d.preview.state), ([], {"open": False}))

    def test_language_can_go_back_to_default(self):
        self.show()
        self.ready()
        for value in ("de", ""):
            self.ff.js("const s = document.getElementById('lang'); s.value = arguments[0]; s.dispatchEvent(new Event('change'))", value)
            until(lambda: (self.d.preview.lang or "") == value, f"language {value!r}")
        self.assertIn("de-CH", self.ff.js("return [...document.getElementById('region').options].map((o) => o.value)"))
        for value in ("de-CH", ""):
            self.ff.js("const s = document.getElementById('region'); s.value = arguments[0]; s.dispatchEvent(new Event('change'))", value)
            until(lambda: (self.d.preview.region or "") == value, f"region {value!r}")

    # ---- start page, start script ----

    def test_from_the_start_page_to_a_start_script(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        folder.joinpath("old.ui.json").write_text(json.dumps(
            {"uikit": 1, "root": {"type": "window", "title": "Old", "children": []}}), encoding="utf-8")
        self.d = designer_app.Designer(folder)
        self.d.start()
        self.addCleanup(self.d.close)
        self.ff.call("WebDriver:SwitchToFrame", {"id": None})
        self.ff.open(self.d)
        until(lambda: self.ff.visible("#new-name"), "the start page")
        self.assertFalse(self.ff.visible("header") or self.ff.visible("main"))
        self.assertEqual(self.ff.texts("#files-list button"), ["old.ui.json"])
        self.ff.type("old")  # the name has the focus
        self.ff.press("Enter")
        self.status("exists already")
        self.ff.press("Ctrl+A")
        self.ff.type("My form")
        self.ff.click("#start input[value=form]")
        self.ff.click("#start [type=submit]")
        until(lambda: self.ff.text("#name") == "My form.ui.json", "the editor")
        self.ready()
        self.ff.click("#script")
        self.status("Save first")
        self.ff.click("#save")
        self.status("Saved")
        self.assertTrue(self.ff.js("return document.getElementById('save').disabled"))
        self.assertTrue((folder / "My form.ui.json").exists() and (folder / "My form.state.json").exists())

        self.ff.click("#script")
        until(lambda: self.ff.visible("#dialog"), "the dialog")
        self.assertIn("was written", self.ff.text("#dialog-text"))
        script = folder / "Start-MyForm.ps1"
        self.assertEqual(self.ff.text("#dialog-code"), f'pwsh -NoProfile -File "{script}"')
        before = script.read_bytes()
        self.ff.press("Escape")
        until(lambda: not self.ff.visible("#dialog"), "closed")

        self.ff.js("[...document.querySelectorAll('#palette button')].find((b) => b.textContent === 'button').click()")
        self.status("Preview shows the current draft")
        self.ff.click(self.item(1))
        self.ff.js("document.querySelector('#tree li:last-child').click()")
        until(lambda: self.ff.text('#tree [aria-selected="true"]').startswith("button"), "the new button")
        new = next(e["on_click"] for e, _p, _q in designer_app.check.elements(self.d.preview.template["root"])
                   if e["type"] == "button" and e["on_click"] not in ("form.save", "form.cancel"))
        self.ff.click("#save")
        self.status(f"does not answer yet: {new}")
        self.ff.click("#script")
        until(lambda: self.ff.visible("#dialog"), "the dialog")
        self.assertIn(f"$app.On('{new}', {{", self.ff.text("#dialog-code"))
        self.ff.press("Escape")
        self.assertEqual(script.read_bytes(), before)

        self.ff.click("#files")
        until(lambda: self.ff.texts("#files-list button") == ["My form.ui.json", "old.ui.json"], "both templates")
        self.ff.click("#files-list li:last-child button")
        until(lambda: self.ff.text("#name") == "old.ui.json", "the other template")
        self.ready()

    @unittest.skipUnless(shutil.which("pwsh"), "needs PowerShell 7")
    def test_a_form_from_a_script(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        folder.joinpath("Get-Report.ps1").write_text(
            "[CmdletBinding(DefaultParameterSetName = 'Site')]param([Parameter(ParameterSetName = 'Site')][string]$Url,\n"
            "[Parameter(ParameterSetName = 'All')][switch]$All, [scriptblock]$Filter)\nRead-Host 'x'", encoding="utf-8")
        folder.joinpath("Get-Report.state.json").write_text("mine", encoding="utf-8")
        self.d = designer_app.Designer(folder)
        self.d.start()
        self.addCleanup(self.d.close)
        self.ff.call("WebDriver:SwitchToFrame", {"id": None})
        self.ff.open(self.d)
        until(lambda: self.ff.visible("#from-script"), "the start page")
        self.ff.js("document.getElementById('from-script').focus()")
        self.ff.press("ArrowDown")
        until(lambda: self.ff.visible("#script-name"), "the script was read")
        self.assertEqual(self.ff.js("return document.getElementById('script-name').value"), "Get-Report")
        notes = " ".join(self.ff.texts("#start .notes li"))
        self.assertIn("Filter [scriptblock]", notes)
        self.assertIn("Read-Host (line 3)", notes)
        self.ff.click("#start input[value=All]")
        create = "#script-name ~ button"
        self.ff.click(create)
        until(lambda: self.question(), "the question")
        self.assertIn("Get-Report.state.json exists already", self.question())
        self.ff.call("WebDriver:DismissAlert", {})
        self.assertFalse((folder / "Get-Report.ui.json").exists())
        self.ff.click(create)
        until(lambda: self.question(), "the question")
        self.ff.call("WebDriver:AcceptAlert", {})
        until(lambda: self.ff.text("#name") == "Get-Report.ui.json", "the editor")
        self.ready()
        self.assertEqual(self.d.preview.state["form"], {"All": False})

    @unittest.skipUnless(shutil.which("pwsh"), "needs PowerShell 7")
    def test_a_form_from_a_script_remembers_and_resets(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        folder.joinpath("tool.ps1").write_text(
            "param([string]$Site = 'none', [securestring]$Pin, [switch]$WhatIf)\n'ran'\n"
            "foreach ($n in 10, 9, 100) { [pscustomobject]@{ Name = \"n$n\"; Size = $n } }", encoding="utf-8")
        self.d = designer_app.Designer(folder)
        self.d.start()
        self.addCleanup(self.d.close)
        self.d.from_script("tool.ps1", "tool")
        self.ff.call("WebDriver:SwitchToFrame", {"id": None})
        note = "[...document.querySelectorAll('.uk-text')].some((n) => n.checkVisibility() && n.textContent.startsWith('Values of the last run'))"
        field, pin = "wa-input:not([type=password])", "wa-input[type=password]"

        def window():
            proc = subprocess.Popen([shutil.which("pwsh"), "-NoProfile", "-File", str(folder / "Start-Tool.ps1"), "-NoBrowser",
                                     "-LogPath", str(folder / "x.log")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")
            self.addCleanup(proc.stdout.close)
            self.addCleanup(proc.wait)
            self.addCleanup(proc.kill)
            url = next(line for line in proc.stdout if line.startswith("Open in the browser: ")).split(": ", 1)[1].strip()
            self.ff.call("WebDriver:Navigate", {"url": url})
            until(lambda: self.ff.visible(field), "the form")
            return proc

        def value(css):
            return self.ff.js("return document.querySelector(arguments[0]).value", css)

        def button(text):
            self.ff.js("for (const b of document.querySelectorAll('wa-button')) b.classList.toggle('wanted', b.textContent.trim() === arguments[0])", text)
            self.ff.click(".wanted")

        def write(css, text):
            self.ff.click(css)
            self.ff.press("Ctrl+A")
            self.ff.type(text)

        proc = window()
        self.assertEqual((value(field), self.ff.js(f"return {note}")), ("none", False))
        write(field, "Bonn")
        write(pin, "1234")
        button("Start")
        until(lambda: "Done." in self.ff.texts(".uk-text"), "the run")
        until(lambda: (folder / "tool.last.json").exists(), "the file")
        self.assertEqual(json.loads((folder / "tool.last.json").read_text(encoding="utf-8")), {"Site": "Bonn"})

        # the window has jumped to the objects of the script
        def cells(column):
            return self.ff.js("return [...document.querySelectorAll('.tabulator-cell')].filter((c) => c.checkVisibility() && "
                              "c.getAttribute('tabulator-field') === arguments[0]).map((c) => c.textContent)", column)

        until(lambda: cells("c2") == ["10", "9", "100"], "the result")
        for want in (["9", "10", "100"], ["100", "10", "9"]):
            self.ff.js("for (const h of document.querySelectorAll('.tabulator-col')) h.classList.toggle('wanted-col', "
                       "h.getAttribute('tabulator-field') === 'c2')")
            self.ff.click(".wanted-col")
            until(lambda: cells("c2") == want, f"sorted {want}")
        self.ff.js("[...document.querySelectorAll('wa-input')].find((i) => i.label === 'Filter' || i.textContent.includes('Filter')).id = 'filter'")
        self.ff.click("#filter")
        self.ff.type("n9")
        until(lambda: cells("c1") == ["n9"], "the filter")

        write(pin, "1234")
        button("Show command")
        area = "wa-dialog[open] wa-textarea"
        until(lambda: self.ff.visible(area), "the command")
        self.assertTrue(value(area).endswith("tool.ps1' -Site 'Bonn' -Pin (Read-Host 'Pin' -AsSecureString) -WhatIf"), value(area))
        button("Close")
        until(lambda: not self.ff.visible(area), "the dialog is closed")
        self.assertEqual(value(pin), "")
        proc.kill()
        proc.wait()

        window()
        until(lambda: value(field) == "Bonn", "the remembered value")
        self.assertTrue(self.ff.js(f"return {note}"))
        write(pin, "1234")
        button("Reset")
        until(lambda: value(field) == "none", "the default")
        self.assertEqual((value(pin), self.ff.js(f"return {note}")), ("", False))
        until(lambda: not (folder / "tool.last.json").exists(), "the file is gone")

    @unittest.skipUnless(shutil.which("pwsh"), "needs PowerShell 7")
    def test_a_form_from_a_script_with_a_follow_up(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        folder.joinpath("list.ps1").write_text(
            "foreach ($n in 'a1', 'a2', 'b1') { [pscustomobject]@{ Url = $n; Seen = [datetime]($n[0] -eq 'a' ? '2026-12-26 14:05:09' : '2026-01-02') } }",
            encoding="utf-8")
        folder.joinpath("set.ps1").write_text(
            "param([Parameter(Mandatory)][string]$Url, [switch]$DebugMode)\nif ($Url -eq 'a2') { throw 'no' }", encoding="utf-8")
        self.d = designer_app.Designer(folder)
        self.d.start()
        self.addCleanup(self.d.close)
        self.ff.call("WebDriver:SwitchToFrame", {"id": None})
        self.ff.open(self.d)
        until(lambda: self.ff.visible("#from-script"), "the start page")
        self.ff.js("document.getElementById('from-script').focus()")
        self.ff.press("ArrowDown")
        until(lambda: self.ff.visible("#script-name"), "the script was read")
        self.ff.js("document.getElementById('follow-script').focus()")
        self.ff.press("ArrowDown")
        until(lambda: self.ff.js("return document.getElementById('status').textContent") == "set.ps1 was read. It was not run.",
              "the follow-up script was read")
        self.ff.click("#script-name ~ button")
        until(lambda: self.ff.text("#name") == "list.ui.json", "the editor")
        self.ready()

        self.ff.call("WebDriver:SwitchToFrame", {"id": None})
        start = folder / "Start-List.ps1"
        start.write_text(start.read_text(encoding="utf-8").replace("= New-UikitApp ", "= New-UikitApp -Region de-DE "), encoding="utf-8")
        proc = subprocess.Popen([shutil.which("pwsh"), "-NoProfile", "-File", str(start), "-NoBrowser",
                                 "-LogPath", str(folder / "x.log")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        url = next(line for line in proc.stdout if line.startswith("Open in the browser: ")).split(": ", 1)[1].strip()
        self.ff.call("WebDriver:Navigate", {"url": url})

        def click(tag, text):
            self.ff.js("for (const b of document.querySelectorAll('.wanted')) b.classList.remove('wanted');"
                       "[...document.querySelectorAll(arguments[0])].find((b) => b.checkVisibility() && b.textContent.trim() === arguments[1])"
                       ".classList.add('wanted')", tag, text)
            self.ff.click(".wanted")

        def shows(text):
            until(lambda: text in self.ff.js("return [...document.querySelectorAll('.uk-text')].filter((n) => n.checkVisibility())"
                                             ".map((n) => n.textContent)"), text)

        def cells(column):
            return self.ff.js("return [...document.querySelectorAll('.tabulator-cell')].filter((c) => c.checkVisibility() && "
                              "c.getAttribute('tabulator-field') === arguments[0]).map((c) => c.querySelector('input')?.checked ?? c.textContent)",
                              column)

        until(lambda: self.ff.visible("wa-button"), "the form")
        click("wa-button", "Start")
        shows("0 of 3 ticked")
        self.ff.click(".tabulator-row:nth-child(3) .tabulator-cell[tabulator-field=tick] input")
        shows("1 of 3 ticked")
        self.ff.click("wa-tab-group wa-input")
        self.assertEqual(cells("c2"), ["26.12.2026 14:05"] * 2 + ["02.01.2026 00:00"])
        self.ff.type("26.12")  # what is seen, not the neutral value the script has
        until(lambda: cells("c1") == ["a1", "a2"], "the filter")
        click("wa-button", "Tick shown")
        shows("3 of 3 ticked")
        click("wa-tab", "Follow-up")
        until(lambda: self.ff.visible("wa-tab-group wa-select"), "the tab")
        self.assertEqual(self.ff.js("const s = document.querySelector('wa-tab-group wa-select');"
                                    "return [...s.querySelectorAll('wa-option')].find((o) => o.value === s.value).textContent.trim()"), "Url")
        click("wa-button", "Start follow-up")
        shows("Dry run: 2 ok, 1 failed.")
        shows("3 of 3 ticked")

        click("wa-tab", "Follow-up")
        until(lambda: self.ff.visible("wa-tab-group wa-select"), "the tab")
        self.ff.click("wa-tab-group wa-switch")
        click("wa-button", "Start follow-up")
        until(lambda: self.ff.visible("wa-dialog[open] .tabulator-cell"), "the question")
        shows("Calls of the script: 3, one per ticked row.")
        self.assertEqual(cells("first"), ["a1 | a2 | b1"])
        click("wa-dialog[open] wa-button", "Run")
        shows("Follow-up: 2 ok, 1 failed.")
        shows("1 of 3 ticked")
        self.assertEqual((cells("tick"), cells("status")), ([False, True], ["Done", "Failed: no"]))

    @unittest.skipUnless(shutil.which("pwsh"), "needs PowerShell 7")
    def test_a_form_from_a_script_compares_two_results(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        folder.joinpath("list.ps1").write_text(
            "param([switch]$Later)\n$size = if ($Later) { 12 } else { 10 }\n"
            "foreach ($n in 'a', 'b', $(if ($Later) { 'd' } else { 'c' })) { [pscustomobject]@{ Kind = 'x'; Url = $n; Size = $n -eq 'b' ? $size : 1 } }",
            encoding="utf-8")
        self.d = designer_app.Designer(folder)
        self.d.start()
        self.addCleanup(self.d.close)
        self.d.from_script("list.ps1", "list")
        self.ff.call("WebDriver:SwitchToFrame", {"id": None})
        proc = subprocess.Popen([shutil.which("pwsh"), "-NoProfile", "-File", str(folder / "Start-List.ps1"), "-NoBrowser",
                                 "-LogPath", str(folder / "x.log")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        url = next(line for line in proc.stdout if line.startswith("Open in the browser: ")).split(": ", 1)[1].strip()
        self.ff.call("WebDriver:Navigate", {"url": url})

        def click(tag, text):
            self.ff.js("for (const b of document.querySelectorAll('.wanted')) b.classList.remove('wanted');"
                       "[...document.querySelectorAll(arguments[0])].find((b) => b.checkVisibility() && b.textContent.trim() === arguments[1])"
                       ".classList.add('wanted')", tag, text)
            self.ff.click(".wanted")

        def shows(text):
            until(lambda: any(text in t for t in self.ff.js("return [...document.querySelectorAll('.uk-text')]"
                                                            ".filter((n) => n.checkVisibility()).map((n) => n.textContent)")), text)

        def cells(column):
            return self.ff.js("return [...document.querySelectorAll('.tabulator-cell')].filter((c) => c.checkVisibility() && "
                              "c.getAttribute('tabulator-field') === arguments[0]).map((c) => c.textContent.trim())", column)

        until(lambda: self.ff.visible("wa-button"), "the form")
        click("wa-button", "Start")
        until(lambda: cells("c2") == ["a", "b", "c"], "the result")
        self.assertEqual(cells("change"), [])
        click("wa-button", "Keep for comparison")
        until(lambda: self.ff.visible("wa-dialog[open] wa-select"), "the dialog")
        until(lambda: self.ff.js("const s = document.querySelector('wa-dialog[open] wa-select');"
                                 "return [...s.querySelectorAll('wa-option')].find((o) => o.value === s.value)?.textContent.trim()") == "Url", "the key")
        click("wa-dialog[open] wa-button", "Keep")
        shows("0 new, 0 removed, 0 changed.")
        until(lambda: not self.ff.visible("wa-dialog[open]"), "the dialog is closed")

        click("wa-tab", "Log")
        self.ff.click("wa-switch")
        click("wa-button", "Start")
        shows("1 new, 1 removed, 1 changed.")
        until(lambda: cells("change") == ["", "Size: 10 \u2192 12", "New", "Removed"], "the changes")
        self.assertEqual(cells("c2"), ["a", "b", "d", "c"])
        self.ff.click("wa-tab-group wa-switch")
        until(lambda: cells("c2") == ["b", "d", "c"], "only the changes")

        click("wa-button", "Keep for comparison")
        until(lambda: self.ff.visible("wa-dialog[open] wa-select"), "the dialog")
        click("wa-dialog[open] wa-button", "Delete kept result")
        until(lambda: cells("c2") == ["a", "b", "d"], "the plain result")
        self.assertEqual(cells("change"), [])
        self.assertFalse((folder / "list.compare.json").exists())

    @unittest.skipUnless(shutil.which("pwsh"), "needs PowerShell 7")
    def test_a_form_from_a_script_browses_for_a_file(self):
        folder = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, folder, True)
        folder.joinpath("list.ps1").write_text("param([string]$CsvPath, [string]$Name)\n\"got $CsvPath\"", encoding="utf-8")
        data = folder / "data"
        (data / "sub").mkdir(parents=True)
        (data / "a.csv").touch()
        (data / "sub" / "b.csv").touch()
        self.d = designer_app.Designer(folder)
        self.d.start()
        self.addCleanup(self.d.close)
        self.d.from_script("list.ps1", "list")
        self.ff.call("WebDriver:SwitchToFrame", {"id": None})
        proc = subprocess.Popen([shutil.which("pwsh"), "-NoProfile", "-File", str(folder / "Start-List.ps1"), "-NoBrowser",
                                 "-LogPath", str(folder / "x.log")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        url = next(line for line in proc.stdout if line.startswith("Open in the browser: ")).split(": ", 1)[1].strip()
        self.ff.call("WebDriver:Navigate", {"url": url})

        def buttons(text):
            return self.ff.js("for (const b of document.querySelectorAll('.wanted')) b.classList.remove('wanted');"
                              "const all = [...document.querySelectorAll('wa-button')].filter((b) => b.checkVisibility() && "
                              "b.textContent.trim() === arguments[0]); all[0]?.classList.add('wanted'); return all.length", text)

        def click(text):
            until(lambda: buttons(text), text)
            self.ff.click(".wanted")

        def names():
            return self.ff.js("return [...document.querySelectorAll('wa-dialog[open] .tabulator-cell[tabulator-field=name]')]"
                              ".map((c) => c.textContent.trim())")

        def entry(row):
            return f"wa-dialog[open] .tabulator-row:nth-child({row}) .tabulator-cell[tabulator-field=name]"

        def value(css):
            return self.ff.js("return document.querySelector(arguments[0]).value", css)

        def closed():
            until(lambda: not self.ff.visible("wa-dialog[open]"), "the dialog is closed")

        until(lambda: self.ff.visible("wa-input"), "the form")
        until(lambda: buttons("Browse"), "the button")
        self.assertEqual(buttons("Browse"), 1)
        self.ff.click("wa-input")
        self.ff.type(str(data))
        click("Browse")
        until(lambda: names() == ["sub", "a.csv"], "the folder that was typed")
        self.ff.click(entry(2))
        until(lambda: value("wa-dialog[open] wa-input") == "a.csv", "the name")
        self.ff.click(entry(1), count=2)
        until(lambda: names() == ["b.csv"], "the folder inside")
        self.assertEqual(value("wa-dialog[open] wa-input") or "", "")
        self.ff.click(entry(1), count=2)
        closed()
        until(lambda: value("wa-input") == str(data / "sub" / "b.csv"), "the path in the form")

        click("Browse")
        until(lambda: names() == ["b.csv"], "the same folder again")
        click("Up")
        until(lambda: names() == ["sub", "a.csv"], "the folder above")
        self.ff.click("wa-dialog[open] wa-input")
        self.ff.type("new.csv")
        self.ff.press("Enter")
        closed()
        until(lambda: value("wa-input") == str(data / "new.csv"), "the new path in the form")
        click("Browse")
        until(lambda: names() == ["sub", "a.csv"], "the folder of the new file")
        click("Back")
        closed()
        self.assertEqual(value("wa-input"), str(data / "new.csv"))
        click("Start")
        until(lambda: f"got {data / 'new.csv'}" in self.ff.text("body"), "the script got the path")

    def test_bindings_follow_into_a_list(self):
        self.show(json.dumps({"uikit": 1, "root": {"type": "window", "title": "T", "children": [
            {"type": "repeat", "items": "{people}", "children": [{"type": "column", "children": [{"type": "text", "text": "{.name}"}]}]},
            {"type": "text", "text": "{city}"},
        ]}}), {"people": [{"name": "Ada"}], "city": "Bonn"})
        self.ready()
        self.ff.click(self.item(5))
        self.ff.press("Alt+ArrowRight")
        self.status("{city} is now {.city}. Preview shows")
        self.assertEqual(self.d.preview.state, {"people": [{"name": "Ada", "city": "Bonn"}]})
        self.ff.press("Ctrl+Z")
        until(lambda: self.d.preview.state == {"people": [{"name": "Ada"}], "city": "Bonn"}, "undone")

    @unittest.skipUnless(shutil.which("pwsh"), "needs PowerShell 7")
    def test_run_asks_once_shows_the_output_and_stops(self):
        self.show()
        self.ready()
        script = self.path.with_name("Start-My.ps1")
        self.ff.click(self.item(2))
        self.ff.press("Alt+ArrowDown")
        self.ready()
        before = self.path.read_bytes()
        self.ff.click("#run")
        until(lambda: self.question(), "the question")
        self.assertIn("save the template and the test data and write the start script Start-My.ps1", self.question())
        self.ff.call("WebDriver:DismissAlert", {})
        until(lambda: not self.ff.js("return document.getElementById('run').disabled"), "back in the page")
        self.assertEqual((self.path.read_bytes(), script.exists()), (before, False))

        script.write_text("Write-Output 'hello'\nStart-Sleep 60\n", encoding="utf-8")  # opens no browser
        self.ff.click("#run")
        until(lambda: self.question(), "the question")
        self.assertNotIn("Start-My.ps1", self.question())
        self.ff.call("WebDriver:AcceptAlert", {})
        until(lambda: self.ff.visible("#output") and "hello" in self.ff.text("#output-lines"), "the output")
        self.assertNotEqual(self.path.read_bytes(), before)
        self.ff.press("Escape")
        until(lambda: not self.ff.visible("#output"), "closed")
        self.ff.click("#run")  # nothing unsaved: no question, the same script
        until(lambda: self.ff.visible("#output") and "is running" in self.ff.text("#output-text"), "still running")
        self.ff.click("#output-stop")
        until(lambda: "has ended" in self.ff.text("#output-text"), "stopped")

    def test_hand_over_shows_the_files_and_writes_the_zip_file(self):
        self.show()
        self.ready()
        self.ff.click("#package")
        self.status("No package: There is no start script yet")
        self.path.with_name("Start-My.ps1").write_text("$library = '../x'\n", encoding="utf-8")
        target = self.path.with_name("My.zip")
        self.ff.click("#package")
        until(lambda: self.ff.visible("#handover"), "the dialog")
        self.assertIn("my.ui.json", self.ff.text("#handover-files"))
        self.assertIn("uikit library", self.ff.text("#handover-files"))
        self.assertEqual((self.ff.text("#handover-write"), target.exists()), ("Write zip file", False))
        self.ff.click("#handover-write")
        self.status("My.zip written")
        self.assertFalse(self.ff.visible("#handover"))
        self.assertTrue(target.exists())

        target.write_bytes(b"other")
        self.ff.click("#package")
        until(lambda: self.ff.text("#handover-write") == "Replace zip file", "the dialog")
        self.assertIn("will be replaced", self.ff.text("#handover-note"))
        self.ff.press("Escape")
        until(lambda: not self.ff.visible("#handover"), "closed")
        self.assertEqual(target.read_bytes(), b"other")

        self.ff.click(self.item(2))
        self.ff.press("Alt+ArrowDown")
        self.ready()
        self.ff.click("#package")
        self.status("Save first")

    def question(self):
        try:
            return self.ff.call("WebDriver:GetAlertText", {})["value"]
        except Exception:  # none open yet
            return ""

    # ---- text, saving ----

    def test_save_keeps_the_formatting_and_takes_the_open_field(self):
        text = '{ "uikit": 1,\n\n  "root": {"type":"window", "title":"T",\n    "children": [ {"type":"text","text":"a"} ] } }\n'
        self.show(text, {})
        self.ready()
        self.ff.click(self.item(2))
        self.retype("root.children.0.text", "b")
        self.ff.press("Ctrl+S")
        self.status("Saved")
        self.assertEqual(self.path.read_text(encoding="utf-8"), text.replace('"a"', '"b"'))
        self.assertTrue(self.ff.js("return document.getElementById('save').disabled"))

    def test_broken_text_opens_the_editor_and_typing_repairs_it(self):
        self.show("{ broken")
        self.status("last draft without errors")
        self.assertTrue(self.ff.visible("#text"))
        self.ff.js("[...document.querySelectorAll('#palette button')][0].click()")
        self.status("First correct the text")
        self.ff.click("#editor .view-lines")
        self.ff.press("Ctrl+A")
        self.ff.press("Delete")
        self.ff.press("Ctrl+Z")
        until(lambda: "broken" in self.ff.text("#editor .view-lines"), "undone in the text editor")
        self.assertTrue(self.ff.js("return document.getElementById('save').disabled"))

    def test_text_and_dividers(self):
        self.show()
        self.ready()
        self.assertFalse(self.ff.visible("#text"))
        self.ff.click("#toggle")
        self.assertTrue(self.ff.visible("#text"))
        for area in ("side", "text", "panel"):
            with self.subTest(area):
                width = f"return document.getElementById('{area}').offsetWidth"
                before = self.ff.js(width)
                self.ff.js(f"document.querySelector('.divider[aria-controls={area}]').focus()")
                self.ff.press("ArrowLeft" if area == "panel" else "ArrowRight")
                until(lambda: self.ff.js(width) == before + 16, "wider by one step")
        self.ff.click("#toggle")
        self.assertFalse(self.ff.visible("#text"))


if __name__ == "__main__":
    unittest.main()
