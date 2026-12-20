# uikit (working name)

UI framework for data-centric applications: **one template, two renderers** (web in the
browser, native display program), driven by a language-neutral JSON protocol.
Requirements and status: [REQUIREMENTS.md](REQUIREMENTS.md) (German).

**State of the project:** format, protocol, check command, the web renderer and the Python
library exist. The catalog application runs in the browser. The native display program
(Rust + Slint, `native/`) builds on Linux (first build 2026-12-19, cargo 1.100.1). The
PowerShell library (`powershell/uikit/`) passes its self-test on Linux; it has not been run on
Windows or macOS and not yet been looked at in a real browser. Still missing: designer stage 2
(drag and drop). The designer (stage 1) is
built and was reviewed in a browser on Linux (2026-12-19). The web renderer has logic tests and was reviewed by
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
| `python/uikit/` | Python library: WebSocket server, state, events (`app.py`), the check command (`check.py`) and the optional login (`auth.py`). |
| `powershell/uikit/` | PowerShell 7 library (`uikit.psm1`), same protocol and behaviour as the Python library. |
| `powershell/Start-UikitCatalog.ps1` | The catalog application driven by the PowerShell library; example of its use. |
| `web/` | Web renderer (`index.html`, `uikit.js`, `uikit.css`, `core.js`) and vendored libraries (`vendor/`). |
| `catalog/app.py` | Catalog application: example for every part of the Python library. |
| `designer/` | Designer, stage 1: text editor with schema help and live preview (`app.py`, `web/`). |
| `native/` | Native display program `uikit-native` (Rust + Slint), see "Native display program". |
| `native-egui/` | Prototype `uikit-native-egui` (Rust + egui), see "Native display program (egui prototype)". |
| `schema/template.schema.json` | Template format, version 1 (JSON Schema). Point your editor at it for completion. |
| `schema/theme.schema.json` | Theme format, version 1. |
| `themes/default.theme.json` | Default theme, light and dark. |
| `docs/protocol.md` | Protocol between application and renderer, version 1. |
| `docs/gap-check-prompt.md` | Prompt for a Claude session in another project: lists what uikit cannot do yet (`FRAMEWORK-GAPS.md`) before that project is rebuilt. |
| `catalog/` | Catalog template showing every element once, with test state and DE/EN texts. |
| `tools/uikit_check.py` | Check command for templates and themes (wrapper around `python/uikit/check.py`). |
| `tools/uikit_user.py` | Maintains the user file of the login option. |
| `tests/` | Self-tests: check command, Python library, PowerShell library, catalog application, web logic. |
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

Additions from project gap files (NetWatcher, 2026-12-19):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `stat` element | anywhere | Tile with a large `text` and a `label`. With `on_click` the tile is a button (click, Tab, Enter/Space). | yes |
| `active` | stat | Condition like `visible`; marks the tile (primary-coloured border, `aria-pressed` on clickable tiles), e.g. the statistic filter in use. Only the application sets it. | yes |
| `visible`, `enabled` | tab | Conditions on a single tab. If the open tab is hidden, the first visible tab opens (the `tabs` value and `on_change` follow). | ignored, tab always shown |
| `badges` | table column | `{ "online": "success", "offline": "danger" }`: cell value to colour (`neutral`, `primary`, `success`, `warning`, `danger`). A list cell gives one badge per entry; values without an entry are neutral. | plain text |
| `visible` | table column | Condition like on elements. A column chooser is built in the template: one checkbox per column, bound to the state path of the condition. | ignored, column always shown |
| `suggestions` | input | `{path}` to a list of strings offered while typing (contains, at most 8); free text stays allowed. Arrow keys, Enter, Escape. | ignored |
| `stepped` | chart | Line chart drawn as steps. | (web only) |
| `y_labels` | chart | `{ "0": "@chart.down", "1": "@chart.up" }`: the Y axis shows exactly these values with their text. Keys must be numbers. | (web only) |

