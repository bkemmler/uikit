#!/usr/bin/env python3
"""Check uikit template and theme files. Standard library only.

Usage:
  python3 tools/uikit_check.py FILE [FILE ...] [--target web|native] [--state STATE.json]
  python3 tools/uikit_check.py --list-elements
  uikit-check ...   (same, with uikit installed as a package)

Checks for a template: format schema, unique ids, placement of menu/toolbar/statusbar/dialog,
table rules, repeat rules ({.x} only inside, allowed elements), translation keys in every language, and with --target native that no web-only
element is used. With --state every {path} binding must exist in the given state file.
A file with "uikit_theme" is checked against the theme schema.

Lines starting with "warning:" (e.g. keys the browser keeps) are shown but do not fail.
Exit code 0 = all files ok, 1 = at least one problem (or unreadable file).
"""
from __future__ import annotations  # X | None and dict[...] in hints on Python 3.9

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Sequence

# web/, schema/ and themes/: in the installed package under uikit/_data (pyproject.toml), else the repo root
_HERE = Path(__file__).resolve().parent
ROOT = _HERE / "_data" if (_HERE / "_data").is_dir() else _HERE.parents[1]
SCHEMA_DIR = ROOT / "schema"

# shortcut: own validator for exactly the keywords our two schemas use, so that no project
# needs the jsonschema package; switch to jsonschema if the schemas need more than this.
IGNORED = {"$schema", "$id", "title", "description", "$defs", "x-target"}
CHECKED = {"$ref", "type", "const", "enum", "pattern", "minimum", "maximum", "required",
           "properties", "additionalProperties", "items", "minItems", "maxItems", "anyOf", "oneOf"}
FORMAT = r"(?:date|time|datetime|number(?::[0-6])?)"
PLACEHOLDER = re.compile(r"\{!?([A-Za-z_][A-Za-z0-9_.]*)(?:\|" + FORMAT + r")?\}")
UNKNOWN_FORMAT = re.compile(r"\{!?\.?[A-Za-z0-9_.]*\|(?!" + FORMAT + r"\})[^{}]*\}")
WINDOW_ONLY = {"menu", "toolbar", "statusbar", "dialog", "tray"}
BROWSER_KEYS = {"Ctrl+N", "Ctrl+T", "Ctrl+W", "Ctrl+Tab"}  # the browser never hands them to the page
# shortcut: nothing that needs a unique id or keeps own state (table, tabs, dialog); widen when an app needs it
IN_REPEAT = {"row", "column", "grid", "text", "input", "select", "checkbox", "switch", "button", "stat", "progress",
             "image", "repeat", "table", "tabs", "tab"}
RELATIVE = re.compile(r"\{!?\.")


def relative(el):
    """True if the element's own properties (not its children) use {.x} or a condition path .x."""
    own = {k: v for k, v in el.items() if k != "children"}
    return any(isinstance(v, str) and (RELATIVE.search(v) or (k == "path" and v.startswith(".")))
               for k, v in walk(own))


def lint_schema(s: dict[str, Any], where: str = "#") -> None:
    """Fail loudly on keywords the validator would silently skip."""
    unknown = set(s) - IGNORED - CHECKED
    if unknown:
        raise ValueError(f"schema {where}: unsupported keyword(s) {sorted(unknown)}")
    for k in ("properties", "$defs"):
        for name, sub in s.get(k, {}).items():
            lint_schema(sub, f"{where}/{k}/{name}")
    for k in ("items", "additionalProperties"):
        if isinstance(s.get(k), dict):
            lint_schema(s[k], f"{where}/{k}")
    for k in ("anyOf", "oneOf"):
        for i, sub in enumerate(s.get(k, [])):
            lint_schema(sub, f"{where}/{k}/{i}")


def load_schema(name: str) -> dict[str, Any]:
    schema = json.loads((SCHEMA_DIR / name).read_text(encoding="utf-8"))
    lint_schema(schema)
    return schema


