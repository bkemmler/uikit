# uikit (working name)

UI framework for data-centric applications: **one template, two renderers** (web in the
browser, native display program), driven by a language-neutral JSON protocol.
Requirements and status: [REQUIREMENTS.md](REQUIREMENTS.md) (German).

**State of the project:** format, protocol, check command, the web renderer and the Python
library exist. The catalog application runs in the browser. Still missing: native display
program, PowerShell library, designer stage 2 (drag and drop). The designer (stage 1) is
built, but its page has not been reviewed in a browser yet. The web renderer has logic tests and was reviewed by
hand in the browser with the catalog; it has no automated rendering test.

## Quick start

Prerequisite: Python 3.9 or newer, no packages. A current browser.

```bash
python3 catalog/app.py
```

Opens the catalog (every element once) in the browser. With `--no-browser` the address
including the access token is printed instead; `--port N` sets a fixed port, `--verbose`
turns on debug logging.

## Layout

| Path | Content |
|---|---|
| `python/uikit/` | Python library: WebSocket server, state, events (`app.py`) and the check command (`check.py`). |
| `web/` | Web renderer (`index.html`, `uikit.js`, `uikit.css`, `core.js`) and vendored libraries (`vendor/`). |
| `catalog/app.py` | Catalog application: example for every part of the Python library. |
| `designer/` | Designer, stage 1: text editor with schema help and live preview (`app.py`, `web/`). |
| `schema/template.schema.json` | Template format, version 1 (JSON Schema). Point your editor at it for completion. |
| `schema/theme.schema.json` | Theme format, version 1. |
| `themes/default.theme.json` | Default theme, light and dark. |
| `docs/protocol.md` | Protocol between application and renderer, version 1. |
| `catalog/` | Catalog template showing every element once, with test state and DE/EN texts. |
| `tools/uikit_check.py` | Check command for templates and themes (wrapper around `python/uikit/check.py`). |
| `tests/` | Self-tests: check command, Python library, catalog application, web logic. |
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

## Python library

Put `python/` on the module path (`PYTHONPATH` or `sys.path`), then:

```python
from uikit import App

app = App("my.ui.json", state={"form": {"name": ""}, "status": ""})

@app.on("form.save")                 # event name from the template
def save(data):
    app.set("status", "saved " + app.get("form.name"))
    app.notify("@msg.saved", level="success")

@app.rows("log")                     # paged table with id "log"
def log_rows(offset, count, sort):   # sort: {"key", "dir"} or None
    return total, rows[offset:offset + count]

app.run()                            # blocks; opens the browser
```

| Call | Meaning |
|---|---|
| `App(template, state=None, theme=None, mode="system", lang=None, host="127.0.0.1", port=0, token=True)` | `template`/`theme` are file paths; the template is checked on load (`ValueError` on problems). `mode`: `light`, `dark`, `system`. `port=0` picks a free port. `token=False` only behind a reverse proxy that authenticates. |
| `get(path)`, `set(path, value)`, `update({path: value})`, `remove(path)` | Read and change the state; changes go to all connected renderers as `patch`. |
| `on(name)` | Decorator for an event handler `handler(data)`. `on("*")` catches every event without its own handler: `handler(name, data)`. |
| `rows(table_id)` | Decorator for the row provider of a paged table; at most 1000 rows per request. |
| `refresh_rows(table_id)` | Tell renderers to load a paged table again. |
| `notify(text, level="info", timeout=None)` | Toast; `text` may be `@key`. |
| `set_lang(lang)`, `set_mode(mode)`, `load(doc=None)` | Switch language or light/dark, or re-read template, theme and texts; renderers rebuild. `doc` shows a template given as dict instead of the file (used by the designer). |
| `start()`, `url`, `run(open_browser=True)`, `close()` | `start` serves in the background, `run` blocks until `close()` or Ctrl+C. |

Behaviour worth knowing:

- The state is shared by all connected browser tabs (single-user tool, no sessions).
- Renderers may change only paths that the template binds through `value`, `selected` or
  `open`; anything else is refused.
- An exception in a handler is logged (logger `uikit`) with traceback; the user sees a generic
  error toast, never the details.
- The access token is part of the address (`#token=…`), printed once on stdout and never
  written to the log. The renderer removes it from the address bar after reading it.
- Requests with a foreign `Origin` header are refused (403). Behind a reverse proxy the proxy
  must pass the original `Host` header through, and it does TLS and login.

## Web renderer

Web Awesome 3.16.0 (MIT), Tabulator 6.7.1 (MIT) and Chart.js 4.6.3 (MIT) are vendored under
`web/vendor/` with their licence files; nothing is loaded from a CDN. To update a library,
replace its folder from the npm package of the new version.

Known limits of version 1: pages of a paged table load one after the other (100 rows each)
while scrolling, so jumping to the end of 100,000 rows takes a while; column titles of a
table follow a language switch only through the rebuild that `set_lang` triggers; values
sent by a renderer are not type-checked by the library, the application must check them.

## Designer (stage 1)

Text editor (Monaco, the editor of VS Code) with completion, hover help and error marks from
the template schema, next to a live preview in the web renderer. Runs on Linux and macOS in
the browser. Prerequisite: Python 3.9 or newer, no packages.

```bash
python3 designer/app.py catalog/catalog.ui.json --state catalog/state.json
```

| Parameter | Meaning |
|---|---|
| `TEMPLATE` | Template file (`*.ui.json`). If it does not exist, the designer starts with a small starter template and creates the file on the first save. |
| `--state FILE` | Test data (the state the preview shows). Default: `<name>.state.json` next to the template; created on save once it has content. |
| `--theme FILE` | Theme file. Default: `themes/default.theme.json`. |
| `--port N` | Port of the designer. Default: a free one. The preview uses a second free port. |
| `--no-browser` | Print the address (it contains the access token) instead of opening the browser. |
| `--verbose` | Debug log. |

How it works:

- Every change is checked after a short pause (same checks as the check command). A draft
  without errors appears in the preview at once, **without saving**. With errors the preview
  keeps the last good draft.
- Problems are listed below the editor and marked in the text; a click jumps to the place.
  Web-only elements are listed as notes, because the native renderer refuses such a template.
  A binding without test data is a warning, not an error.
- The preview is a real renderer: inputs change the test state, events appear as messages
  (`event form.save {...}`), paged tables get 1000 generated sample rows.
- `Language` and `Mode` switch the preview. Language files are read from disk next to the
  template; they are not edited in the designer.
- `Save` (or Ctrl+S) writes the template and the test data, nothing else. If a file was
  changed on disk in the meantime, the designer asks before overwriting.

Security: bound to 127.0.0.1, access token in the address, requests from other sites refused.
The designer writes only the two files named on the command line.

Monaco 0.58.0 (MIT) is vendored under `designer/web/vendor/monaco/` without the workers for
CSS, HTML and TypeScript and without UI translations. It is loaded through its AMD build, which
Monaco marks as deprecated; a later Monaco version may need a different way of loading.

Not in stage 1: native preview (needs the native display program), drag and drop, editing of
language and theme files, resizing the split between editor and preview.

## Self-test

```bash
python3 -m unittest discover tests
```

```bash
node --test tests/test_core.mjs tests/test_locate.mjs
```

The first covers check command, Python library (own WebSocket client), catalog application
and designer server; the second the template logic of the web renderer (`web/core.js`) and the
problem locator of the designer (Node 20 or newer). The pages themselves (`web/uikit.js`,
`designer/web/designer.js`) have no automated test.