Additions from the gap files of clipboard, screenshot and taxme (2026-12-19):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `tooltip` | button, input, select, checkbox, switch, stat, text | Text shown on hover (browser `title`). | ignored (Slint 1.19 has no tooltip) |
| `error` | input, select | Text (usually `{path}`) shown red under the field while it is not empty, e.g. "name already taken". The field's own validation message wins. It does not block `validate` buttons; the application clears it itself. | yes |
| `default` | button | `true`: Enter in a single-line input of the same window or dialog clicks this button (`validate` included). An `on_submit` on the input wins. | yes |
| `shortcut` | button, menu entry | `Ctrl`/`Alt`/`Shift` (in this order) plus `A`–`Z`, `0`–`9`, `F1`–`F12`, `Delete` or `Enter`; without a modifier only `F1`–`F12` and `Delete`. Clicks like the mouse, only while the button is visible and enabled. While a dialog is open only its shortcuts work. `Ctrl` is ⌘ on macOS. The check command reports a shortcut used twice in one window or dialog. The menu shows it next to the entry. | yes, see limits |

Additions of package B (2026-12-19):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `progress` element | anywhere | Progress bar. `value` 0–100 (usually `{path}`); `null` or missing shows a running bar without a number. Optional `label`. Display only, the renderer never writes `value`. | yes |
| `live` | input | `true`: sends the value and `on_change` while typing (about 150 ms after the last key), e.g. for a search field. | yes |
| `selected` | table | A change by the application now scrolls the row into view. | yes, not for `paged` tables |

Additions of package C (2026-12-20):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `secret` | input | `true`: password field whose text never enters the state. Needs an `id`; no `value`, `live`, `on_change`, `suggestions`. Its text arrives only with the `on_click`/`on_submit` events of the same window or dialog, as `data["secrets"][id]`; the field is emptied then and when its dialog closes. | yes |
| `on_focus` | input, select | Event when the element gets the keyboard focus. | yes |
| `title` | column, grid | Shows the box as a card: border, surface colour and this heading. | yes |
| `context_menu` | table | List of menu entries (like `menu` items, shortcuts ignored). A right click selects the row and opens the menu; `on_click` gets `{"row_key": …}`. | yes, see limits |
| `image` element | anywhere | `src`: `data:image/png;base64,…` or `data:image/jpeg;base64,…` (usually `{path}`); anything else shows nothing. Optional `width`, `height` (px), `fit` (`contain`, `cover`), `alt` (web only). No images in table cells. | yes |

Not planned for now: window control, tray icon, several windows, shortcuts without a button
(package D); per-user state, deep links, bulk edit, row groups, native tree and rich text
(package E). Never: free drawing surfaces and overlays.

Dialogs close with Escape (same as ✕, sends `on_close`). Native windows and dialogs scroll when
their content is taller than the window; `grow` elements still fill the free space otherwise.

