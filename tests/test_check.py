"""Self-test for the check command (python/uikit/check.py). Run: python3 -m unittest discover tests"""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
from uikit import check as uc  # noqa: E402

CATALOG = ROOT / "catalog"
SCHEMA = uc.load_schema("template.schema.json")
DOC = json.loads((CATALOG / "catalog.ui.json").read_text(encoding="utf-8"))
STATE = json.loads((CATALOG / "state.json").read_text(encoding="utf-8"))


def check(doc, **kw):
    return uc.check_template(doc, CATALOG, SCHEMA, **kw)


def broken():
    return copy.deepcopy(DOC)


class Schemas(unittest.TestCase):
    def test_unknown_keyword_is_refused(self):
        with self.assertRaises(ValueError):
            uc.lint_schema({"properties": {"a": {"minLength": 1}}})

    def test_const_is_type_strict(self):
        self.assertTrue(uc.validate({"const": 1}, True, {}))


class Catalog(unittest.TestCase):
    def test_web_with_state_passes(self):
        self.assertEqual(check(DOC, state=STATE), [])

    def test_native_lists_exactly_the_web_only_elements(self):
        errs = check(DOC, target="native")
        self.assertEqual(sorted(e.split(": ")[1].split()[0] for e in errs), ["chart", "chart", "embed", "tree"])

    def test_shows_every_element(self):
        used = {el["type"] for el, _, _ in uc.elements(DOC["root"])}
        known = {d["properties"]["type"]["const"] for n, d in SCHEMA["$defs"].items() if n.startswith("el_")}
        self.assertEqual(known - used, set())

    def test_languages_have_the_same_keys(self):
        de, en = (json.loads((CATALOG / "i18n" / f).read_text(encoding="utf-8")) for f in ("de.json", "en.json"))
        self.assertEqual(set(de), set(en))


