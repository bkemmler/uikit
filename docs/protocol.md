# uikit protocol, version 1

Language-neutral contract between an **application** (Python, PowerShell, Go, ...) and a
**renderer** (web page in a browser, or the native display program). Both renderers speak
exactly this protocol; the application does not need to know which one is connected.

Status: implemented by the Python library (`python/uikit/app.py`), the PowerShell library
(`powershell/uikit/uikit.psm1`), the Go library (`go/uikit/`), the web renderer (`web/`) and the native display program
(`native/`).

## Transport

- WebSocket, text frames, one JSON object per frame, UTF-8.
- The **application is the server**. For the web renderer it also serves the renderer files
  over HTTP on the same port.
- Local use: bind to `127.0.0.1` only, random free port, and a random access token (at least
  128 bits) created at start.
  - Web: the application opens `http://127.0.0.1:<port>/#token=<token>`. The token is in the
    URL fragment, so it is never sent in an HTTP request and never appears in server logs.
  - Native: the application starts the display program and passes URL and token in the
    environment variables `UIKIT_URL` and `UIKIT_TOKEN` (not on the command line, where other
    users could read them in the process list).
- Service use (LXC): bind as configured, no token; TLS and login are the reverse proxy's job.
  The application must be started with an explicit "no token" setting; the default is local.
- Login option (web renderer only, optional per library; implemented in Python): the
  application serves a login page at `/login` and identifies the browser by a session cookie
  (`HttpOnly`, `SameSite=Strict`, `Secure` with TLS). There is no token then. Without a valid
  session every page request is answered with a redirect to `/login` and `/ws` with HTTP 401.
  - `hello` carries no token; the session of the WebSocket request counts.
  - `init.state` gets the extra read-only entry `uikit.user` (login name) for this connection.
    `uikit` is a reserved top-level state key.
  - The reserved event name `uikit.logout` ends the session of the sending renderer. It is
    handled by the library and never reaches a handler; without the login option it does nothing.
  - When a session ends (logout, idle timeout, user removed or password changed) the
    application sends `error` with code `logged_out`; the renderer goes to `/login`.
- User header option (Python): a reverse proxy names the logged-in user in a configured
  header (e.g. `Remote-User`); without it every request gets HTTP 401. No token, no login page.
  `init.state` gets `uikit.user` as with the login option.
- Per-user state (login option or user header): the top-level key `me` belongs to each user.
  `init.state.me` is that user's copy, and patches on `me.…` go only to that user's renderers.
  A renderer's `change` on `me.…` changes only its own user's copy. Renderers need nothing
  special for it.
- Further HTTP paths on the same port (not part of the renderer protocol):
  - `/download/<key>` (Python, Go): one-time link of a `download` message (below). Valid once, for
    60 s, and in Python only with the session of the connection it was sent to (login option); in Go
    the application's own check (`Allow`) is asked.
  - Own paths of the application (`route`, Python): exact paths; `/`, `/ws`, `/login`, `/download/…`
    and renderer files are reserved. A non-public path needs the login cookie (login option)
    or else the access token as `Authorization: Bearer <token>`. Other methods than GET need
    the same origin.

## Message envelope

Every message is an object with a string field `type`. Unknown fields must be ignored.
Unknown message types are answered with `error` (`unknown_type`) and otherwise ignored.

## Session

```
renderer                         application
   | -- hello ------------------------> |
   | <------------------------- init -- |     (or error + close)
   | <------------------------ patch -- |     state changes, any time
   | -- change -----------------------> |     user edited a bound value
   | -- event ------------------------> |     user triggered a named event
   | -- rows_request -----------------> |     paged table needs rows
   | <------------------------- rows -- |
   | <----------------------- notify -- |     toast message
   | <------------------------ focus -- |     move the keyboard focus
   | <--------------------- download -- |     offer a file (web)
   | <---------------------- message -- |     for a script in the page (web)
   | <------------------------- link -- |     show these values in the address (web)
   | -- link -------------------------> |     Back or Forward in the browser (web)
   | <------------------ choose_file -- |     system file dialog (native)
   | <------------------------ close -- |
```

The application owns the state. The renderer never changes state on its own except through
`change`, which the application may accept, correct (by sending a `patch`) or ignore.

## Renderer -> application

### hello

First message after connecting. The application answers with `init` or `error`.

```json
{ "type": "hello", "protocol": 1, "renderer": "web", "token": "…", "lang": "de" }
```