`stat` shows text only. Its property is called `text`, not `value`, on purpose: a bound `value`
(like `selected` and `open`) is writable by the renderer.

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
| `App(template, state=None, theme=None, mode="system", lang=None, host="127.0.0.1", port=0, token=True, users=None, tls=None, session_idle=28800)` | `template`/`theme` are file paths; the template is checked on load (`ValueError` on problems). `mode`: `light`, `dark`, `system`. `port=0` picks a free port. `token=False` only behind a reverse proxy that authenticates. `users`, `tls`, `session_idle`: see "Login option". |
| `user` | Inside a handler or row provider: login name of the user who caused the call (`None` without the login option). |
| `get(path)`, `set(path, value)`, `update({path: value})`, `remove(path)` | Read and change the state; changes go to all connected renderers as `patch`. |
| `on(name)` | Decorator for an event handler `handler(data)`. `on("*")` catches every event without its own handler: `handler(name, data)`. Reserved: `on("uikit.disconnect")` is called by the library when a renderer connection ends, with `{"renderer": "web" \| "native"}` (`user` is set with the login option); it never goes to `"*"`. Secret inputs arrive as `data["secrets"]` (see package C); never log them. |
| `choose_file(event, mode="open", filters=None, name=None)` | Native only: opens the system's file dialog. `mode`: `open`, `save`, `folder`; `filters` e.g. `{"Tax case": "*.estcase"}`; `name` suggested file name. The answer comes as event `event` with `{"path": "…"}` or `{"path": None}` on cancel. Inside a handler only the caller's window, otherwise all native windows. Web renderers get nothing and the library logs a warning (use an `input` for a path there). |
| `rows(table_id)` | Decorator for the row provider of a paged table; at most 1000 rows per request. |
| `refresh_rows(table_id)` | Tell renderers to load a paged table again. |
| `notify(text, level="info", timeout=None)` | Toast; `text` may be `@key`. |
| `focus(element_id)` | Moves the keyboard focus to the element with this `id`. Inside a handler only the renderer of the caller, otherwise all. Native: inputs only. |
| `download(data, name, mime=None)` | Offers `data` (`bytes`, or `str` as UTF-8) as a file `name` to save. Inside a handler only the caller gets it, otherwise all web renderers. One-time link, valid 60 s, bound to the login session. The native renderer cannot save files: it gets nothing and the library logs a warning. |
| `route(path, methods=("GET",), public=False)` | Decorator for an own HTTP path (exact match), e.g. a health check or an API for scripts. `handler(request)` gets `method`, `path`, `query` (dict of lists), `headers`, `body` (bytes), `user` (login name or `None`) and returns `(status, body)` or `(status, body, headers)`; a dict or list body becomes JSON, `str` text. Framework paths are refused (`ValueError`). `public=True`: no access check at all. Otherwise the login cookie (login option) or the access token as `Authorization: Bearer <token>` is required. |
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

### Login option

For internal systems that need a login and have no reverse proxy. Off by default; the default
stays "this computer only, access token". Web renderer and Python library only.

```bash
python3 tools/uikit_user.py add users.json anna        # asks for the password twice
```

```python
app = App("my.ui.json", state=state, users="users.json",
          host="0.0.0.0", port=8443, tls=("server.crt", "server.key"))

@app.on("device.delete")
def delete(data):
    log.info("%s deletes %s", app.user, data)          # who clicked
```

| Part | Behaviour |
|---|---|
| `users=FILE` | Switches the login on. The browser gets a login page (theme colours, German or English by browser language, title of the window). No access token exists then. |
| `tls=(cert, key)` | Serves `https`/`wss` with these files. Without it the start logs a warning: passwords and session cookies cross the network unencrypted. The framework does not create certificates; a self-signed one: `openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj /CN=HOST -addext subjectAltName=DNS:HOST -keyout server.key -out server.crt`. |
| `host` | Still `127.0.0.1` by default. Name the address explicitly to open the application to the network. |
| `session_idle` | Seconds without activity after which a login ends (default 8 hours). Sessions live in memory: a restart logs everybody out. One user may be logged in from several browsers. |
| Template | Event `uikit.logout` on any button or menu item ends the own session. `{uikit.user}` shows the login name. Both are inert without the login option, so one template runs both ways: `{ "type": "button", "text": "@btn.logout", "on_click": "uikit.logout", "visible": "{uikit.user}" }`. `uikit` is a reserved top-level state key. |
| Failed logins | After 5 wrong passwords for a name it is locked for 1 minute, doubling up to 15 minutes. Login, logout and failures are logged with name and address (logger `uikit`). |
| `tools/uikit_user.py` | `add`, `passwd`, `remove`, `list`. Passwords need 12 characters. The running application notices changes; `passwd` and `remove` end that user's sessions at their next request or message. |
| User file | JSON with `scrypt` hashes, no plain passwords. Must be readable by its owner only (`chmod 600`, checked on Linux and macOS; not on Windows). Keep it and the key file out of Git, e.g. `users.json` and `*.key` in `.gitignore`. |

Limits: no roles (every logged-in user may do everything; the application can decide by
`app.user`), the state is still shared by all users, users cannot change their own password,
no LDAP/Entra/OIDC, no login in the PowerShell library. Anybody who can reach the login page
can lock a known name by wrong attempts. An idle window keeps its last picture after its
session ended, until the next change or click.