class BrokenTemplates(unittest.TestCase):
    def assertProblem(self, doc, text, **kw):
        errs = check(doc, **kw)
        self.assertTrue(any(text in e for e in errs), errs)

    def test_unknown_property(self):
        d = broken()
        d["root"]["colour"] = "red"
        self.assertProblem(d, "unknown property 'colour'")

    def test_unknown_element(self):
        d = broken()
        d["root"]["children"].append({"type": "slider"})
        self.assertProblem(d, 'unknown element type "slider"')

    def test_tab_outside_tabs(self):
        d = broken()
        d["root"]["children"].append({"type": "tab", "title": "x", "children": []})
        self.assertProblem(d, 'unknown element type "tab"')

    def test_missing_required(self):
        d = broken()
        d["root"]["children"].append({"type": "button", "text": "x"})
        self.assertProblem(d, "a button needs on_click, csv or diagnostics")
        d["root"]["children"][-1] = {"type": "button", "on_click": "x"}
        self.assertProblem(d, "missing property 'text'")
        d["root"]["children"][-1] = {"type": "button", "text": "x", "diagnostics": True}
        self.assertEqual(check(d), [])
        d["root"]["children"][-1]["diagnostics"] = False
        self.assertTrue(check(d))

    def test_filter_and_csv(self):
        table = {"type": "table", "label": "T", "rows": "{devices}", "columns": [{"key": "a", "title": "A"}]}
        for bad in ("nope", "paged", "in_repeat"):
            for el in ({"type": "button", "text": "x", "csv": bad},
                       {"type": "menu", "items": [{"text": "x", "items": [{"text": "y", "csv": bad}]}]},
                       dict(table, context_menu=[{"text": "x", "csv": bad}])):
                root = {"type": "window", "title": "x", "children": [
                    dict(table, id="ok", filter="{ui.find}"),
                    {"type": "table", "label": "P", "id": "paged", "paged": True, "columns": table["columns"]},
                    {"type": "repeat", "items": "{list}", "children": [dict(table, id="in_repeat")]}, el]}
                d = {"uikit": 1, "root": root}
                self.assertProblem(d, f"csv '{bad}' is not the id of a table")
                self.assertEqual(check(json.loads(json.dumps(d).replace(f'"csv": "{bad}"', '"csv": "ok"'))), [])
        root["children"][-1] = {"type": "button", "text": "x", "on_click": "x", "shown": "paged"}
        self.assertProblem(d, "shown 'paged' is not the id of a table")
        root["children"][-1]["shown"] = "ok"
        self.assertEqual(check(d), [])
        root["children"][1]["filter"] = "{ui.find}"
        self.assertProblem(d, "a paged table cannot have filter")

    def test_formats_of_the_region(self):
        def doc(text, **column):
            return {"uikit": 1, "root": {"type": "window", "title": "x", "children": [
                {"type": "text", "text": text},
                {"type": "table", "label": "T", "rows": "{rows}", "on_edit": "e", "columns": [{"key": "a", "title": "A", **column}]}]}}
        state = {"rows": [], "due": ""}
        for good in ("date", "time", "datetime", "number", "number:2"):
            self.assertEqual(check(doc(f"{{due|{good}}}", format=good), state=state), [])
        self.assertProblem(doc("{due|dat}"), "dat", state=state)
        self.assertProblem(doc("{gone|date}"), "gone", state=state)  # still a path that has to exist
        self.assertTrue(check(doc("x", format="number:9")))
        editable = doc("x", format="date", edit="text")
        next(el for el, _, _ in uc.elements(editable["root"]) if el["type"] == "table")["on_edit"] = "edited"
        self.assertEqual(check(editable, state=state), [])
        self.assertProblem(doc("x", format="date", edit="checkbox"), "format and edit checkbox do not go together")
        self.assertProblem(doc("x", format="date", badges={"b": "success"}), "format and badges do not go together")

    def test_table_and_chart_additions(self):
        d = broken()
        by_id = {el.get("id"): el for el, _, _ in uc.elements(d["root"])}
        by_id["devices"]["columns"][3]["visible"] = "{ui.no_such_switch}"
        by_id["uptime"]["y_labels"]["high"] = "x"
        self.assertProblem(d, "ui.no_such_switch", state=STATE)
        self.assertProblem(d, "y_labels key 'high' is not a number")
        formats = broken()
        chart = next(el for el, _, _ in uc.elements(formats["root"]) if el.get("id") == "uptime")
        before = check(formats)
        chart["x_format"], chart["y"][0]["format"] = "date", "number:2"
        self.assertEqual(check(formats), before)
        chart["y"][0]["format"] = "date"  # the values of a series are numbers
        self.assertProblem(formats, "y[0].format: must be one of number")
        # schema problems end the check, so they get their own run
        by_id["devices"]["columns"][2]["badges"] = {"online": "pink"}
        by_id["vendor"]["suggestions"] = "vendors"
        self.assertProblem(d, "badges.online: 'pink' does not match")
        self.assertProblem(d, "suggestions: 'vendors' does not match")

    def test_free_colours(self):
        def doc(badges):
            return {"uikit": 1, "root": {"type": "window", "title": "x", "children": [
                {"type": "input", "label": "C", "kind": "color", "value": "{color}"},
                {"type": "table", "label": "T", "rows": "{rows}", "columns": [{"key": "a", "title": "A", "badges": badges}]}]}}
        state = {"color": "#3366cc", "rows": [], "colors": {"work": "#3366cc"}}
        for good in ({"work": "#3366CC", "home": "success"}, "{colors}"):
            self.assertEqual(check(doc(good), state=state), [])
        for bad in ("#36c", "#3366cc80", "3366cc", "red"):
            self.assertProblem(doc({"work": bad}), f"badges.work: '{bad}' does not match")
        self.assertProblem(doc("colors"), "badges: 'colors' does not match")
        self.assertProblem(doc("{colours}"), "colours", state=state)

    def test_stat_active_and_tab_conditions(self):
        d = broken()
        by_id = {el.get("id"): el for el, _, _ in uc.elements(d["root"])}
        by_id["stat_devices"]["active"] = {"path": "filter.nope", "eq": "online"}
        by_id["main_tabs"]["children"][1]["enabled"] = "{ui.no_tab_switch}"
        self.assertProblem(d, "filter.nope", state=STATE)
        self.assertProblem(d, "ui.no_tab_switch", state=STATE)

    def test_shortcuts(self):
        d = broken()
        dialog = next(c for c in d["root"]["children"] if c["type"] == "dialog")
        button = {"type": "button", "text": "x", "on_click": "x", "shortcut": "Ctrl+Alt+Shift+F12"}
        d["root"]["children"].append(dict(button))
        dialog["children"].append(dict(button))  # a dialog is its own scope
        self.assertEqual(check(d), [])
        d["root"]["children"].append(dict(button))
        self.assertProblem(d, "root: shortcut Ctrl+Alt+Shift+F12 is used more than once")
        for bad in ("Q", "Shift+A", "Ctrl+Esc", "Shift+Ctrl+S", "ctrl+s"):
            d = broken()
            d["root"]["children"].append(dict(button, shortcut=bad))
            self.assertProblem(d, "shortcut: ")

    def test_keys_navigates_and_tray(self):
        d = broken()
        dialog = next(c for c in d["root"]["children"] if c["type"] == "dialog")
        d["root"]["keys"] = [{"key": k, "on_key": "k"} for k in ("Escape", "PageDown", "Ctrl+Tab", "Alt+Shift+ArrowUp")]
        dialog["keys"] = [{"key": "Alt+1", "on_key": "k", "data": {"slot": 1}, "enabled": "{ui.find}"}]
        d["root"]["children"].append({"type": "tray", "icon": "{ui.find}", "items": [{"text": "x", "on_click": "x", "checked": "{ui.find}"}]})
        errs = check(d, state=STATE)
        self.assertEqual(errs, ["warning: root: Ctrl+Tab does not arrive in the web, the browser keeps it"])
        d["root"]["keys"].append({"key": "F1", "on_key": "k"})  # the catalog's About entry has F1
        dialog["keys"].append({"key": "Escape", "on_key": "k"})
        by_id = {el.get("id"): el for el, _, _ in uc.elements(d["root"])}
        by_id["vendor"]["navigates"] = "uptime"
        self.assertProblem(d, "root: shortcut F1 is used more than once")
        self.assertProblem(d, "Escape closes the dialog")
        self.assertProblem(d, "navigates 'uptime' is not the id of a table")
        d = broken()
        d["root"]["keys"] = [{"key": "X", "on_key": "k", "enabled": True}, {"key": "/", "on_key": "k"}]
        self.assertEqual(check(d), ["warning: root: key / has no enabled, users cannot switch it off (WCAG 2.1.4)"])
        for bad in ("Tab", "Shift+Tab", "q", "Shift+A", "Ctrl+/", "Up", "ArrowUp+Ctrl"):
            d = broken()
            d["root"]["keys"] = [{"key": bad, "on_key": "k"}]
            self.assertProblem(d, "key: ")
        d = broken()
        d["root"]["children"].append({"type": "row", "children": [{"type": "tray", "icon": "data:image/png;base64,AA"}]})
        self.assertProblem(d, "tray is only allowed directly inside the window")

    def test_enter_submits(self):
        d = broken()
        field = {"type": "input", "kind": "multiline", "value": "{form.name}", "on_submit": "x", "enter_submits": True}
        d["root"]["children"].append(field)
        self.assertEqual(check(d), [])
        field["enter_submits"] = {"path": "ui.nope", "eq": 1}
        self.assertProblem(d, "ui.nope", state=STATE)
        del field["on_submit"]
        self.assertProblem(d, "enter_submits needs kind multiline and on_submit")

    def test_secret_input(self):
        d = broken()
        d["root"]["children"].append({"type": "input", "id": "pw2", "secret": True})
        self.assertEqual(check(d), [])
        d["root"]["children"].append({"type": "input", "secret": True, "value": "{form.name}", "live": True})
        for text in ("a secret input needs an id", "must not have value", "must not have live"):
            self.assertProblem(d, text)
        d = broken()
        d["root"]["children"].append({"type": "input", "label": "x"})
        self.assertProblem(d, "an input needs value (or secret: true)")

    def test_rows_and_dialog_width(self):
        d = broken()
        d["root"]["children"].append({"type": "input", "value": "{form.name}", "kind": "multiline", "rows": 6})
        self.assertEqual(check(d), [])
        d["root"]["children"].append({"type": "input", "value": "{form.name}", "rows": 3})
        self.assertProblem(d, "rows needs kind multiline")
        d = broken()
        d["root"]["children"].append({"type": "dialog", "id": "dw", "title": "t", "open": "{form.active}",
                                      "width": 100, "children": [{"type": "text", "text": "x"}]})
        self.assertProblem(d, "100")

    def test_bad_binding_syntax(self):
        d = broken()
        d["root"]["children"].append({"type": "input", "value": "form.name"})
        self.assertProblem(d, "does not match")

    def test_split_needs_two_children(self):
        d = broken()
        d["root"]["children"].append({"type": "split", "children": [{"type": "text", "text": "x"}]})
        self.assertProblem(d, "at least 2")

    def test_duplicate_id(self):
        d = broken()
        d["root"]["children"].append({"type": "text", "id": "devices", "text": "x"})
        self.assertProblem(d, "id 'devices' already used")

    def test_dialog_must_be_in_window(self):
        d = broken()
        dialog = next(c for c in d["root"]["children"] if c["type"] == "dialog")
        d["root"]["children"].remove(dialog)
        d["root"]["children"].append({"type": "row", "children": [dialog]})
        self.assertProblem(d, "dialog is only allowed directly inside the window")

    def test_paged_table_needs_id(self):
        d = broken()
        d["root"]["children"].append({"type": "table", "paged": True, "columns": [{"key": "a", "title": "A"}]})
        self.assertProblem(d, "paged table needs an id")

    def test_tree_table_not_paged(self):
        d = broken()
        d["root"]["children"].append({"type": "table", "id": "t", "paged": True, "tree": True, "columns": [{"key": "a", "title": "A"}]})
        self.assertProblem(d, "a tree table cannot be paged")

    def test_editable_cells(self):
        d = broken()
        d["root"]["children"].append({"type": "table", "rows": "{devices}", "columns": [
            {"key": "a", "title": "A"}, {"key": "b", "title": "B", "edit": "text", "on_click": "x"}]})
        self.assertProblem(d, "columns[1]: edit needs on_edit at the table")
        self.assertProblem(d, "columns[1]: edit and on_click do not go together")

    def test_select_cells(self):
        def table(**col):
            d = broken()
            d["root"]["children"].append({"type": "table", "label": "t", "rows": "{devices}", "on_edit": "e", "columns": [{"key": "a", "title": "A", **col}]})
            return d
        options = [{"value": "a", "label": "A"}, {"value": 2, "label": "Two"}]
        before = check(broken())
        for good in ({"options": options}, {"options": "{kinds}", "badges": {"a": "success"}, "error": "a_error", "locked": "a_locked"}):
            self.assertEqual(check(table(edit="select", **good)), before)
        self.assertProblem(table(edit="select"), "edit select and options need each other")
        self.assertProblem(table(edit="text", options=options), "edit select and options need each other")
        self.assertProblem(table(edit="select", options=options, format="date"), "format and edit select do not go together")
        self.assertProblem(table(edit="text", badges={"a": "success"}), "edit text and badges do not go together")
        self.assertProblem(table(error="a_error"), "error needs edit")
        self.assertProblem(table(locked="a_locked", on_click="e"), "locked needs edit")
        self.assertProblem(table(edit="select", options="{no.such}"), "no.such", state=STATE)

    def test_table_needs_rows(self):
        d = broken()
        d["root"]["children"].append({"type": "table", "columns": [{"key": "a", "title": "A"}]})
        self.assertProblem(d, "needs rows or paged")

    def test_missing_translation(self):
        d = broken()
        d["root"]["title"] = "@no.such.key"
        errs = check(d)
        self.assertEqual(len([e for e in errs if "'no.such.key' is missing" in e]), 2)  # de and en

    def test_missing_state_path(self):
        d = broken()
        d["root"]["children"].append({"type": "text", "text": "{nope.here}", "visible": {"path": "also.nope", "eq": 1}})
        errs = check(d, state=STATE)
        self.assertEqual(len(errs), 2, errs)

    def test_input_pattern_is_not_a_binding(self):
        d = broken()
        d["root"]["children"].append({"type": "input", "value": "{form.name}", "pattern": "^{abc}$"})
        self.assertEqual(check(d, state=STATE), [])

    def test_repeat_rules(self):
        d = broken()
        d["root"]["children"].append({"type": "text", "text": "{.name}"})
        self.assertProblem(d, "only work inside repeat")
        d = broken()
        d["root"]["children"].append({"type": "text", "text": "x", "visible": {"path": ".paid", "eq": True}})
        self.assertProblem(d, "only work inside repeat")
        d = broken()
        d["root"]["children"].append({"type": "repeat", "items": "{contacts}", "children": [
            {"type": "column", "children": [{"type": "input", "value": "{.pw}", "secret": True}, {"type": "repeat", "items": "{.x}", "children": [
                {"type": "column", "children": [{"type": "text", "text": "{.}"}, {"type": "table", "id": "t", "rows": "{.r}", "columns": [{"key": "a", "title": "A"}]},
                                                {"type": "tabs", "value": "{.tab}", "children": [{"type": "tab", "title": "A", "children": [{"type": "text", "text": "{.a}"}]}]},
                                                {"type": "table", "id": "p", "paged": True, "columns": [{"key": "a", "title": "A"}]},
                                                {"type": "dialog", "id": "d", "title": "D", "open": "{.o}", "children": [{"type": "text", "text": "x"}]}]}]}]}]})
        errs = check(d)
        self.assertTrue(any("secret input is not allowed inside repeat" in e for e in errs), errs)
        self.assertTrue(any("a paged table is not allowed inside repeat" in e for e in errs), errs)
        self.assertTrue(any("dialog is not allowed inside repeat" in e for e in errs), errs)
        # R3.52: nested repeat is fine; R3.56: table and tabs are fine
        self.assertFalse(any(f": {k} is not allowed" in e for k in ("repeat", "table", "tabs", "tab") for e in errs), errs)
        self.assertFalse(any("only work inside" in e for e in errs), errs)
        for viewed in ({"type": "table", "id": "t", "rows": "{.r}", "columns": [{"key": "a", "title": "A"}]},
                       {"type": "split", "children": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}):
            d = broken()
            d["root"]["children"].append({"type": "repeat", "items": "{contacts}", "children": [
                {"type": "column", "children": [{**viewed, "view": "{me.view.t}"}]}]})
            self.assertProblem(d, "view is not allowed inside repeat")
            d = broken()  # outside: fine, also if the state file has nothing there yet
            d["root"]["children"].append({**viewed, **({"rows": "{devices}"} if "rows" in viewed else {}), "id": "seen", "view": "{me.other.t}"})
            self.assertFalse(any("view" in e for e in check(d, state=STATE)))
        d = broken()
        d["root"]["children"].append({"type": "repeat", "items": "{contacts_total}", "children": [{"type": "text", "text": "{.}"}]})
        self.assertProblem(d, "is not a list in the state file", state=STATE)
        d = broken()
        d["root"]["children"].append({"type": "repeat", "items": "contacts", "children": [{"type": "text", "text": "x"}]})
        self.assertTrue(check(d))