def resolve(root, ref):
    node = root
    for part in ref.removeprefix("#/").split("/"):
        node = node[part]
    return node


def is_type(v, t):
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if t == "integer":
        return (isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, float) and v.is_integer())
    return isinstance(v, {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}[t])


def validate(s: dict[str, Any], v: Any, root: dict[str, Any], path: str = "root") -> list[str]:
    """Return a list of messages; empty list = valid."""
    errs = []
    if "$ref" in s:
        errs += validate(resolve(root, s["$ref"]), v, root, path)
    if "type" in s:
        types = s["type"] if isinstance(s["type"], list) else [s["type"]]
        if not any(is_type(v, t) for t in types):
            return errs + [f"{path}: expected {' or '.join(types)}, got {json.dumps(v)[:40]}"]
    if "const" in s and not (type(v) is type(s["const"]) and v == s["const"]):
        errs.append(f"{path}: must be {json.dumps(s['const'])}")
    if "enum" in s and v not in s["enum"]:
        errs.append(f"{path}: must be one of {', '.join(map(str, s['enum']))}")
    if isinstance(v, str) and "pattern" in s and not re.search(s["pattern"], v):
        errs.append(f"{path}: {v!r} does not match {s['pattern']}")
    if is_type(v, "number"):
        if "minimum" in s and v < s["minimum"]:
            errs.append(f"{path}: {v} is below {s['minimum']}")
        if "maximum" in s and v > s["maximum"]:
            errs.append(f"{path}: {v} is above {s['maximum']}")
    if isinstance(v, dict):
        props = s.get("properties", {})
        for name in s.get("required", []):
            if name not in v:
                errs.append(f"{path}: missing property '{name}'")
        extra = s.get("additionalProperties", True)
        for name, val in v.items():
            if name in props:
                errs += validate(props[name], val, root, f"{path}.{name}")
            elif extra is False:
                errs.append(f"{path}: unknown property '{name}'")
            elif isinstance(extra, dict):
                errs += validate(extra, val, root, f"{path}.{name}")
    if isinstance(v, list):
        if len(v) < s.get("minItems", 0):
            errs.append(f"{path}: needs at least {s['minItems']} entries")
        if "maxItems" in s and len(v) > s["maxItems"]:
            errs.append(f"{path}: at most {s['maxItems']} entries allowed")
        if "items" in s:
            for i, item in enumerate(v):
                errs += validate(s["items"], item, root, f"{path}[{i}]")
    if "anyOf" in s:
        results = [validate(b, v, root, path) for b in s["anyOf"]]
        if all(results):
            # show details only if exactly one form fits the kind of value given
            close = [r for r in results if not (len(r) == 1 and r[0].startswith(f"{path}: expected"))]
            errs += close[0] if len(close) == 1 else [f"{path}: matches none of the allowed forms"]
    if "oneOf" in s:
        # only the discriminated form is supported: every branch has a constant "type"
        by_type = {}
        for b in s["oneOf"]:
            b = resolve(root, b["$ref"]) if "$ref" in b else b
            by_type[b["properties"]["type"]["const"]] = b
        kind = v.get("type") if isinstance(v, dict) else None
        if kind not in by_type:
            errs.append(f"{path}: unknown element type {json.dumps(kind)} here")
        else:
            errs += validate(by_type[kind], v, root, path)
    return errs


def elements(el, path="root"):
    yield el, path, None
    for i, child in enumerate(el.get("children", [])):
        for sub, sub_path, parent in elements(child, f"{path}.children[{i}]"):
            yield sub, sub_path, parent or el


def walk(node, key=None):
    """Yield (key, value) for every dict and string below node."""
    if isinstance(node, dict):
        yield key, node
        for k, v in node.items():
            yield from walk(v, k)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v, key)
    elif isinstance(node, str):
        yield key, node