Try it with the catalog: `python3 catalog/app.py --users users.json`.

## PowerShell library

Prerequisite: PowerShell 7 (`pwsh`), no further modules. Developed and tested on Linux.

```powershell
Import-Module ./powershell/uikit

$app = New-UikitApp -Template my.ui.json -State @{ form = @{ name = '' }; status = '' } -LogPath (Join-Path (Get-Location) 'my.log')

$app.On('form.save', { param($data, $app)          # event name from the template
    $app.Set('status', 'saved ' + $app.Get('form.name'))
    $app.Notify('@msg.saved', 'success')
})

$app.Rows('log', { param($offset, $count, $sort)   # sort: @{ key; dir } or $null
    @{ total = $all.Count; rows = @($all | Select-Object -Skip $offset -First $count) }
})

$app.Run()                                         # blocks; opens the browser
```

Try it with the catalog (`-Native` opens the native display program, `-NoBrowser` prints the
address, `-Port N`, `-LogPath FILE`; exit codes `0` closed, `2` native program missing, `1` error):

```bash
pwsh -NoProfile -File powershell/Start-UikitCatalog.ps1
```

| `New-UikitApp` parameter | Meaning |
|---|---|
| `-Template` | Template file; checked on load, problems end in an error listing them. |
| `-State` | Start state: nested hashtables and arrays (not `PSCustomObject`). |
| `-Theme` | Theme file. Default: `themes/default.theme.json`. |
| `-Mode` | `light`, `dark` or `system` (default). |
| `-Lang` | Fixed language; default is the language of the renderer, then `default_lang`. |
| `-Address`, `-Port` | Default `127.0.0.1` and `0` (a free port). |
| `-NoToken` | No access token; only behind a reverse proxy that authenticates. |
| `-Renderer` | `web` (default) or `native`; `native` refuses templates with web-only elements. |
| `-Document` | Template as hashtable instead of the file content (the file path still locates the language files). |
| `-LogPath` | Log file. Without it the library logs to the console only. |

| Method | Meaning |
|---|---|
| `Get(path[, default])`, `Set(path, value)`, `Update(@{ path = value })`, `Remove(path)` | Read and change the state; changes go to all connected renderers as `patch`. |
| `On(name, { param($data, $app) })` | Event handler. `On('*', { param($name, $data, $app) })` catches every event without its own handler. |
| `Rows(id, { param($offset, $count, $sort) })` | Row provider of a paged table; returns `@{ total; rows }`, at most 1000 rows per request. |
| `RefreshRows(id)`, `Notify(text[, level[, timeout]])` | As in the Python library. |
| `SetLang(lang)`, `SetMode(mode)`, `Load()`, `Load(doc)` | Switch language or light/dark, or re-read template, theme and texts. |
| `Start()`, `Url`, `Step(timeoutMs)`, `Run()`, `Run($false)`, `Close()` | `Run` blocks until `Close()` or until the native window ends; `Run($false)` prints the address instead of opening the browser. |

`Find-UikitNative` returns the path of the native display program or `$null`. Full help:
`Get-Help New-UikitApp -Full`.

Everything under "Behaviour worth knowing" above also holds here. Differences and limits:

- One thread: handlers run inside `Run()` (or your own loop around `Start()` and `Step()`), so
  a slow handler holds up every renderer. There is no background server as in Python.
- The template is checked against the schema only. Unique ids, table rules, translation keys
  and bindings are checked by `tools/uikit_check.py`, which needs Python.
- The schema check is a port of the one in `python/uikit/check.py` (PowerShell's `Test-Json`
  needs about 30 seconds for the template schema). Extend both together.
- The server is .NET `HttpListener`. If Windows refuses `127.0.0.1` without admin rights the
  library falls back to `localhost`; this fallback, Windows, macOS and addresses other than
  `127.0.0.1` are untested.