| Field | Meaning |
|---|---|
| `protocol` | protocol version the renderer speaks |
| `renderer` | `"web"` or `"native"` |
| `token` | access token; omitted in service use |
| `lang` | preferred language code (browser or system setting), optional |
| `geometry` | native only: `{ "x", "y", "width", "height" }` of the window in screen pixels, optional; the library passes it on with `uikit.connect` |
| `link` | web only, optional: the values of the address (`?view=tasks&task=123`) as an object of strings |
| `opened` | web only, optional: `true` in the first `hello` of a page, `false` when it only connects again |

### link (web, Python)

Back or Forward changed the address. `{}` is the plain address.

```json
{ "type": "link", "params": { "view": "tasks", "task": "123" } }
```

The application ignores more than 20 values, values that are no strings, and more than 2000
characters. Without a handler for `uikit.link` it ignores the message. PowerShell and Go do not know it.

### ping (web)

`{ "type": "ping" }` asks whether the connection still works; a web page does not see WebSocket
pings. The type stays unknown on purpose: every application, older ones too, answers it with `error`
(`unknown_type`), in order with the other messages, and the page takes that as the answer. An
application with a login must not count `ping` as activity of the user.

The page asks every 30 s, when its tab is shown or hidden, and when the network returns. Without any
message within 10 s (60 s if it has sent something else since the last answer) it connects again.

### change

The user changed a value bound with `value`, `selected`, `open` or `view`. Sent on every change of a
checkbox, switch, select, tab, selection or dialog close; for text inputs when the field
loses focus or Enter is pressed, and before any `event` of the same element. An input with
`live: true` also sends `change` and its `on_change` while typing, about 150 ms after the last key.

```json
{ "type": "change", "path": "filter.text", "value": "192.168" }
```

A table or split with `view` sends the whole object at that path when the user has dragged a column
or the divider (on release) or sorted. There is no event for it. The renderer keeps keys it does not know and
ignores entries that do not fit the template:

```json
{ "type": "change", "path": "me.view.devices", "value": { "widths": { "name": 220 }, "sort": { "key": "name", "dir": "asc" } } }
{ "type": "change", "path": "me.view.main", "value": { "ratio": 0.35 } }
```

### event

A named event from the template (`on_click`, `on_submit`, `on_select`, ...).

```json
{ "type": "event", "name": "device.open", "source": "devices", "data": { "row_key": 42 } }
```

| Field | Meaning |
|---|---|
| `name` | event name from the template |
| `source` | `id` of the element, omitted if it has none |
| `data` | optional details, see below |

| Template property | `data` |
|---|---|
| `on_click`, `on_submit`, `on_close`, `on_focus` | none (but see `secrets` below) |
| `on_change` | `{ "value": … }`; from an input of the kinds `date`, `time`, `datetime` and `number` also `"invalid": true`, see rule 4 under "Resolving texts and bindings" |
| `on_select`, `on_activate` (table) | `{ "row_key": … }` |
| `on_click` of a table's `context_menu` entry | `{ "row_key": … }`, the row that was right-clicked (`null` if none) |
| `on_click` of a table column | `{ "row_key": …, "key": … }`, `key` is the column's |
| `on_edit` (table) | `{ "row_key": …, "key": …, "value": … }`: `value` is a boolean (`edit: "checkbox"`) or a string (`edit: "text"`) or the `value` of the chosen option (`edit: "select"`, since 0.35.0); in a column with `format` the neutral value, i.e. a number or `null` for the number formats. There is no `change` for a cell; the application checks `key` and `value` and sends the rows as a `patch` (paged table: a reset, then new `rows`), or leaves them. To refuse a value with a reason it sends the row with a text in the field that the column names in `error` (since 0.35.0). The renderer sends no `on_edit` for a cell whose row has the field set that the column names in `locked` (since 0.36.0), except for a text that was being typed when the lock came; the application must not rely on it |
| `on_select`, `on_activate` (tree) | `{ "node_id": … }` |
| `on_sort` | `{ "key": "name", "dir": "asc" }`, `dir` is `asc`, `desc` or `none`. Also sent once when the window is built with a sort remembered in `view`; not when a `patch` changes `view` |
| `on_key` (`keys` of window or dialog) | the entry's `data` unchanged, or none |
| `on_blur` (window) | none |
| `on_close` (window, native only) | `{ "geometry": { "x", "y", "width", "height" } }` |
| `on_message` (window, web only) | the JSON object a script posted to the page, unchanged; the last one again after each `init` that follows a `hello` |

`on_submit` is only sent when all inputs of the surrounding window or dialog pass their
validation; otherwise the renderer shows the messages and sends nothing. The same applies to
`on_click` of a button with `validate: true`.