def shortcuts(node, top=True):
    """Yield the shortcuts below node; a dialog below it is a scope of its own."""
    if isinstance(node, dict):
        if not top and node.get("type") == "dialog":
            return
        if "shortcut" in node:
            yield node["shortcut"]
        if node.get("type") in ("window", "dialog"):
            yield from (k["key"] for k in node.get("keys", []))
        node = list(node.values())
    if isinstance(node, list):
        for v in node:
            yield from shortcuts(v, False)


def get(state, path, missing=None):
    cur = state
    for seg in path.split("."):
        if isinstance(cur, dict) and seg in cur:
            cur = cur[seg]
        elif isinstance(cur, list) and seg.isdigit() and int(seg) < len(cur):
            cur = cur[int(seg)]
        else:
            return missing
    return cur


def lookup(state, path):
    return get(state, path, lookup) is not lookup


def web_only_types(schema):
    return {d["properties"]["type"]["const"] for d in schema["$defs"].values() if d.get("x-target") == "web"}


def check_template(doc: dict[str, Any], base_dir: Path, schema: dict[str, Any], target: str = "web",
                   state: Any = None) -> list[str]:
    """Problems of a template; empty list = ok. Lines starting with "warning:" or (with
    state) "state:" do not make it invalid."""
    errs = validate(schema, doc, schema)
    if errs:
        return errs  # the checks below rely on a well-formed document

    seen, navigates, tables, exports, exportable = {}, [], set(), [], set()
    web_only = web_only_types(schema)
    inside = {id(sub) for el, _p, _q in elements(doc["root"]) if el["type"] == "repeat"
              for sub, _r, _s in list(elements(el))[1:]}
    for el, path, parent in elements(doc["root"]):
        kind = el["type"]
        if id(el) in inside:
            if kind not in IN_REPEAT or (kind == "input" and el.get("secret")):
                errs.append(f"{path}: {'secret input' if kind == 'input' else kind} is not allowed inside repeat")
            if kind == "table" and el.get("paged"):  # its id would not be unique, rows requests need it
                errs.append(f"{path}: a paged table is not allowed inside repeat")
            if "view" in el:  # an index is no identity: the view would move to another entry
                errs.append(f"{path}: view is not allowed inside repeat")
        elif relative(el):
            errs.append(f"{path}: {{.…}} and path '.…' only work inside repeat")
        if kind == "repeat" and state is not None and id(el) not in inside:
            items = get(state, el["items"][1:-1])
            if items is not None and not isinstance(items, list):
                errs.append(f"warning: {path}: items {el['items']} is not a list in the state file")
        if "id" in el:
            if el["id"] in seen:
                errs.append(f"{path}: id '{el['id']}' already used at {seen[el['id']]}")
            seen.setdefault(el["id"], path)
        if kind in WINDOW_ONLY and parent is not doc["root"]:
            errs.append(f"{path}: {kind} is only allowed directly inside the window")
        if kind in ("table", "tree", "chart") and "label" not in el:
            errs.append(f"warning: {path}: {kind} has no label, a screen reader cannot tell its name")
        if kind == "table":
            tables.add(el.get("id"))
            if el.get("paged") and "id" not in el:
                errs.append(f"{path}: a paged table needs an id")
            if not el.get("paged") and "rows" not in el:
                errs.append(f"{path}: a table needs rows or paged: true")
            if el.get("paged") and el.get("tree"):
                errs.append(f"{path}: a tree table cannot be paged")
            if el.get("paged") and "filter" in el:
                errs.append(f"{path}: a paged table cannot have filter, the application filters in its row function")
            if not el.get("paged") and id(el) not in inside:
                exportable.add(el.get("id"))
            for i, col in enumerate(el["columns"]):
                if "edit" in col and "on_edit" not in el:
                    errs.append(f"{path}.columns[{i}]: edit needs on_edit at the table")
                edit = col.get("edit")
                if edit and "on_click" in col:
                    errs.append(f"{path}.columns[{i}]: edit and on_click do not go together")
                if edit in ("checkbox", "text") and "badges" in col:
                    errs.append(f"{path}.columns[{i}]: edit {edit} and badges do not go together")
                if "format" in col and "badges" in col:
                    errs.append(f"{path}.columns[{i}]: format and badges do not go together")
                if "format" in col and edit in ("checkbox", "select"):
                    errs.append(f"{path}.columns[{i}]: format and edit {edit} do not go together")
                if (edit == "select") != ("options" in col):
                    errs.append(f"{path}.columns[{i}]: edit select and options need each other")
                for name in ("error", "locked"):
                    if name in col and not edit:
                        errs.append(f"{path}.columns[{i}]: {name} needs edit")
        if kind == "input" and el.get("secret"):
            if "id" not in el:
                errs.append(f"{path}: a secret input needs an id")
            for key in ("value", "live", "on_change", "suggestions"):
                if key in el:
                    errs.append(f"{path}: a secret input must not have {key}")
        elif kind == "input" and "value" not in el:
            errs.append(f"{path}: an input needs value (or secret: true)")
        if kind == "input" and "rows" in el and el.get("kind") != "multiline":
            errs.append(f"{path}: rows needs kind multiline")
        if "enter_submits" in el and (el.get("kind") != "multiline" or "on_submit" not in el):
            errs.append(f"{path}: enter_submits needs kind multiline and on_submit")
        for value in el.get("y_labels", {}) if kind == "chart" else ():
            try:
                float(value)
            except ValueError:
                errs.append(f"{path}: y_labels key '{value}' is not a number")
        if el is doc["root"] or kind == "dialog":
            found = list(shortcuts(el))
            for s in sorted({s for s in found if found.count(s) > 1}):
                errs.append(f"{path}: shortcut {s} is used more than once")
            for s in sorted(set(found) & BROWSER_KEYS):
                errs.append(f"warning: {path}: {s} does not arrive in the web, the browser keeps it")
            for k in el.get("keys", []):
                if len(k["key"]) == 1 and "enabled" not in k:
                    errs.append(f"warning: {path}: key {k['key']} has no enabled, users cannot switch it off (WCAG 2.1.4)")
        if kind == "dialog" and any(k["key"] == "Escape" for k in el.get("keys", [])):
            errs.append(f"{path}: Escape closes the dialog and cannot be one of its keys")
        if kind == "button" and not el.keys() & {"on_click", "csv", "diagnostics"}:
            errs.append(f"{path}: a button needs on_click, csv or diagnostics")
        if "navigates" in el:
            navigates.append((path, el["navigates"]))
        entries = [n for _k, n in walk([el.get("items"), el.get("context_menu")]) if isinstance(n, dict)]
        exports += [(path, key, n[key]) for n in [el, *entries] for key in ("csv", "shown") if key in n]
        if target == "native" and kind in web_only:
            errs.append(f"{path}: {kind} is web only" + (f" (id '{el['id']}')" if "id" in el else ""))
    for path, target in navigates:
        if target not in tables:
            errs.append(f"{path}: navigates '{target}' is not the id of a table")
    for path, key, target in exports:
        if target not in exportable:
            errs.append(f"{path}: {key} '{target}' is not the id of a table with rows outside repeat")

    # texts: everything except regular expressions of inputs and view, whose path is empty until the user changes something
    texts = [v for k, v in walk(doc["root"]) if isinstance(v, str) and k not in ("pattern", "view")]
    paths = set()
    for k, v in walk(doc["root"]):
        if isinstance(v, dict) and k in ("visible", "enabled", "active", "checked", "enter_submits") and not v["path"].startswith("."):
            paths.add(v["path"])

    keys = sorted({t[1:] for t in texts if t.startswith("@")})
    langs = doc.get("i18n", {})
    if keys and not langs:
        errs.append("root: @keys are used but no i18n files are declared")
    if langs and doc.get("default_lang") not in langs:
        errs.append(f"default_lang: must be one of {', '.join(sorted(langs))}")
    for lang, rel in sorted(langs.items()):
        try:
            table = json.loads((base_dir / rel).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            errs.append(f"i18n.{lang}: cannot read {rel}: {e}")
            continue
        bad = validate({"type": "object", "additionalProperties": {"type": "string"}}, table, {}, f"i18n.{lang}")
        if bad:
            errs += bad
            continue
        for key in keys:
            if key not in table:
                errs.append(f"i18n.{lang}: key '{key}' is missing in {rel}")
            else:
                texts.append(table[key])

    # shown as it is written, so a text may hold it on purpose
    for bad in sorted({m for t in texts for m in UNKNOWN_FORMAT.findall(t)}):
        errs.append(f"warning: {bad} is no known format (date, time, datetime, number, number:0 to number:6) and stays as it is")

    if state is not None:
        for t in texts:
            paths.update(PLACEHOLDER.findall(t))
        for p in sorted(paths):
            if not p.startswith("uikit.") and not lookup(state, p):  # uikit.*: filled by the library
                errs.append(f"state: binding {{{p}}} not found in the state file")
    return errs


def contrast(a: str, b: str) -> float:
    """Contrast ratio of two #rrggbb colours, 1 to 21 (WCAG 2.2)."""
    def luminance(c):
        v = [int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in v]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    low, high = sorted((luminance(a), luminance(b)))
    return (high + 0.05) / (low + 0.05)


def weak_contrasts(theme: dict[str, Any]) -> list[str]:
    """Warnings for colour pairs below WCAG 2.2 AA: 4.5 for text, 3 for field borders and the focus ring."""
    grounds = ("background", "surface", "surface_alt")
    pairs = [(front, ground, 4.5) for front in ("text", "text_muted", "primary", "danger", "success", "warning")
             for ground in grounds]
    pairs += [(f"on_{name}", name, 4.5) for name in ("primary", "danger", "selection")]
    pairs += [(front, ground, 3) for front in ("border_input", "focus") for ground in grounds]
    found = []
    for mode in ("light", "dark"):
        colors = {"border_input": theme[mode]["border"], **theme[mode]}
        for front, ground, need in pairs:
            ratio = contrast(colors[front], colors[ground])
            if ratio < need:
                found.append(f"warning: {mode}: {front} on {ground} has a contrast of {int(ratio * 100) / 100}, should be at least {need}")
    return found


def check_file(path: Path, target: str = "web", state: Any = None) -> list[str]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"cannot read: {e}"]
    if isinstance(doc, dict) and "uikit_theme" in doc:
        schema = load_schema("theme.schema.json")
        return validate(schema, doc, schema) or weak_contrasts(doc)
    return check_template(doc, path.parent, load_schema("template.schema.json"), target, state)


def list_elements() -> None:
    schema = load_schema("template.schema.json")
    for name, d in schema["$defs"].items():
        if name.startswith("el_"):
            print(f"{d['properties']['type']['const']:<10} {'web only' if d.get('x-target') == 'web' else 'both'}")


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check uikit template and theme files.")
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("--target", choices=["web", "native"], default="web")
    ap.add_argument("--state", type=Path, help="state file; every binding must exist in it")
    ap.add_argument("--list-elements", action="store_true")
    args = ap.parse_args(argv)
    if args.list_elements:
        list_elements()
        return 0
    if not args.files:
        ap.error("no files given")
    state = None
    if args.state:
        try:
            state = json.loads(args.state.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"{args.state}: cannot read: {e}")
            return 1
    failed = 0
    for path in args.files:
        errs = check_file(path, args.target, state)
        bad = [e for e in errs if not e.startswith("warning:")]
        failed += bool(bad)
        print(f"{path}: {'ok' if not bad else f'{len(bad)} problem(s)'}")
        for e in errs:
            print(f"  {e}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