- With `-Port 0` the free port is looked up and then opened in a second step; in rare cases
  another program can take it in between and `Start()` fails.
- No module manifest (`.psd1`); import the folder or `uikit.psm1` by path.
- Not yet: `focus`, `download`, own HTTP paths (`route`), `choose_file` and the reserved event
  `uikit.disconnect` of the Python library. Secret inputs show and send `data.secrets`, but the
  PowerShell examples have not used them. The template additions (`progress`, `live`, table
  scrolling, `image`, card `title`, `on_focus`, table `context_menu`) work, they are renderer
  features.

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

`Native preview` opens the current draft in the native display program as a second window
(the program must be built, see below). A draft with web-only elements is refused with the
list of those elements.

Not in stage 1: drag and drop, editing of language and theme files, resizing the split
between editor and preview.

## Native display program

`uikit-native` is a standalone program that shows a template in a native window (Slint,
style `fluent`). It contains no application logic: the application starts it, and it
connects back over the same WebSocket protocol the browser uses.

State: version 0.1, built on Linux with cargo 1.100.1 (2026-12-19). No automated test opens a
window; the limits below come from the design, not from systematic testing.

Prerequisites: Rust (stable, via rustup) and on Debian/Ubuntu roughly these packages (list
not verified): `build-essential pkg-config libfontconfig-dev libxkbcommon-dev
libxcb-shape0-dev libxcb-xfixes0-dev libwayland-dev`. Linux only for now.

```bash
cargo build --release --manifest-path native/Cargo.toml
```

```bash
cargo test --manifest-path native/Cargo.toml
```

The first build creates `native/Cargo.lock`; commit it.

Use:

```bash
python3 catalog/app.py --native
```

In your own application: `App("my.ui.json", renderer="native")`. `load` then refuses templates
with web-only elements, and `run()` starts the program and returns when the window is closed.

| Variable | Meaning |
|---|---|
| `UIKIT_URL` | Address of the application (`http://127.0.0.1:PORT` or `ws://…`), set by the library. No TLS. |
| `UIKIT_TOKEN` | Access token, set by the library. Passed in the environment so it does not show up in the process list. |
| `UIKIT_NATIVE` | Path of the program, if it is not at `native/target/release/uikit-native` or on `PATH`. |
| `UIKIT_DUMP` | File to write the generated Slint markup to (for error reports). |

Exit codes: `0` window closed or application said `close`, `1` `UIKIT_URL` missing or wrong, connection lost, or refused by the application (wrong
protocol version, bad token), `2` the template cannot be shown (web-only element, markup does
not compile).
The reason is on stderr.

Known limits of version 0.1:

- Look: `danger` buttons look like default ones; the accent colour of the standard widgets
  does not follow the theme; the window uses the system font, `mono` only the last (generic)
  name of the theme's font list; no per-column alignment in tables.
- Inputs: `date` is a plain text field; `pattern` uses Rust regex syntax, not JavaScript's.
- Tables: no keyboard activation (Enter, arrow keys); in paged tables the selection goes only
  from user to state; visited pages stay in memory; non-paged tables are rebuilt on every
  state change. Column `badges` are shown as plain text and column `visible` is ignored (the
  standard table view has text cells and a fixed column list).
