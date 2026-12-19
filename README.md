# uikit (working name)

UI framework for data-centric applications: **one template, two renderers** (web in the
browser, native display program), driven by a language-neutral JSON protocol.
Requirements and status: [REQUIREMENTS.md](REQUIREMENTS.md) (German).

**State of the project:** the format, the protocol and the check command exist. No renderer
and no language library yet, so nothing can be displayed so far.

## Layout

| Path | Content |
|---|---|
| `schema/template.schema.json` | Template format, version 1 (JSON Schema). Point your editor at it for completion. |
| `schema/theme.schema.json` | Theme format, version 1. |
| `themes/default.theme.json` | Default theme, light and dark. |
| `docs/protocol.md` | Protocol between application and renderer, version 1. |
| `catalog/` | Catalog template showing every element once, with test state and DE/EN texts. |
| `tools/uikit_check.py` | Check command for templates and themes. |
| `tests/` | Self-test of the check command. |
| `bench/` | Measurement web vs. Slint (see `bench/README.md`). |

## Template in short

```json
{
  "$schema": "../schema/template.schema.json",
  "uikit": 1,
  "i18n": { "de": "i18n/de.json", "en": "i18n/en.json" },
  "default_lang": "en",
  "root": { "type": "window", "title": "@app.title", "children": [
    { "type": "input", "label": "@form.name", "value": "{form.name}", "required": true },
    { "type": "button", "text": "@btn.save", "on_click": "form.save", "enabled": "{form.name}" }
  ] }
}
```

- `{path}` binds to the application state (dot path). `@key` is a translated text; texts may
  contain `{path}` placeholders.
- `on_*` properties are event names sent to the application. Templates contain no logic.
- `visible` / `enabled` accept `true`/`false`, `{path}`, `{!path}` or
  `{ "path": "form.kind", "eq": "server" }` (also `ne`).
- Messages (toasts) are not template elements; the application sends `notify` (see protocol).

Elements: run `python3 tools/uikit_check.py --list-elements`. Elements listed as `web only`
(tree, chart, richtext, embed) are refused by the native renderer.

## Check command

Prerequisite: Python 3.9 or newer, no packages.

```bash
python3 tools/uikit_check.py catalog/catalog.ui.json themes/default.theme.json --state catalog/state.json
```

| Parameter | Meaning |
|---|---|
| `FILE ...` | Template or theme files (a file with `uikit_theme` is treated as a theme). |
| `--target web\|native` | `native` also reports every web-only element. Default `web`. |
| `--state FILE` | State file (JSON); every `{path}` used in template and texts must exist in it. |
| `--list-elements` | Print all element types and whether they work in both renderers. |

Output: one line per file (`ok` or the number of problems) followed by one line per problem
with its position in the template. Exit code `0` = everything ok, `1` = problems found or a
file could not be read.

Checked: format schema, unique ids, menu/toolbar/statusbar/dialog only directly inside the
window, table rules, translation keys present in every language, web-only elements, bindings.

The schema validator inside the tool supports only the JSON Schema keywords used by the two
schema files and stops with an error on any other keyword, so extend both together.

## Self-test

```bash
python3 -m unittest discover tests
```