**Secret inputs** (`secret: true`): their text is never part of the state and never sent as
`change`. A button's `on_click` and an input's `on_submit` carry the secret inputs of the same
window or dialog as `data.secrets`, keyed by `id`:
`{ "secrets": { "pin": "4711" } }`. The renderer empties those fields right after sending,
and when their dialog closes. Events without secret inputs in their window or dialog have no
`secrets` key.

`on_focus` (input, select) is sent when the element gets the keyboard focus.

The reserved event names `uikit.logout` (ends the own login), `uikit.connect`,
`uikit.disconnect` and `uikit.link` are handled by the library. The last three are
refused from a renderer: the library calls the handlers of `uikit.connect` and `uikit.disconnect`
itself after a renderer got its `init` and when its connection ends, with
`{ "renderer": "web" | "native", "user": name | null }`, and that of `uikit.link` with the values of a
link from `hello` or `link`.

### rows_request

A table with `paged: true` needs rows. The renderer asks for what it is about to show and
may ask ahead. Sorting is included so the application can answer in the right order.

```json
{ "type": "rows_request", "id": "devices", "offset": 200, "count": 100, "sort": { "key": "name", "dir": "asc" } }
```

## Application -> renderer

### init

Everything the renderer needs. The template is sent inline, so the renderer needs no file access.

```json
{
  "type": "init",
  "protocol": 1,
  "template": { "uikit": 1, "root": { "type": "window", "title": "@app.title", "children": [] } },
  "theme": { "uikit_theme": 1, "name": "default" },
  "mode": "light",
  "lang": "de",
  "i18n": { "app.title": "Netwatcher" },
  "state": { "filter": { "text": "" }, "devices": [] }
}
```

| Field | Meaning |
|---|---|
| `template` | template document (`schema/template.schema.json`) |
| `theme` | theme document (`schema/theme.schema.json`) |
| `mode` | `"light"`, `"dark"` or `"system"` |
| `lang`, `i18n` | chosen language and its flat key -> text table |
| `region` | optional: region for formats, e.g. `"de-CH"` or `"iso"`; without it the renderer takes the one of its browser or system |
| `state` | complete application state |

`init` may be sent again at any time (template, theme or language changed, e.g. by the
designer); the renderer then rebuilds the window and keeps the connection.

### patch

Changes to the state after `init`. Operations are applied in order.

```json
{ "type": "patch", "ops": [
  { "path": "status.count", "value": 17 },
  { "path": "devices.3.online", "value": false },
  { "path": "filter.error", "remove": true }
] }
```

- `path` is dot-separated; a numeric segment is a list index.
- `value` replaces what is at the path (any JSON value, including whole lists or objects).
  Missing parent objects are created.
- `remove: true` deletes the key or list item.
- There are no insert/move operations in version 1: to change the length of a list, send the
  whole list. Large lists belong in a paged table.

### rows

Answer to `rows_request`, or unsolicited after the data of a paged table changed.

```json
{ "type": "rows", "id": "devices", "offset": 200, "total": 100000, "rows": [ { "id": 201, "name": "nas" } ] }
```

A `rows` message with `"reset": true` tells the renderer to drop all cached rows of this
table and request again (after filter or sort changes on the application side).

### notify

Short message (toast). Not part of the template, because it has no place in the layout.

```json
{ "type": "notify", "level": "success", "text": "Export saved", "timeout": 4 }
```

`level`: `info`, `success`, `warning`, `error`. `timeout` in seconds, `0` = until dismissed;
default 4, errors default to 0. `text` may be an `@key`.

Optional: `"desktop": true` asks for a message of the desktop instead of the toast, and `event` names the
event (without `source` and `data`) a click on it sends. A renderer that cannot show one shows the toast and
ignores `event`; at present only the native renderer on Linux can. The text goes into no log.

### focus

Moves the keyboard focus to the element with this `id`. The native renderer handles inputs only.

```json
{ "type": "focus", "id": "name" }
```

### download

Offers a file for saving. The web renderer fetches `url` (same origin, path `/download/…`
only) and saves it as `name`. The native renderer ignores it; the library does not send it to
native connections and logs a warning instead.

```json
{ "type": "download", "url": "/download/Xb3…", "name": "devices.csv" }
```

### message

Hands `data` (a JSON object) to the scripts in the page, e.g. a browser extension, with
`window.postMessage` to the page's own origin. The web renderer drops it if the template's window has
no `on_message`, and does not send it back as an event. The library does not send it to native
connections and logs a warning instead.

```json
{ "type": "message", "data": { "type": "open", "url": "https://nas.example" } }
```

The other direction is the event `on_message`: the renderer takes messages from the same window and
origin only, JSON objects up to 16 KB (16384 bytes).

### link (to the renderer, web, Python)

Show these values in the address of the browser; `{}` is the plain address. `push: true` adds a
history step, `false` replaces the current one. The same values as shown change nothing.