- Inputs: `suggestions` is ignored (free text still works).
- `enabled` is ignored on containers and on menus with a submenu; `visible` is ignored on
  tabs and dialogs; a single `tab` ignores `visible` and `enabled` (Slint's `Tab` has only a title). One message (toast) at a time.
- Keys: `tooltip` is ignored. A letter or digit `shortcut` is matched by the typed character,
  so `Shift+digit` and `Alt+letter` on macOS (Option) may not fire. Enter on a `default`
  button and shortcuts check only the button's own `visible`/`enabled` (and the open tab),
  not those of its containers.
- A new `init` (language or mode switch) closes and re-opens the window.
- Table `context_menu` uses Slint's `ContextMenuArea`; the row under a right click is selected
  first. If a later Slint version lets the menu take the click before the table sees it, the
  menu acts on the row that was selected before.
- `choose_file`: the window waits while the system's file dialog is open (live updates pause).
  On Linux the dialog comes from the XDG desktop portal.
- The menu always gets a `?` entry with "About Slint"; the royalty-free Slint licence
  requires this attribution.

## Native display program (egui prototype)

`native-egui/` holds `uikit-native-egui`, a second native display program on egui/eframe
(MIT/Apache-2.0). It is a prototype to decide whether egui can replace Slint (REQUIREMENTS.md
section 12). Same environment variables, exit codes and protocol as `uikit-native`; the
application needs no change. `native/` stays untouched; `native-egui/src/rules.rs` is a copy
of `native/src/rules.rs` and must be kept in step.

```
cargo build --release --manifest-path native-egui/Cargo.toml
cargo test --manifest-path native-egui/Cargo.toml
cargo deny --manifest-path native-egui/Cargo.toml check licenses
UIKIT_NATIVE=native-egui/target/release/uikit-native-egui python3 catalog/app.py --native
python3 bench/native_compare.py        # start time and memory, Slint against egui
```

It needs a system font: DejaVu Sans, Noto Sans or Liberation Sans under `/usr/share/fonts`
(egui's bundled fonts are switched off for the licence check). Without one it exits with
code 1 and lists the paths it tried.

State: built, tested and accepted 2026-12-20 (block 1); the layout after `web/uikit.css`
(REQUIREMENTS.md R12.8) was added afterwards and checked against the web the same day. Drawn: window, row,
column, grid, split, toolbar, menu and statusbar (fixed at the top and bottom), text, button
(with tooltip), input (single and multi line, password, secret, validation, live, on_submit,
default button), select, checkbox, switch, stat, progress, tabs with
`visible`/`enabled` per tab, dialog (modal; Esc, a click beside it or `✕` close it), table
(virtual scrolling, row selection, double click, sort by header click, paged loading, column
`visible`, `align`, `badges`, `context_menu`), image (png/jpeg data URL, `width`, `height`, `fit`).

Limits of the prototype:

- Layout follows the web: `grow` shares the free space, `gap`/`padding` use the theme's
  `spacing` (s/m/l), tables are 240 px high or fill the space with `grow`. A row with growing
  children does not wrap.
- A split's divider is dragged with the mouse only (no arrow keys); the dragged ratio lasts
  until the application sends a new template.
- `choose_file` opens the system's file dialog through the XDG desktop portal, as the Slint
  program does; the window waits while it is open. Without a running `xdg-desktop-portal` the
  application gets `{"path": null}`, the same as a cancel.
- Shortcuts work as in the web; a button also counts its parents' `enabled`. Tooltips on buttons,
  checkboxes and switches only.
- Table `context_menu`: a right click selects the row and opens the menu, as in the web; unlike
  the web, entries with `visible` false are left out, as in the main menu.
- An image's `alt` goes to screen readers (accesskit), untested; a `src` that is no png/jpeg
  data URL leaves the box empty and prints a note on stderr.
- The theme file sets colours, radius, font size and row height; the font itself is the system
  font found at start, not `font.family`.

## Self-test

```bash
python3 -m unittest discover tests
```

```bash
node --test tests/test_core.mjs tests/test_locate.mjs
```

```bash
pwsh -NoProfile -File tests/Test-UikitPowerShell.ps1
```

The first covers check command, Python library (own WebSocket client), catalog application,
designer server and the start of the native program (with a stand-in script, so no Rust is
needed). Where `pwsh` is installed it also runs the PowerShell self-test (third command) and
drives the PowerShell catalog with the Python test client; without `pwsh` these are skipped.
The second covers the template logic of the web renderer (`web/core.js`) and the
problem locator of the designer (Node 20 or newer). Where Firefox is installed, the first
command also loads the catalog in a headless Firefox and fails on any error in the page's
console (`tests/test_browser.py`); it does not click anything. `designer/web/designer.js` has no
automated test. The native program has its own unit tests
(`cargo test`, see above).