class Theme(unittest.TestCase):
    def test_default_theme_passes(self):
        self.assertEqual(uc.check_file(ROOT / "themes" / "default.theme.json"), [])

    def test_bad_colour_fails(self):
        schema = uc.load_schema("theme.schema.json")
        theme = json.loads((ROOT / "themes" / "default.theme.json").read_text(encoding="utf-8"))
        theme["dark"]["primary"] = "blue"
        del theme["light"]["focus"]
        self.assertEqual(len(uc.validate(schema, theme, schema)), 2)

    def test_weak_contrasts_are_warnings(self):
        theme = json.loads((ROOT / "themes" / "default.theme.json").read_text(encoding="utf-8"))
        self.assertAlmostEqual(uc.contrast("#ffffff", "#000000"), 21)
        theme["light"]["text_muted"] = "#aaaaaa"
        del theme["dark"]["border_input"]  # then `border` is the field border, and that one is subtle
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "own.theme.json"
            path.write_text(json.dumps(theme), encoding="utf-8")
            found = uc.check_file(path)
            self.assertEqual([f.split(" has ")[0] for f in found], [
                f"warning: {mode}: {front} on {ground}" for mode, front in (("light", "text_muted"), ("dark", "border_input"))
                for ground in ("background", "surface", "surface_alt")])
            self.assertEqual(uc.main([str(path)]), 0)  # never invalid


class Labels(unittest.TestCase):
    def test_missing_label_is_a_warning(self):
        d = {"uikit": 1, "root": {"type": "window", "title": "x", "children": [
            {"type": "chart", "kind": "bar", "data": "{d}", "x": "a", "y": [{"key": "b", "label": "B"}]}]}}
        self.assertEqual(check(d), ["warning: root.children[0]: chart has no label, a screen reader cannot tell its name"])
        d["root"]["children"][0]["label"] = "Sales"
        self.assertEqual(check(d), [])


if __name__ == "__main__":
    unittest.main()