```json
{ "type": "link", "params": { "view": "tasks", "task": "123" }, "push": true }
```

### choose_file

Opens the system's file dialog (native renderer only; the library does not send it to web
connections and logs a warning instead). The renderer answers with an `event` named `event`
and `data` `{ "path": "/home/…/case.estcase" }`, or `{ "path": null }` when the user cancels.

```json
{ "type": "choose_file", "event": "case.opened", "mode": "open", "filters": { "Tax case": "*.estcase" }, "name": null }
```

| Field | Meaning |
|---|---|
| `mode` | `open` (pick a file), `save` (choose a new file name), `folder` (pick a folder) |
| `filters` | display name -> patterns separated by `;`, `,` or spaces, e.g. `"*.png; *.jpg"` |
| `name` | suggested file name (`save`), or `null` |

The native window waits while the dialog is open.

### window

Controls the native window (native renderer only; the library does not send it to web
connections). Only the fields present change.

```json
{ "type": "window", "visible": true, "focus": true, "position": "pointer", "size": [480, 600], "on_top": true }
```

| Field | Meaning |
|---|---|
| `visible` | show or hide; a hidden window keeps its connection |
| `focus` | `true`: bring the window to the front with the keyboard focus |
| `position` | `[x, y]` in screen pixels, or `"pointer"` (at the mouse; X11 only) |
| `size` | `[width, height]` |
| `on_top` | keep above other windows |
| `maximized` | `true`: maximize, `false`: restore |

The renderer keeps the window fully on the screen. On Wayland `position`, `"pointer"` and
`focus` have no effect; the renderer logs that once.

### close

The application ends the session; the renderer closes the window (native) or shows a
"session ended" notice (web).

```json
{ "type": "close" }
```

## Both directions

### error

```json
{ "type": "error", "code": "protocol_mismatch", "message": "renderer speaks 2, application speaks 1" }
```

| Code | Sent by | Meaning |
|---|---|---|
| `protocol_mismatch` | application | versions differ; connection is closed |
| `bad_token` | application | token missing or wrong; connection is closed |
| `logged_out` | application | login option: the session ended; the web renderer opens `/login` |
| `bad_message` | both | not JSON, no `type`, or required field missing |
| `unknown_type` | both | message type not known in this version |
| `web_only` | renderer (native) | template uses web-only elements; `message` lists them, renderer exits |
| `template_invalid` | renderer | template does not match the format version it supports |

## Versioning

- `protocol` is an integer. It is raised only for changes an old peer cannot ignore.
  New optional fields and new message types do not raise it.
- Template (`uikit`) and theme (`uikit_theme`) carry their own version numbers, independent
  of the protocol version.
- A renderer must refuse a template with a higher format version than it knows
  (`template_invalid`) and must still render lower ones.

## Resolving texts and bindings (renderer rules)

1. A string starting with `@` is replaced by the entry of the `i18n` table; a missing key is
   shown as the key itself.
2. In the result, every `{path}` is replaced by the state value at that path (empty string if
   missing). A property whose schema type is *binding* (`value`, `rows`, `selected`, `open`,
   `view`, `nodes`, `data`, bound `options`) is not text: it refers to the value itself.
3. Conditions (`visible`, `enabled`): `true`/`false`; `{path}` is true if the value is not
   `false`, `null`, `0`, `""`, `[]` or missing; `{!path}` is the opposite;
   `{ "path": p, "eq": v }` / `{ "path": p, "ne": v }` compare with JSON equality.
4. `{path|format}` in a text, `format` of a table column or chart series and `x_format` of a chart (`date`, `time`, `datetime`, `number`,
   `number:0` to `number:6`) write the value as the region does, by the table in `web/regions.js`. State,
   events and changes keep the neutral value (`2026-12-26`, `14:05`, `1234.5`). A value that does not
   fit the format is shown as it is. `tests/regions.json` holds examples every renderer has to meet.
   Inputs of the kinds `date`, `time`, `datetime` and `number` show their value the same way, without
   thousands separators, and take the form of the region and ISO. `change` and `on_change` carry the neutral
   value; for a text that is neither they carry `""`, for a number `null`. `on_change` then has `"invalid": true`
   and is also sent if the value was empty before; once per refused text, and once more without `invalid` when it is
   deleted. The text itself is never sent. `tests/fields.json` holds
   examples (text, kind, region, value or `false`) every renderer has to meet.
   Cells with `edit: "text"` and `format` take the same texts; a refused one sends no `on_edit`.
5. A region that is not in the table takes the entry of the same country, a language alone its own
   country (`de` is `de-DE`, `en` has none), everything else `iso`.
