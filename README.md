# uikit

UI framework for data-centric applications: **one template, two renderers** (web in the
browser, native display program), driven by a language-neutral JSON protocol.
Requirements and status: [REQUIREMENTS.md](REQUIREMENTS.md) (German).

**State of the project:** format, protocol, check command, the web renderer and the Python
library exist. The catalog application runs in the browser. The native display program
(Rust + egui, `native/`) builds and runs the catalog on Linux/X11 (2026-12-20); a
Windows program can be built too but has not been run there, macOS is only prepared. The
PowerShell library (`powershell/uikit/`) passes its self-test on Linux; it has not been run on
Windows or macOS and not yet been looked at in a real browser. The Go library (`go/uikit/`) passes
its tests on Linux and compiles for Windows and macOS. The designer has a start page, an
element tree, a palette, a properties panel, dragging and writes a start script for PowerShell; it
passes its click tests in Firefox on Linux and has not been run on Windows or macOS. The web renderer has logic tests, click
tests in Firefox and was reviewed by hand with the catalog.

## Quick start

Prerequisite: Python 3.9 or newer, no packages. A current browser.

```bash
python3 catalog/app.py
```

Opens the catalog (every element once) in the browser. With `--no-browser` the address
including the access token is printed instead; `--port N` sets a fixed port, `--verbose`
turns on debug logging. Column widths, sorting and splitter position are remembered in
`catalog/view.json` (`--view FILE` for another file).

## Screenshots

The catalog in the web renderer, with the made-up test data of `catalog/state.json`:

| Inputs | Tables |
|---|---|
| ![Inputs tab: form grid with every input type](docs/images/catalog-inputs.png) | ![Tables tab: stat tiles, progress bar, device table with badges, paged table, tree table](docs/images/catalog-tables.png) |
| **Charts, dark mode** | **Dialog** |
| ![Web only tab in dark mode: tree, line chart and stepped up/down chart](docs/images/catalog-charts-dark.png) | ![About dialog over the Inputs tab](docs/images/catalog-dialog.png) |

The pictures are taken by `python3 tools/readme_screenshots.py` (needs Firefox); run it again
after a visible change. The native display program is not pictured.

## Layout

| Path | Content |
|---|---|
| `python/uikit/` | Python library: WebSocket server, state, events (`app.py`), the check command (`check.py`) and the optional login (`auth.py`). |
| `powershell/uikit/` | PowerShell 7 library (`uikit.psm1`), same protocol and behaviour as the Python library. |
| `powershell/Start-UikitCatalog.ps1` | The catalog application driven by the PowerShell library; example of its use. |
| `powershell/examples/` | Browser GUI for an existing PowerShell script, see "GUI for an existing script". |
| `go/uikit/` | Go library, same protocol; see "Go library". |
| `go/catalog/` | The catalog application driven by the Go library; example of its use. |
| `go.mod`, `assets.go` | Go module; embeds `web/`, `themes/` and `schema/` into Go programs. |
| `web/` | Web renderer (`index.html`, `uikit.js`, `uikit.css`, `core.js`, `diagnostics.js`) and vendored libraries (`vendor/`). |
| `catalog/app.py` | Catalog application: example for every part of the Python library. |
| `designer/` | Designer: start page, palette, element tree, properties and live preview, plus the JSON text with schema help (`app.py`, `web/`). |
| `native/` | Native display program `uikit-native` (Rust + egui), see "Native display program". |
| `.github/workflows/native.yml` | Builds and tests `uikit-native` for Windows and macOS on GitHub, started by hand. |
| `schema/template.schema.json` | Template format, version 1 (JSON Schema). Point your editor at it for completion. |
| `schema/theme.schema.json` | Theme format, version 1. |
| `themes/default.theme.json` | Default theme, light and dark. |
| `docs/protocol.md` | Protocol between application and renderer, version 1. |
| `docs/gap-check-prompt.md` | Prompt for a Claude session in another project: lists what uikit cannot do yet (`FRAMEWORK-GAPS.md`) before that project is rebuilt. |
| `catalog/` | Catalog template showing every element once, with test state and DE/EN texts. |
| `tools/uikit_check.py` | Check command for templates and themes (wrapper around `python/uikit/check.py`). |
| `tools/uikit_user.py` | Maintains the user file of the login option. |
| `tools/readme_screenshots.py` | Takes the README screenshots (`docs/images/`) with a headless Firefox and made-up data. |
| `docs/images/` | README screenshots. |
| `tools/collect_gaps.py` | Copies the `FRAMEWORK-GAPS.md` of the neighbouring projects into this folder, see "Collecting gap files". |
| `tests/` | Self-tests: check command, Python, PowerShell and Go library, catalog application, web logic, clicks in a browser. |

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
  contain `{path}` placeholders, also with a format: `{due|date}`, see "Dates and numbers by region".
- `on_*` properties are event names sent to the application. Templates contain no logic.
- `visible` / `enabled` accept `true`/`false`, `{path}`, `{!path}` or
  `{ "path": "form.kind", "eq": "server" }` (also `ne`).
- Messages (toasts, messages of the desktop) are not template elements; the application sends `notify` (see "Messages of the desktop").

Elements: run `python3 tools/uikit_check.py --list-elements`. Elements listed as `web only`
(tree, chart, embed) are refused by the native renderer.

Additions from project gap files (NetWatcher, 2026-12-19):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `stat` element | anywhere | Tile with a large `text` and a `label`. With `on_click` the tile is a button (click, Tab, Enter/Space). | yes |
| `active` | stat | Condition like `visible`; marks the tile (primary-coloured border, `aria-pressed` on clickable tiles), e.g. the statistic filter in use. Only the application sets it. | yes |
| `visible`, `enabled` | tab | Conditions on a single tab. If the open tab is hidden, the first visible tab opens (the `tabs` value and `on_change` follow). | yes |
| `badges` | table column | `{ "online": "success", "offline": "danger" }`: cell value to colour (`neutral`, `primary`, `success`, `warning`, `danger` or `#rrggbb`), or `{path}` to such a mapping in the state, see "Free colours". A list cell gives one badge per entry; values without an entry are neutral. | yes |
| `visible` | table column | Condition like on elements. A column chooser is built in the template: one checkbox per column, bound to the state path of the condition. | yes |
| `suggestions` | input | `{path}` to a list of strings offered while typing (contains, at most 8); free text stays allowed. Arrow keys, Enter, Escape. | ignored |
| `label` | table, tree, chart | Name announced by screen readers, not shown; see "Accessibility". | ignored |
| `stepped` | chart | Line chart drawn as steps. | (web only) |
| `y_labels` | chart | `{ "0": "@chart.down", "1": "@chart.up" }`: the Y axis shows exactly these values with their text. Keys must be numbers. | (web only) |
| `x_format`, `format` of a `y` entry | chart | Format of the labels and of a series, see "Dates and numbers by region". (since 0.34.0) | (web only) |

Additions from the gap files of clipboard, screenshot and taxme (2026-12-19):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `tooltip` | button, input, select, checkbox, switch, stat, text | Text shown on hover (browser `title`). | yes |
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
| `title` | column, grid | Shows the box as a card: border, surface colour and this heading. | yes, the surface colour since 0.37.0 |
| `context_menu` | table | List of menu entries (like `menu` items, shortcuts ignored). A right click selects the row and opens the menu; `on_click` gets `{"row_key": …}`. | yes, see limits |
| `image` element | anywhere | `src`: `data:image/png;base64,…` or `data:image/jpeg;base64,…` (usually `{path}`); anything else shows nothing. Optional `width`, `height` (px), `fit` (`contain`, `cover`), `alt` (native: for screen readers, untested). No images in table cells. | yes |

Additions of package E1 (2026-12-20):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `visible` | menu item | Hides the entry (condition, e.g. `{"path": "me.role", "eq": "admin"}`); a hidden entry's shortcut does nothing. Table `context_menu` entries too. | yes |
| `kind: "time"`, `kind: "datetime"` | input | Value `HH:MM` or `YYYY-MM-DDTHH:MM` (local time, no zone). The field itself speaks the region, see "Dates and numbers by region". | yes, `datetime` without a picker |
| `variant` | stat | `neutral` (default), `primary`, `success`, `warning`, `danger` or `{path}`, so the application decides (e.g. red only while a count is above 0). Border and number take the colour; an `active` tile gets a light background of it. Unknown values show as neutral. | yes |
| `columns` | grid | Now a maximum: on a narrow window the grid uses fewer columns (at least 10rem each). | fixed columns |

Additions of package D (2026-12-20):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `keys` | window, dialog | Shortcuts without a button: `[{"key": "Alt+1", "on_key": "pick", "data": {"slot": 1}, "enabled": condition}]`. Keys as `shortcut`, plus `Escape`, the arrow keys, `PageUp`/`PageDown` and `Tab` with a modifier, and single keys (see "Single keys"). While a dialog is open only its keys work; a dialog's `Escape` is taken (it closes the dialog). The event has `source` = the window or dialog id and the entry's `data`. The check command reports keys used twice, also against button shortcuts, and warns for `Ctrl+N`, `Ctrl+T`, `Ctrl+W`, `Ctrl+Tab` (the browser keeps them). | yes |
| `navigates` | input | `"<table id>"`: Up/Down and PageUp/PageDown in the field move the table's selection, the focus stays in the field; Enter stays `on_submit`. | yes, see limits |
| `on_blur` | window | Event when the window loses the keyboard focus (browser: the tab or window). | yes |
| `on_close` | window | With it, ✕ no longer ends the program: the event arrives with `data.geometry` `{x, y, width, height}` and the application decides, e.g. `app.window(visible=False)`. Without it nothing changes. | yes (web: ignored) |
| `hidden` | window | `true`: the native window starts invisible until `app.window(visible=True)`. | yes (web: ignored) |
| `tray` element | directly in the window | Icon in the system tray: `icon` (PNG data URL or `{path}`), `tooltip`, `on_click` (left click, `source` = the tray id), `items` (menu on right click, like `menu` items). Linux only (StatusNotifierItem); without a tray host (e.g. GNOME without the AppIndicator extension) the program logs one line and runs on. | Linux only (web: ignored) |
| `checked` | menu item | Condition; shows a tick in the main menu and the tray. The renderer never changes it, the application does (e.g. in the entry's `on_click`). | yes |

Additions of package E2 (2026-12-20):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `repeat` element | anywhere | `{"type": "repeat", "items": "{list}", "children": [one child]}`, with `gap`/`padding`: draws the child once per list entry, one below the other. Inside, `{.field}` and `{.}` (also a condition `path` like `".paid"`) refer to the entry; `change` arrives with the full path (`list.2.field`), events from an entry carry `data.index`. The application adds and removes entries itself with `app.set("list", …)`; for an empty list use a `text` with `"visible": "{!list}"`. Allowed inside: `row`, `column`, `grid`, `text`, `input` (not `secret`), `select`, `checkbox`, `switch`, `button`, `stat`, `progress`, `image`, since E4 `repeat`, and since E5 `table` and `tabs` (see below). An `id` inside an entry is not unique. | yes |
| `align` | input, text | `start` (default), `center`, `end`, e.g. `end` for amounts. | yes; a text only where it is wider than its words (in a column, or with `grow`) |

Additions of package E3 (2026-12-20):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `width` | dialog | Width in pixels (at least 200), never wider than the window. Without it the default width (web about 31rem). | yes |
| `height` | dialog | Height in pixels (at least 150) including the title, never higher than the window. The content scrolls in it; children with `grow` fill it. Without it the dialog is as high as its content: `grow` then shares no height, a table stays 240 px high. | yes |
| `rows` | input | Visible lines (1–30) of a `kind: "multiline"` input; the check refuses it on other inputs. The field does not grow with its text. | yes, for its width see "Known limits" of the native program |

Additions of package E4 (2026-12-20):

| Property | Where | Meaning | Native |
|---|---|---|---|
| nested `repeat` | inside a `repeat` entry | A `repeat` may hold another `repeat`, e.g. `"items": "{.phones}"`. Inside the inner one, `{.x}` refers to the innermost entry. Events carry `data.index` (innermost) and `data.indexes` (all levels, outer first, e.g. `[contact, phone]`). | yes |
| `table` and `tabs` in an entry | inside a `repeat` entry | `"rows": "{.invoices}"` shows the entry's own list; events carry `data.index`/`data.indexes`. The table is as tall as its rows, without its own scrollbar; `paged` is refused (the check reports it), `tree` works. Bind tabs with `"value": "{.tab}"`: unbound, each entry keeps its open tab only until the list's length changes, then the first tab is open again (the same holds for an unbound table selection and sort). | yes |
| dialog for an entry | outside the `repeat` | A `dialog` stays refused inside an entry. Put one dialog outside the list; a button in the entry sends `data.index`, the application copies the entry to e.g. `edit`, opens the dialog, and on save writes it back with `app.set("list.<i>", …)`. The catalog's Contacts card shows it (`contacts.edit`). | yes |
| `tree` | table | `true`: rows may have `children` (a list of rows, any depth); the first column is indented and gets an open/close toggle. Rows start closed; the renderer remembers which are open across new rows as long as their `row_key` stays. `row_key` must be unique over all levels. `selected`, `on_select`, `on_activate`, `context_menu` work as before; sorting stays with the application (`on_sort`, sort the children too). Not with `paged` (the check refuses it). | yes; the toggle is a small button (▸/▾) before the first cell |
| `richtext` | element | Native too since E4, the same markdown subset as in the web (`#`–`###`, paragraphs, `-` lists, bold, italic, code, http(s) links open in the default browser). | yes |
| date picker | input `kind: "date"` | A calendar button beside the text field; typing still works. Web: the browser's own calendar, in the browser's language, also for `datetime`. Native: egui's picker (English labels, week starts Monday); it opens on the field's date, or today if the field is empty or invalid; pick a day, then **Save**. Both send the same `change` as typing. `time` has no picker. | yes, not for `datetime` |

Editable table cells (2026-12-22):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `edit` | table column | `"checkbox"`, `"text"` or `"select"` (since 0.35.0): the cells of this column can be changed. The table needs `on_edit`; not together with `on_click`, and `badges` only with `"select"` (the check reports both). It applies to the whole column; `locked` takes single cells out. | yes |
| `options` | table column with `edit: "select"` | The choices as for a `select` element: a list of `{ "value", "label" }` or `{path}` to one. The same for every row. (since 0.35.0) | yes |
| `error` | table column with `edit` | Name of a field of the row, e.g. `"note_error"`. While it holds a text, the cell is marked and shows it as the reason for a refused edit. (since 0.35.0) | yes |
| `locked` | table column with `edit` | Name of a field of the row, e.g. `"note_locked"`. While it is set, this cell cannot be edited, see "Locked cells". (since 0.36.0) | yes |
| `on_edit` | table | Event of a changed cell: `{"row_key", "key", "value"}`. In a column with `format` the value is neutral, see "Dates and numbers by region". | yes |
| `on_click` | table column | The cell is a button (also with `badges`): `{"row_key", "key"}`. An empty cell shows no button. | yes; with several badges each one is its own button |

A cell never writes: until the application sends new rows it shows the old value again. So the
handler checks `key` and `value` itself, changes its row and sets the list (`app.set("devices", …)`),
or, for a `paged` table, calls `refresh_rows`. The catalog's devices table shows it
(`device.edit` in `catalog/app.py`).

A click on a text cell selects the row and opens the field; F2 goes to the first text or select cell of the
selected row. Enter or leaving the field commits, Escape discards, Tab commits and goes to the next
text or select cell of the row. Unchanged text sends nothing, and text for a row that was deleted meanwhile
is dropped (with `paged` the application has to check that). Checkboxes and buttons do not select the row.

Select cells and the reason for a refused edit (since 0.35.0):

```json
{ "key": "state", "title": "State", "edit": "select", "error": "state_error", "badges": { "done": "success" },
  "options": [ { "value": "open", "label": "Open" }, { "value": "done", "label": "Finished" }, { "value": "", "label": "None" } ] }
```

```python
@app.on("task.edit")
def task_edit(data):
    row = next((r for r in tasks if r["id"] == data["row_key"]), None)
    if row and data["key"] == "state":
        refused = data["value"] == "done" and row["hours"] is None
        row["state_error"] = "Enter the hours first" if refused else ""
        if not refused:
            row["state"] = data["value"]
        app.set("tasks", tasks)
```

- A click selects the row and opens the list; a choice sends `on_edit` with the `value` at once, Escape leaves the
  cell as it is. By keyboard Space opens the list, and a letter chooses without opening it. In the browser the
  arrow keys on a closed list choose too, as in every list of the browser.
- The cell shows the `label`, with `badges` as a coloured mark (the colour goes by the `value`). Filter, print and CSV
  take the `label`, sorting goes by the `value`. A value that is no option is shown as it is.
- A cell can only be emptied if there is an option for it, e.g. with the value `""`.
- `edit: "select"` does not go together with `format`. There is no list per row, no multiple choice and no search.
- A cell with an `error` text gets a red border and a warning sign. The text appears under the pointer and when the cell is
  opened; screen readers read it out, right away if it answers the last edit. It is not part of the filter, print or CSV.
- The application decides what the row holds meanwhile: the old value, or the refused one so that it can be corrected. The
  mark stays until the application empties the field, so do that when a valid value comes.
- Safari closes an open list when new rows arrive; other browsers and the native window keep it open.
- An older native program does not know both; build it again.

The catalog's tree table shows both: the tax column, and an amount below 0 (`receipt.edit` in `catalog/app.py`).

Locked cells (since 0.36.0):

```json
{ "key": "amount", "title": "Amount", "edit": "text", "locked": "booked" }
```

- Where the row has `"booked": true` (or a text, or a number other than 0), the cell cannot be edited. Where the field is
  missing, `false`, `0` or empty, it can. To lock a whole row, let all its editable columns name the same field.
- A locked text or select cell looks and acts like a cell without `edit`: a click selects the row, F2 and Tab pass it
  over. A locked checkbox is greyed out. An `error` text is still shown.
- If a cell is locked while somebody types in it, the text is still sent.
- **The lock is only for display.** A client can send `on_edit` for any cell, so the handler still has to check whether
  the row may be changed.
- An older native program ignores `locked` and lets the cells be edited; build it again.

In the catalog the groups of the tree table are locked.

Dates and numbers by region (since 0.32.0):

The application keeps sending neutral values, the window writes them as the chosen region does:

```json
{ "type": "text", "text": "Due {due|date}, total {sum|number:2}" },
{ "type": "table", "rows": "{invoices}", "columns": [ { "key": "due", "title": "Due", "format": "date" } ] }
```

| Format | Value the application sends | `de-DE` | `en-US` | `iso` |
|---|---|---|---|---|
| `date` | `2026-12-26` or with a time | 26.12.2026 | 12/26/2026 | 2026-12-26 |
| `time` | `14:05`, `14:05:09` or with a date | 14:05 | 2:05 PM | 14:05 |
| `datetime` | `2026-12-26 14:05`, also with `T`, seconds and a time zone | 26.12.2026 14:05 | 12/26/2026 2:05 PM | 2026-12-26 14:05 |
| `number` | `1234.5` | 1.234,5 | 1,234.5 | 1234.5 |
| `number:2` (0 to 6 decimals, rounded) | `1234.5` | 1.234,50 | 1,234.50 | 1234.50 |

- **Which region:** the one chosen with `set_region`, else the fixed one of the application
  (`App(region="de-CH")`, `New-UikitApp -Region`; in Go call `SetRegion` before `Run`), else the one of the browser or
  the system, else ISO. It is independent of the language. uikit does not remember the choice; store it
  in the application if you want that.
- Regions: `de-DE`, `de-AT`, `de-CH`, `fr-CH`, `it-CH`, `fr-FR`, `it-IT`, `es-ES`, `nl-NL`, `pl-PL`, `en-GB`,
  `en-US` and `iso`, all in `web/regions.js`. A region that is not in there takes the one of the same
  country, otherwise ISO; English without a country is ISO.
- Without a format everything looks as before. A value that is no valid date or number appears unchanged.
- A time with a time zone (`Z`, `+02:00`) is converted to the local time of the viewer, a plain date
  never. Seconds are not shown.
- Sorting goes by the value, filter and print by what is seen. The CSV file is written by region too, but
  without thousands separators, so Excel in that region reads the numbers.
- `format` does not go together with `badges`, `edit: "checkbox"` or `edit: "select"` in the same column.
- An older native program does not know the formats; build it again.

Input fields of the kinds `date`, `time`, `datetime` and `number` follow the same region by themselves, also in
existing applications (since 0.33.0). The application still gets `2026-12-26`, `14:05`, `2026-12-26T14:05` and `1234.5`.

- **Accepted** is what the region writes and always ISO: with `de-DE` `26.12.2026`, `1.2.26` and `2026-12-26`. On
  leaving, the field shows the full form (`01.02.2026`). Two-digit years up to 49 are 20xx, from 50 on 19xx; a region
  whose date begins with the year wants four digits. `en-US` takes `2:05 PM` and `14:05`.
- **Numbers** take the decimal sign of the region and its thousands separators where they belong. With `de-DE`
  `1.234,5` is right and `1234.5` or `0.125` is refused, because it could mean something else. The field shows no
  thousands separators.
- **Anything else** is refused: the message of the field (`message` or "Invalid value") names the expected form, e.g.
  `(DD.MM.YYYY)`. The application then gets `""`, for a number `null`, and the text stays for correcting until
  the application sets the value, e.g. for a reset.
- **`on_change` tells a refused text from an emptied field** (since 0.34.0): its data is then
  `{"value": "", "invalid": true}` (`null` for a number), also when the field was empty before. What was typed is not
  sent. The same refused text is reported once; when the user deletes it, `on_change` comes without `invalid`. A
  handler that deletes something on an empty value should look at `data.get("invalid")` first.
- A `live` field sends when the text is written out in full, otherwise on leaving.
- Seconds or a time zone in the value are not shown; they stay as long as nobody changes the field.
- In the browser these are text fields now: number fields have no up and down arrows any more. Where a browser cannot
  open its calendar from a button (e.g. in a frame of another site), typing remains.

Table cells with `edit: "text"` and a `format` do the same (since 0.34.0); without `format` a cell stays plain text:

```json
{ "key": "due", "title": "Due", "format": "date", "edit": "text" }
```

- The open cell shows the value without thousands separators and accepts what an input field of that kind accepts. It has
  no calendar.
- `on_edit` brings the neutral value: a number as a number, a date as `2026-12-26`, an emptied cell `null` (number)
  or `""`.
- A text that is refused keeps the cell open on Enter and Tab, with a red border and the expected form. Clicking
  elsewhere closes it: the old value stays, a message says so, and there is no `on_edit`.

Charts follow the region too (since 0.34.0, web only): the numbers at the Y axis, in the tooltip and in the table for
screen readers.

```json
{ "type": "chart", "kind": "line", "data": "{sales}", "x": "day", "x_format": "date",
  "y": [ { "key": "sum", "label": "Sum", "format": "number:2" } ] }
```

- `x_format` takes every format above and changes only the labels; the points stay evenly spaced, also when days are missing.
- `format` of a series takes `number` and `number:0` to `number:6`. The Y axis follows the first series.
- `y_labels` wins over `format`, and is shown in the tooltip too.

Filter and CSV file (2026-12-22):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `filter` | table | `{path}` to a search text, usually the `value` of an input (give it `live`, then the table follows while typing). Shows only rows in which every word occurs in some visible column, upper and lower case are the same. Searched is the text as shown; checkbox columns do not count. In a `tree` the rows above a hit stay and are open while filtering. Not with `paged`. | yes |
| `csv` | button, menu entry, `context_menu` entry | `"<table id>"`: a click saves what the table shows as a CSV file named `<table id>_<date>.csv`. `on_click` may then be left out. Not for `paged` tables and tables in a `repeat` (the check reports it). | yes, asks where to save |
| `shown` | button | `"<table id>"`: `on_click` brings the `row_key` values of the rows the filter shows as `shown`, e.g. to tick or delete them. Do not repeat the filter in the application: it does not know how the window writes dates and numbers. Same tables as `csv`. (since 0.32.0) | yes |

```json
{ "type": "input", "label": "Search", "value": "{ui.find}", "live": true },
{ "type": "button", "text": "Save as CSV", "csv": "devices" },
{ "type": "table", "id": "devices", "rows": "{devices}", "filter": "{ui.find}", "columns": [ … ] }
```

- The filter does not touch the selection: a selected row that is filtered out stays selected, without
  an event. A "Delete" button then acts on a row nobody sees; clear `selected` in the input's
  `on_change` if that matters.
- The file holds the filtered rows in the order shown and the visible columns with their titles; a
  tree with all levels, also closed ones, without indentation. Checkboxes are `1`/`0`, numbers and
  dates as the application supplies them.
- Format, fixed: semicolon, UTF-8 with BOM, CRLF (opens directly in a German Excel). Text that starts
  with `=`, `+`, `-` or `@` gets a `'` in front so that a spreadsheet does not run it as a formula;
  numbers such as `-5` stay as they are.
- A `paged` table is filtered by the application, which also builds the file:

```python
@app.on("log.find")                  # on_change of the search field, value {ui.find}
def find(data):
    app.refresh_rows("log")

@app.rows("log")
def log_rows(offset, count, sort):
    hits = [r for r in LOG if app.get("ui.find", "").lower() in r["text"].lower()]
    return len(hits), hits[offset:offset + count]
```

For its file use `download`, in the native program `choose_file(mode="save")`.

Diagnostics recording (2026-12-22):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `diagnostics` | button, menu entry, `context_menu` and tray entry | `true`: the first click starts a recording of how fast uikit is and which errors it has, the second one saves it as `uikit-diagnostics_<date>.json`. `on_click` may then be left out. Without the property the function does not exist in the window. | yes, asks where to save |

```json
{ "text": "Record diagnostics", "diagnostics": true }
```

While it runs, a bar at the bottom says so and offers "Stop and save" and "Discard". The file helps to
improve uikit; it is plain JSON, so look into it before you pass it on.

- In the file: times and durations, element types with a running number (position in the template),
  kind, number and size of messages (whole KB), numbers of rows and columns, error codes, the kind of
  a script error with its line in uikit's own files, uikit version, renderer, browser, operating
  system, window size. The times of the last window build are always included.
- **Never in the file:** values, texts, titles, ids, event names, keys, row keys, file names,
  addresses, user names, tokens, error messages. The renderer writes only numbers and words from fixed
  lists in `web/diagnostics.js` and `native/src/diagnostics.rs`; anything else becomes `other`.
- An input appears only as "used", with its longest reaction time: no count and no single times.
- What the file does tell: when something was clicked, how many rows the tables have and roughly how
  much data arrived. If that is confidential in your application, leave the property out.
- It ends after 10 minutes or 20,000 entries; what was recorded can still be saved. Reloading or
  closing the window discards it, nothing is stored on the way. In the web a lost connection is noted
  and the recording goes on; the native window closes then, and the recording is lost.
- Only in the native program: `longest_frame_ms`; an open save dialog counts in it. Only in the web:
  script errors, lost connections and the browser. While a
  dialog of the application is open, the bar cannot be clicked; close the dialog first.

Free colours (2026-12-23):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `badges: "{path}"` | table column | The mapping from cell value to colour comes from the state, e.g. `{"Work": "#3366cc", "Home": "success"}`. A changed mapping recolours the badges at once. | yes |
| `kind: "color"` | input | Colour button with a picker. The value is text, `#rrggbb`. | yes, egui's picker |

```json
{ "type": "input", "label": "Work", "kind": "color", "value": "{colors.Work}" },
{ "type": "table", "id": "tasks", "rows": "{tasks}", "columns": [ { "key": "category", "title": "Category", "badges": "{colors}" } ] }
```

- Colours are the five names and `#` with six digits. Anything else in the state shows as neutral; in the
  template the check reports it.
- Give a colour field a start value. Without one it shows black and writes nothing until somebody picks a
  colour; in the web black itself cannot be picked then, because nothing changes.
- Enter in the web's colour field opens the picker, so there is no `on_submit` and no `default` button for it.
- In the web a badge has the colour as border and light background, the text keeps the row's colour. The
  native program fills the badge and writes in black or white, whichever is easier to read. Nothing checks
  whether a chosen colour stands out from the background.

Table height (2026-12-25):

- Without `grow` a table is 240 px high including its header, whatever the number of rows; more rows scroll
  in it. **Changed in 0.26.1:** the web used to fill the window or grow with the rows. If a table should fill
  the space, give it `"grow": 1`, and the columns around it too.
- With `grow` it takes its share of the free height, in the web at least 120 px. In a grid, a row without
  `grow` or a dialog without `height` there is nothing to share: 240 px.
- Directly in a pane of a `split` the web always fills the pane; the native program needs `grow` for that.
- In a `repeat` entry a table is as high as its rows.

Narrow windows (2026-12-23, web only, nothing to set in the template):

- A `split` with panes side by side puts them one below the other while it is narrower than 600 px
  itself, and back when there is room again. That also happens in a narrow dialog or pane. The divider
  stays movable and each pane scrolls on its own; without `grow` the stacked split is 400 px high.
- `view` keeps the ratio of the wide layout only; moving the divider while stacked is not remembered.
- Table columns without `width` are at least 100 px wide, in wide windows too. If the columns do not fit,
  the table scrolls sideways.

Remembered view (2026-12-22):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `view` | table, split | `{path}` under which the renderer stores what the user arranged: column widths and sorting of a table, divider position of a split. Give each table and split its own path. Not inside a `repeat` (the check reports it). Without `view` nothing is remembered. | yes, see below |

```json
{ "type": "split", "view": "{me.view.main}", "children": [ … ] },
{ "type": "table", "id": "devices", "rows": "{devices}", "view": "{me.view.devices}", "on_sort": "devices.sort", "columns": [ … ] }
```

```python
app.keep("me.view", "view.json")     # before run(): survives a restart of the application
```

- Stored is only what the user changed, when the mouse button (or key) is released: table
  `{"widths": {"name": 220}, "sort": {"key": "name", "dir": "asc"}}`, split `{"ratio": 0.35}`. Entries that
  do not fit (column gone, width outside 20–4000, ratio outside 0.1–0.9) are ignored; the template applies.
- A remembered sort is sent once as the usual `on_sort` when the window is built, so the application
  sorts its rows as after a click; a `paged` table asks with that sort in its first `rows_request`.
  If several users sort differently, the rows must not be one shared list: use a `paged` table or a
  list under `me.`. Otherwise every window that opens sorts the list for all.
- Other windows of the same user follow at once, the last change wins. **Without `users` or
  `user_header` there is only one view for all visitors.**
- Back to the template: `app.set("me.view", {})`. The windows send no `on_sort` for this; put the rows
  back in their first order yourself (`view.reset` in `catalog/app.py`).
- Columns without a `width` can be dragged in the web but not in the native program; a width dragged
  in the web applies there too.
- Not remembered: column order, hidden columns, open tree rows, window size.
- PowerShell and Go: `view` works the same, but there is no `keep`. Put the stored value into the start
  state and write `Get('me.view')` to a file at the end.

Browser extension (2026-12-22):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `on_message` | window | A script in the page, e.g. a browser extension, posted a JSON object; it is the event's data. Also allows the application to answer. See "Browser extensions". | no (ignored) |

Longer texts in tables (2026-12-23):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `lines` | table | Lines of text every row has room for, 1 to 10 (default 1). Longer text wraps and ends with "…" at the last line; line breaks in the data are shown. All rows are equally high, the header keeps one line. Print and CSV contain the full text as before. | yes |

A text cell with `edit` is edited in one line: a changed text loses its line breaks, an unchanged one keeps them.

Enter, single keys, icon and messages of the desktop (2026-12-23):

| Property | Where | Meaning | Native |
|---|---|---|---|
| `on_submit` | input with `kind: "multiline"` | Ctrl+Enter (⌘ on macOS) sends the event, as Enter does in a single-line input: the text is taken over first, invalid fields stop it, secrets come along. Before 0.17.0 the property had no effect there. Without it nothing changes; a `default` button is not clicked. | yes |
| `enter_submits` | the same input | `true` or a condition such as `{path}`, e.g. bound to a checkbox: plain Enter sends too, Shift+Enter makes the new line. On touch devices Enter stays a new line. | yes |
| single key in `keys` | window, dialog | `A`–`Z`, `0`–`9` or `/` without a modifier, see below. | yes |

#### Single keys

```json
"keys": [{ "key": "/", "on_key": "search.open", "enabled": "{ui.single_keys}" }]
```

- They do nothing while the user types in a field, while a select has the focus or a list or menu is open.
  Holding the key down sends the event once.
- `/` also works where it needs Shift, as on the German keyboard.
- Give them `enabled` and a way to switch them off, e.g. a menu entry: people who control the computer by
  voice trigger them by accident (WCAG 2.1.4). The check command warns without it.
- `shortcut` of buttons and menu entries still needs a modifier.

#### Icon and installation

`App(..., icon="icon.png")` (Go: `Options.Icon`, a file inside `Template`; PowerShell: `-Icon`) takes a
square PNG of at least 512 x 512 pixels; anything else is an error at the start. The browser tab shows it.
Everybody who reaches the port can read it, also before the login.

Without an access token (`users`, `user_header` or `token=False`) the page also has a web app manifest with
name, colours and icon, so that browsers which support it can install the application: own window, icon on
the home screen. That needs https or localhost. With an access token there is only the tab icon: the installed
application would start without the token. There is no service worker: nothing works offline.

#### Messages of the desktop

`app.notify("Export finished", desktop=True, event="show")` (Go and PowerShell: `NotifyDesktop`) shows a
message of the desktop instead of a toast, also while the window is hidden and without a tray icon. Native
program on Linux only.

- A click on it sends `event` without data; without `event` it does nothing. The application decides, e.g.
  `app.window(visible=True, focus=True)`; under Wayland the window does not get the focus.
- In the web, on macOS and Windows, or without a notification service, the normal toast appears. It has no
  click, so never put the only way to something into `event`.
- The desktop may keep the text in its history and show it on the lock screen: no confidential contents.
  uikit writes it into no log.
- A message sent right before the application ends can get lost, and a click after the end does nothing.

Not planned for now: one state shared by several windows (separate ones: "Several windows"), tray and messages of the desktop on macOS/Windows, mouse position
outside X11 (rest of package D); bulk edit, row groups (rest of package E). All open
points: [docs/op-liste.md](docs/op-liste.md) (German).
Never: free drawing surfaces and overlays.

Dialogs close with Escape (same as ✕, sends `on_close`). Native windows and dialogs scroll when
their content is taller than the window; `grow` elements still fill the free space otherwise.

`stat` shows text only. Its property is called `text`, not `value`, on purpose: a bound `value`
(like `selected`, `open` and `view`) is writable by the renderer.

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

Checked: format schema, unique ids, menu/toolbar/statusbar/dialog/tray only directly inside the
window, shortcuts and `keys` used twice, `navigates` and `csv` pointing to a table, table rules, translation keys present in every language, web-only elements, bindings.
Lines starting with `warning:` do not count as problems, e.g. a `table`, `tree` or `chart` without
`label`, a single key without `enabled` and theme colours with too little contrast (4.5:1 for text, 3:1 for field borders and focus).

The schema validator inside the tool supports only the JSON Schema keywords used by the two
schema files and stops with an error on any other keyword, so extend both together.

## Collecting gap files

Projects built on uikit list what the framework cannot do yet in their own
`FRAMEWORK-GAPS.md`. This copies them all into the framework folder, one file per project.
Prerequisite: Python 3.9 or newer, no packages.

```bash
python3 tools/collect_gaps.py
```

| Parameter | Meaning |
|---|---|
| `--root DIR` | Folder holding the projects. Default: the folder that holds the framework. |

Every folder in `DIR` except the framework and folders starting with `.` is looked at. Its
`FRAMEWORK-GAPS.md` becomes `FRAMEWORK-GAPS-<folder name in lower case>.md` here, replacing an
older copy. A copy whose project no longer has a gap file stays and is reported as orphaned
(delete it yourself). The copies are in `.gitignore` and never committed.

Output: one line per project (`kopiert`, `unverändert`, `keine GAP-Datei` or `Fehler: …`),
one per orphaned copy (`verwaist`), then a summary. Exit code `0` = done, `1` = a folder
could not be read or a copy failed; the other projects are still collected.

## Python library

### Install as a package

An application declares uikit as a dependency, pinned to a commit:

```bash
uv add "uikit @ git+https://github.com/bkemmler/uikit@<commit>"
```

The package needs no other packages at run time. It contains the library, the web renderer,
the schemas and the default theme, and installs the command `uikit-check` (same arguments
as `tools/uikit_check.py`). The native display program is not part of it; install it once
from the same commit (needs Rust), which puts `uikit-native` on `PATH`, where `App` finds it:

```bash
cargo install --git https://github.com/bkemmler/uikit --rev <commit> uikit-native
```

The Python package and the native program carry the same version number (`pyproject.toml`,
`native/Cargo.toml`). The public API (`App`, `find_native`, the functions of `uikit.auth` and
`uikit.check`) has type hints and the package ships `py.typed`, so `mypy --strict` checks an
application's calls into uikit. Inside this repository nothing needs installing: put `python/` on the
module path (`PYTHONPATH` or `sys.path`).

### Use

Then:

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
| `App(template, state=None, theme=None, mode="system", lang=None, host="127.0.0.1", port=0, token=True, users=None, tls=None, session_idle=28800, user_header=None, trust_proxy=False, icon=None)` | `template`/`theme` are file paths; the template is checked on load (`ValueError` on problems). `mode`: `light`, `dark`, `system`. `port=0` picks a free port. `token=False` only behind a reverse proxy that authenticates. `users`, `tls`, `session_idle`, `user_header`, `trust_proxy`: see "Login option". `icon`: see "Icon and installation". |
| `user` | Inside a handler or row provider: name of the user who caused the call (`None` without the login option or `user_header`). |
| `client` | Inside a handler or row provider: random id of the window's connection, the same from `uikit.connect` to `uikit.disconnect`, a new one after a reconnect (`None` outside). It tells windows apart; it is no proof of who sits there. |
| `get(path, default=None, user=None)`, `set(path, value, user=None)`, `update({path: value}, user=None)`, `remove(path, user=None)` | Read and change the state; changes go to all connected renderers as `patch`. Paths under `me.` are per user (see "Per-user state"): inside a handler they mean the caller, outside a handler `user="name"` is required. |
| `keep(path, file)` | Keep the state below `path` in a JSON file: read at this call (before `run`), written about a second after a change and at the end. With `users`/`user_header` a `me.` path has one entry per user in the file; users who changed nothing have none and get new defaults. A missing file is normal, a broken one is renamed to `*.bak`; read and write errors are only logged, the application runs on. At most 64 KB per user. The folder must exist. Plain text: no secrets. Two running copies of an application need two files. See "Remembered view". |
| `on(name)` | Decorator for an event handler `handler(data)`. `on("*")` catches every event without its own handler: `handler(name, data)`. Reserved, called by the library and never going to `"*"`: `on("uikit.connect")` when a renderer is connected and has its first picture, `on("uikit.disconnect")` when its connection ends, both with `{"renderer": "web" \| "native", "user": name or None}`; `app.user` is set there too. `on("uikit.link")`, also reserved: see "Direct links". Secret inputs arrive as `data["secrets"]` (see package C); never log them. |
| `logout(name)` | Ends all sessions of user `name` at once; the user's open windows get `logged_out` and show the login page. Returns the number of sessions ended, 0 without the login option. See "Login option". |
| `choose_file(event, mode="open", filters=None, name=None)` | Native only: opens the system's file dialog. `mode`: `open`, `save`, `folder`; `filters` e.g. `{"Tax case": "*.estcase"}`; `name` suggested file name. The answer comes as event `event` with `{"path": "…"}` or `{"path": None}` on cancel. Inside a handler only the caller's window, otherwise all native windows. Web renderers get nothing and the library logs a warning (use an `input` for a path there). |
| `rows(table_id)` | Decorator for the row provider of a paged table; at most 1000 rows per request. |
| `refresh_rows(table_id, user=None)` | Tell renderers to load a paged table again. Inside a handler only the caller's (with users: all windows of that user), otherwise all. `user=` reaches only the windows of that user, also from outside a handler, e.g. a worker thread (`ValueError` without users). |
| `notify(text, level="info", timeout=None, desktop=False, event=None)` | Toast; `text` may be `@key`. `desktop`, `event`: see "Messages of the desktop". Inside a handler only for the caller (with users: all windows of that user; without users: all), otherwise all. |
| `link(**params)` | Web only: shows these values in the address of the browser and adds a history step. See "Direct links". |
| `focus(element_id)` | Moves the keyboard focus to the element with this `id`. Inside a handler only the renderer of the caller, otherwise all. Native: inputs only. |
| `download(data, name, mime=None)` | Offers `data` (`bytes`, or `str` as UTF-8) as a file `name` to save. Inside a handler only the caller gets it, otherwise all web renderers. One-time link, valid 60 s, bound to the login session. The native renderer cannot save files: it gets nothing and the library logs a warning. |
| `post_message(data)` | Web only: hands the dict `data` to the scripts in the caller's page. Only inside a handler (`RuntimeError` otherwise) and only with `on_message` in the template. See "Browser extensions". The native renderer gets nothing and the library logs a warning. |
| `route(path, methods=("GET",), public=False)` | Decorator for an own HTTP path, e.g. a health check or an API for scripts. `/api/devices/{id}` takes any text in place of `{id}` (one segment, never empty) and hands it over as `request.params["id"]`, always a string: check it yourself. The first segment must be fixed. A fixed path wins over one with placeholders, then the first registered. Each method of a path can have its own handler; the same method twice is a `ValueError`. `handler(request)` gets `method`, `path`, `params` (dict), `query` (dict of lists), `headers`, `body` (bytes), `user` (login name or `None`) and returns `(status, body)` or `(status, body, headers)`; a dict or list body becomes JSON, `str` text. Framework paths are refused (`ValueError`). `public=True`: no access check at all. Otherwise the login cookie (login option) or the access token as `Authorization: Bearer <token>` is required. |
| `window(visible=None, focus=None, position=None, size=None, on_top=None, maximized=None)` | Native only: controls the window, only the given arguments change. `position` is `(x, y)` or `"pointer"` (at the mouse, X11 only); `size` is `(width, height)`; `maximized=True` maximizes, `False` restores (call it from a `uikit.connect` handler to start maximized); the window is kept on the screen. On Wayland `position`, `"pointer"` and `focus` have no effect (logged once). Inside a handler only the caller's window, otherwise all. Web renderers get nothing. `uikit.connect` may carry `geometry` `{x, y, width, height}` (the native program does not send it yet). |
| `set_lang(lang)`, `set_mode(mode)`, `load(doc=None)` | Switch language or light/dark, or re-read template, theme and texts; renderers rebuild. `doc` shows a template given as dict instead of the file (used by the designer). With users, `set_lang` inside a handler switches only the caller's language. |
| `set_region(region)` | How dates and numbers with a format are written, e.g. `"de-CH"` or `"iso"`; `None`: as each browser or system says. What is no region code is a `ValueError`. With users, a handler switches only the caller's region. |
| `start_run(area, func)`, `cancel_run(area)` | Run `func(run)` in the background with progress, log and result in the window, or ask it to stop. See "Long runs". |
| `start()`, `url`, `run(open_browser=True)`, `close()` | `start` serves in the background, `run` blocks until `close()` or Ctrl+C. The end of the application cancels long runs and waits up to 10 s for them. |

Behaviour worth knowing:

- The state is shared by all connected browser tabs, except `me.` with users (below).
- Renderers may change only paths that the template binds through `value`, `selected`, `open` or
  `view`; anything else is refused.
- An exception in a handler is logged (logger `uikit`) with traceback; the user sees a generic
  error toast, never the details.
- The access token is part of the address (`#token=…`), printed once on stdout and never
  written to the log. The renderer removes it from the address bar after reading it.
- Requests with a foreign `Origin` header are refused (403). Behind a reverse proxy the proxy
  must pass the original `Host` header through, and it does TLS and login.
- Other sites cannot show the window in a frame (`Content-Security-Policy: frame-ancestors 'self'`).
  This also holds for the `embed` element of another uikit application, since another port is
  another site. To allow it, name the outer page before `start()`:
  `app.frame_ancestors = "'self' https://start.example"`. The login page is never shown in a frame.
- The browser keeps the files of the page and asks on each load whether they changed (`ETag`).
  Unchanged files are not sent again (status 304); after an update the new ones arrive at once.
- The page checks every 30 s, and when its tab comes back or the network returns, whether the
  application still answers. If not (after sleep, or when a proxy dropped the connection), it
  connects again and builds the window anew, usually after 10 s. After user input it waits 60 s,
  because a handler may still be running; a handler that blocks longer needs a long run (below).
  These checks do not count as activity for `session_idle`.

### Long runs

A copy job, a scan or a report takes minutes. The library runs it in the background and keeps an
area of the state up to date with progress, log and result; the window stays responsive. Python and
PowerShell library; the Go library has nothing for this (use a goroutine and `Set`).

**Python** runs a function in a thread:

```python
app = App("backup.ui.json", state={"run": {"running": False, "phase": "", "percent": 0,
                                           "status": "", "log": [], "last": None, "result": ""}})

def backup(run):
    for n, folder in enumerate(folders):
        if run.cancelled:                                  # nothing else stops the function
            break
        run.progress(100 * n / len(folders), folder.name)  # None instead of a number: unknown
        run.log(f"copying {folder}")
        copy(folder)
    return "/backup/2026-12-22"                            # becomes run.result, as text

@app.on("run.start")
def start(data):
    app.start_run("run", backup)          # False if one is still running in this area

@app.on("run.cancel")
def cancel(data):
    app.cancel_run("run")
```

**PowerShell** runs a script in its own process. The script stays as it is: its `Write-Progress`,
its `Write-Host` lines, output, warnings (`WARNING: …`) and errors (`ERROR: …`) and its exit code
are picked up. Objects it puts out stand in the log as the console would show them.

```powershell
$app.On('run.start', { param($data, $app)
    $params = @{ Source = '/data'; CancelFile = '/data/backup.cancel' }
    $null = $app.StartRun('run', './Copy-Backup.ps1', $params, '/data/backup.cancel')
})
$app.On('run.cancel', { param($data, $app) $null = $app.CancelRun('run') })
```

To end cleanly on Cancel the script needs one line in its loop:
`if (Test-Path -LiteralPath $CancelFile) { break }`. Without a cancel file (leave out the last
argument) Cancel stops the script hard.

**Objects as table rows** (since library version 0.9.0), only if asked for with a fifth argument, the
highest number of rows: `$app.StartRun('run', $script, $params, '', 5000)`. Objects with properties
then no longer go to the log. The handler `run.ended` gets them in `$data`, also after an error or a
cancel (after a hard stop the last ones may be missing); the library puts nothing of it into the state.

| In `$data` | Content |
|---|---|
| `rows` | `@{ nr = 1; c1 = …; c2 = … }` per object, in the order of the script. Numbers stay numbers, dates are `2026-12-25 14:30:00`, lists are joined by commas. |
| `columns` | `@{ key = 'c1'; title = …; align = 'start' or 'end' }`: the default display properties of the type, otherwise all properties, at most 30. |
| `omitted` | Names of the properties beyond 30. |
| `total` | Number of all objects, more than `rows` if the limit was reached. |

**Template**, to copy. It works with both libraries:

```json
{ "type": "column", "gap": "m", "grow": 1, "children": [
  { "type": "row", "gap": "s", "children": [
    { "type": "button", "text": "Start", "variant": "primary", "on_click": "run.start", "enabled": "{!run.running}" },
    { "type": "button", "text": "Cancel", "on_click": "run.cancel", "enabled": { "path": "run.phase", "eq": "running" } }
  ] },
  { "type": "progress", "value": "{run.percent}", "label": "{run.status}" },
  { "type": "table", "id": "log", "grow": 1, "rows": "{run.log}", "row_key": "nr", "selected": "{run.last}",
    "columns": [ { "key": "line", "title": "Log (last 200 lines)" } ] },
  { "type": "text", "text": "Cancelling …", "visible": { "path": "run.phase", "eq": "cancelling" } },
  { "type": "text", "text": "Done: {run.result}", "visible": { "path": "run.phase", "eq": "done" } },
  { "type": "text", "text": "Cancelled.", "visible": { "path": "run.phase", "eq": "cancelled" } },
  { "type": "text", "text": "Failed, see the log.", "visible": { "path": "run.phase", "eq": "failed" } },
  { "type": "text", "text": "Stopped hard.", "visible": { "path": "run.phase", "eq": "stopped" } }
] }
```

| Field below the area | Content |
|---|---|
| `running` | `true` until the run has ended, also while it is being cancelled. |
| `phase` | Fixed code, not a text to show: `running`, `cancelling`, `done`, `cancelled`, `failed`, `stopped` (PowerShell only: ended hard). |
| `percent`, `status` | Progress, 0 to 100 or `null` (duration unknown), and its text. After the end `percent` is a number: 100 when done, otherwise the last value or 0. |
| `log`, `last` | The last 200 lines as `{"nr", "line"}` and the number of the newest, which keeps it in view. |
| `result` | Python: what the function returned. PowerShell: the last output of the script, or the error that ended it. |
| `exit_code` | PowerShell only: exit code of the script, `null` if there is none. |

- The start state must contain the area. The library overwrites it at every start.
- One run per area; a second start is refused. For parallel runs use two areas. No queue.
  PowerShell also refuses a start while the application is ending (`StartRun` returns `$false`).
- Everybody who has the window open sees the run, its log and its result. Log no secrets.
- **A Python function that never looks at `run.cancelled` cannot be stopped.** The phase stays
  `cancelling` until it returns. If it calls a program with `subprocess`, end that program yourself.
- PowerShell: to do something when a run is over (read files again, show a message), register a
  handler named `<area>.ended`, e.g. `$app.On('run.ended', { param($data, $app) … })`. It sees the final
  state. In Python, do it at the end of the function.
- PowerShell: a script that has not ended 10 s after Cancel is stopped hard (`finally` blocks get
  2 s, then the process and its children are killed). The library removes the cancel file.
- An exception in Python shows only as `failed`; the details go to the application's log. In
  PowerShell the error lines of the script appear in the window as `ERROR: …`.
- The full log: Python logger `uikit.run`; a PowerShell script writes its own file.
- Closing the browser window does not touch the run. Ending the application cancels it and waits
  at most 10 s (PowerShell: up to about 2 s more for the hard stop).
- PowerShell and Ctrl+C: start runs from a handler. A run started before `Run()` leaves `pwsh`
  hanging after Ctrl+C. With redirected input or your own loop around `Step()`, Ctrl+C kills the
  script at once, without its cleanup.
- PowerShell: `StartRun` blocks for about half a second while the process starts. The script cannot
  ask (`Read-Host`), and `Write-Verbose` lines are not shown. What the script puts out is in the
  log since library version 0.8.0: a script that returns secrets shows them.

### Global hotkey

uikit has no system-wide shortcut. Let the desktop environment run a command on the key, and
let that command call an own route of the application, e.g. to bring a hidden window to the mouse:

```python
app = App("my.ui.json", renderer="native", port=8765)

@app.route("/show", methods=("POST",), public=True)   # harmless: it only shows the window
def show(request):
    app.window(visible=True, focus=True, position="pointer")
    return 204, ""
```

Command for the desktop's keyboard settings (e.g. on Super+V):

```bash
curl -s -X POST http://127.0.0.1:8765/show
```

Keep `public=True` to routes that do nothing harmful; the default host `127.0.0.1` keeps them
on this computer. On Wayland the window shows, but neither moves to the mouse nor gets the focus.

### Several windows

One `App` is one window with its own template, state, address and access token. For a second
window create a second `App` in the same process:

```python
main = App("main.ui.json", state={"name": "nas01"}, renderer="native")
editor = App("editor.ui.json", state={"name": "nas01"}, renderer="native")
window = None

@main.on("editor.open")
def open_editor(data):
    global window
    if window and window.poll() is None:     # still open: bring it to the front
        editor.window(focus=True)
    else:                                    # first time, or closed by the user
        window = editor.open_native()

@editor.on("editor.save")
def save(data):
    main.set("name", editor.get("name"))     # shared values: set them in the other window too

editor.start()
main.run()                                   # blocks until the main window is closed
editor.close()                               # then close the others
```

- Closing the side window leaves the main window running. `editor` keeps its state, so the
  window shows the last values when it is opened again.
- Nothing is shared by itself. Do not pass the same `state` dict to both, and copy lists and
  dicts before setting them in the other window (`copy.deepcopy`): otherwise a change in one
  window also changes the other's state, but the other window does not show it.
- On Wayland `focus=True` has no effect: an open side window stays where it is.
- In the browser (without `renderer="native"`) open the second window as a new tab:
  `webbrowser.open(f"{editor.url}#token={editor.token}")`. This works only if browser and
  application run on the same computer. With the login option there is no token, and the user
  logs in once per window.

### Browser extensions

A browser extension can talk to the application through the page: its content script and the page
exchange messages with `window.postMessage`. Name an event for them in the template's window:

```json
{ "type": "window", "title": "Dashboard", "on_message": "browser_message", "children": [] }
```

```python
clients = {}                                          # window -> id the extension told us

@app.on("browser_message")
def message(data):                                    # what the extension posted, unchanged
    client = data.get("clientId")
    if isinstance(client, str):
        clients[app.client] = client

@app.on("open")
def open_here(data):
    if app.client in clients:
        app.post_message({"type": "open", "url": "https://nas.example"})   # only to this window
    else:
        app.notify("No extension on this computer", "warning")

@app.on("uikit.disconnect")
def gone(data):
    clients.pop(app.client, None)
```

In the extension's content script (`postMessage` to the page, `message` events from it):

```js
window.postMessage({ clientId: 'desk-7' }, location.origin);
window.addEventListener('message', (e) => {
  if (e.source === window && e.data?.type === 'open') { /* … */ }
});
```

In Go: `e.PostMessage(map[string]any{…})` and `e.Client` in the handler. Not in the PowerShell library.

- **Do not trust the content.** Every extension and every script in the page can post such messages
  and read yours. Check each field, send no secrets, and take a `clientId` as a hint, never as a
  login. The access token is never part of a message.
- Without `on_message` nothing gets through, in either direction.
- The page passes on JSON objects of up to 16 KB from its own window and address; everything else is
  dropped. Messages of other extensions arrive too, so ignore what you do not know.
- After a lost connection the page sends the last message again. Only the last one, whichever script
  it came from: an extension that needs more has to put it into one message.
- A message posted before the page's script runs is lost. If the extension may be too early, ask it
  with `post_message` from the `uikit.connect` handler and let it answer.
- Web renderer only. The native program ignores `on_message`.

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

Limits: no built-in roles (set `me.role` yourself, see below), users cannot change their own
password, no LDAP/Entra/OIDC, no login in the PowerShell library. Anybody who can reach the
login page can lock a known name by wrong attempts. An idle window keeps its last picture
after its session ended, until the next change or click.

Try it with the catalog: `python3 catalog/app.py --users users.json`.

**Own user database.** Pass a function instead of the file: `App(..., users=check)` with
`check(name, password) -> bool`. Only `True` lets the user in; an exception counts as a failed
attempt and is logged. Names reach it trimmed and in lower case. Login page, sessions and the
lock stay the framework's. Hash and compare passwords there yourself (e.g. `auth.hash_password`
/ `auth.check_password`). With a function the framework cannot see a deleted user, so call
`app.logout(name)` when you delete or lock a user or reset a password: it ends all sessions of
that user and logs out the open windows at once (returns the number of sessions ended). It
works with a user file as well, and does nothing without the login option.

**User from a reverse proxy.** `App(..., user_header="Remote-User")` takes the user name from
that header, set by a proxy that does the login (Authelia, oauth2-proxy, Pangolin). No login
page, no access token; a request without the header gets 401. Anybody who reaches the port
directly could send the header, so the start is refused unless `host` is `127.0.0.1`, `::1` or
`localhost`; pass `trust_proxy=True` if a firewall lets only the proxy in. Not together with
`users`.

### Per-user state

With `users` or `user_header` the top-level key `me` belongs to each user (per user, not per
browser tab): `state["me"]` holds the defaults every user starts with. Templates use it like
any path, `{me.filter}`, also in `visible`/`enabled`. Without users `me` is a normal shared path,
so one template runs both ways.

```python
app = App("tasks.ui.json", state={"tasks": [], "me": {"filter": "open", "role": "user"}}, users=check)

@app.on("uikit.connect")
def connected(data):
    app.set("me.role", roles.get(data["user"], "user"))   # only this user's windows get it

@app.on("filter.mine")
def mine(data):
    app.set("me.filter", "mine")                          # the caller's filter only
    app.notify("Filter changed")                          # only the caller sees it

app.set("me.role", "admin", user="anna")                  # outside a handler: name the user
```

```json
{ "text": "Users", "on_click": "admin.users", "visible": { "path": "me.role", "eq": "admin" } }
```

Inside a handler `notify`, `set_lang`, `refresh_rows`, `focus` and `download` go to the caller
only; outside a handler they go to all. Hiding a menu item or button is no access control:
check `app.get("me.role")` in the handler too. The state of a user stays in memory until the
restart; `app.keep("me.view", "view.json")` saves a part of it to a file.

### Direct links

An address such as `/?view=tasks&task=123` opens the application at one place (web renderer and
Python only). The application decides what the values mean:

```python
@app.on("uikit.link")                                     # link opened, Back or Forward; {} is the plain address
def opened(data):
    task = tasks.get(data.get("task"))                    # always strings, anybody can write them: check
    if task and may_see(app.user, task):
        app.update({"me.view": "tasks", "me.task": task})
    else:
        app.update({"me.view": "start", "me.task": None})

@app.on("task.open")
def task_open(data):
    app.update({"me.view": "tasks", "me.task": tasks[data["row_key"]]})
    app.link(view="tasks", task=str(data["row_key"]))     # new address, one history step
```

- Use identifiers only, never contents: addresses end up in browser histories and in the logs of
  proxies. uikit's own log and the diagnostics file never contain the values.
- At most 20 values, names and values together 2000 characters, all strings. `link()` raises
  `ValueError` otherwise; such an address from the browser is ignored with a warning.
- `link()` without values leads back to `/`. The same values again add no history step. Inside a
  `uikit.link` handler it corrects the address without a step.
- All tabs of a user show the same state, so they show the same address too; only the tab that
  caused the change gets the history step. Without users this holds for all tabs. With users,
  `link()` works only inside a handler (`RuntimeError` otherwise).
- Opening plain `/` shows the last state, and the address follows. A reconnect does not open the
  link again. After a restart of the application an open tab brings its link back.
- Login option: the link survives the login. A click on another site (mail, chat) arrives without
  the `SameSite=Strict` cookie, so the page asks once more from its own address. The browser says
  where a click comes from (`Sec-Fetch-Site`) only over https or on this computer; over plain http in
  the network such a click ends at the login page, even when logged in.
- Without the login option the access token is needed: a link then works only in a browser tab that
  already has the token.
- The native program has no address: `link()` does nothing there.

Example: the tabs of the catalog (`catalog/app.py`), `/?tab=tables`.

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
| `-Icon` | PNG file for the browser tab and the installation, see "Icon and installation". |

| Method | Meaning |
|---|---|
| `Get(path[, default])`, `Set(path, value)`, `Update(@{ path = value })`, `Remove(path)` | Read and change the state; changes go to all connected renderers as `patch`. |
| `On(name, { param($data, $app) })` | Event handler. `On('*', { param($name, $data, $app) })` catches every event without its own handler. |
| `Rows(id, { param($offset, $count, $sort) })` | Row provider of a paged table; returns `@{ total; rows }`, at most 1000 rows per request. |
| `RefreshRows(id)`, `Notify(text[, level[, timeout]])` | As in the Python library. |
| `NotifyDesktop(text, level, event)` | See "Messages of the desktop"; `''` as event: a click does nothing. |
| `SetLang(lang)`, `SetMode(mode)`, `Load()`, `Load(doc)` | Switch language or light/dark, or re-read template, theme and texts. |
| `SetRegion(region)` | How dates and numbers with a format are written, e.g. `'de-CH'` or `'iso'`; `''`: as each browser or system says. Fixed from the start: `New-UikitApp -Region`. |
| `StartRun(area, script, params[, cancelFile[, maxRows]])`, `CancelRun(area)` | Run a script in its own process with progress, log and result in the window, or stop it. See "Long runs". |
| `Start()`, `Url`, `Step(timeoutMs)`, `Run()`, `Run($false)`, `Close()` | `Run` blocks until `Close()` or until the native window ends; `Run($false)` prints the address instead of opening the browser. `Close` cancels long runs first. |

`Find-UikitNative` returns the path of the native display program or `$null`. Full help:
`Get-Help New-UikitApp -Full`.

Everything under "Behaviour worth knowing" above also holds here. Differences and limits:

- One thread: handlers run inside `Run()` (or your own loop around `Start()` and `Step()`), so
  a slow handler holds up every renderer. There is no background server as in Python. Put long
  work into a script and start it with `StartRun`. If nothing answers for 10 s (60 s in the window
  that sent something last), a browser window shows "Connection lost" until the handler is done.
- Allow another page to show the window in a frame: `$app.FrameAncestors = "'self' https://start.example"`.
- Several windows (see "Several windows" above): call `Start()` on both apps, then
  `while ($running) { $main.Step(50); $editor.Step(50) }` instead of `Run()`, and `Close()` both
  at the end. With `OpenNative()` your loop also watches the returned process (`HasExited`).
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
- Not yet: `keep`, `focus`, `link`, `download`, `post_message`, own HTTP paths (`route`), `choose_file` and the reserved event
  `uikit.disconnect`/`uikit.connect` of the Python library, and its user options (`users=check`,
  `user_header`, per-user `me.` state). Secret inputs show and send `data.secrets`, but the
  PowerShell examples have not used them. The template additions (`progress`, `live`, table
  scrolling, `image`, card `title`, `on_focus`, table `context_menu`) work, they are renderer
  features.

### GUI for an existing script

`powershell/examples/` shows how to put a start form in front of a script that stays unchanged
apart from one cancel check: parameters, Start, progress and log, result.

![Start form of the demo script during a dry run: parameters, progress bar, log lines](docs/images/powershell-script-gui.png)

| File | Content |
|---|---|
| `Get-DemoReport.ps1` | Stand-in for your script: `-SiteUrl`, `-Modus Manual\|Automatic`, `-DebugMode` (dry run), `-OutputFolder`; `Write-Log`, `Write-Progress`, 50 fake items, CSV report, pending file. |
| `demo-report.ui.json` | The form: site URL, debug switch, output folder, Start/Cancel, progress, last 200 log lines, result line, confirmation dialog. |
| `Start-DemoReportUi.ps1` | The runner: `-NoBrowser` prints the address, `-Port N`, `-LogPath FILE` (default `DemoReportUi.log`). End with Ctrl+C. |

```bash
pwsh -NoProfile -File powershell/examples/Start-DemoReportUi.ps1
```

How it works, to copy for your own script:

- The runner builds the parameters from the form and calls `StartRun`; progress, log, result and
  the hard stop come from the library (see "Long runs" above, also for the limits).
- Log lines are what the script writes with `Write-Host` (inside its `Write-Log`), the progress bar
  is its `Write-Progress`.
- The script always runs with `-Modus Automatic`, because it cannot ask. Without debug mode the
  form asks once before it starts.
- Cancel creates `DemoReport.cancel` in the output folder; the script checks for it before each
  item and stops cleanly (pending file written).
- Ctrl+C in the console during a run cancels the script in the same way before the GUI ends.
- The result line shows Done, Cancelled, Failed (with exit code) or Stopped and the report path.

A smaller script to look at is `Test-DemoDevice.ps1`, which the PowerShell catalog runs on its
Tables tab.

Needs PowerShell 7 on the machine that runs it. Where only Windows PowerShell 5.1 is available,
`Show-Command .\Get-DemoReport.ps1` gives a plain parameter form without progress or log.
Tested on Linux only (`tests/Test-DemoReportUi.ps1`); Windows and macOS are untested.

## Go library

Prerequisite: Go 1.24, no further modules. The web renderer, the default theme and the schema are
compiled in, so the application stays a single file. There are no version tags; include it by
commit:

```bash
go get github.com/bkemmler/uikit@<commit>
```

```go
package main

import (
	"embed"
	"log"

	"github.com/bkemmler/uikit/go/uikit"
)

//go:embed main.ui.json i18n
var files embed.FS

func main() {
	app, err := uikit.New(uikit.Options{
		Template: files, Path: "main.ui.json",
		State: map[string]any{"name": "", "greeting": ""},
	})
	if err != nil {
		log.Fatal(err)
	}
	app.On("greet", func(e uikit.Event) {
		name, _ := app.Get("name").(string)
		app.Set("greeting", "Hello "+name)
	})
	// starts a server on 127.0.0.1, opens the browser, waits for Close or Ctrl+C
	if err := app.Run(); err != nil {
		log.Fatal(err)
	}
}
```

`go doc -all github.com/bkemmler/uikit/go/uikit` lists everything; `go/catalog/main.go` uses all of
it (`go run ./go/catalog` in this repository). Worth knowing:

- All methods may be called from any goroutine. Handlers of one window run one after the other;
  start a goroutine for long work.
- `Get` returns what JSON gives: numbers are `float64`, lists `[]any`, objects `map[string]any`.
- `Set`, `Update`, `Load`, `SetLang`, `SetRegion` and `SetMode` return an error and then change nothing, except
  that `Update` keeps the values it had set before a path that does not exist.
- `Notify(level, text)` and `NotifyDesktop(level, text, event)` take the level first, unlike Python.
- `Options.Icon` is a path inside `Template`, so embed the file too. See "Icon and installation".
- `e.Focus`, `e.Download` and `e.PostMessage` reach only the window the event came from; `e.Client`
  tells windows apart (see "Browser extensions").
- `New` and `Load` check only that the files are JSON, the format version and the element types. Run
  the full check when you build: `python3 tools/uikit_check.py main.ui.json`.

### Inside your own server

`app.Handler()` is an `http.Handler` for the application's own server. It must be mounted at `/`,
because the page connects to `/ws` and loads from `/download/`; more specific patterns of the same
`ServeMux` keep working. A reverse proxy in front has to pass the `Host` header on unchanged.

There is no login in the library. Put your own in front of the handler and set `Allow`, which gets
the request the window connected with:

```go
app, err := uikit.New(uikit.Options{
	Template: files, Path: "main.ui.json",
	NoToken: true, // the session decides, not the token
	Allow:   func(r *http.Request) bool { return sessions.Valid(r) },
})
mux.Handle("/login", loginPage)
mux.Handle("/", requireSession(app.Handler()))
```

`Allow` is asked when a window connects, before every message in both directions and before a
download, from several goroutines at once, so keep it fast. On a "no" the connection ends and the
page goes to `/login`, which your application has to serve. An open page sends a `ping` every 30 s,
so an idle window is dropped soon too; `Allow` must not count as activity of the user. State is the same for every window; there is no per-user state.

Without `NoToken` a window needs the access token: open the page as `/#token=` + `app.Token()` and
never write that address to a log. `NoToken` without `Allow` lets everybody in who reaches the port.

### Content-Security-Policy

The library sets `X-Content-Type-Options`, `Referrer-Policy` and, unless your server has already set
a `Content-Security-Policy` on the response, `frame-ancestors 'self'`; everything else is up to your
server. This is the strictest policy tried that the page works with (`tests/test_clicks.py` runs the
catalog under exactly this line, in Firefox):

```text
default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'
```

The component library sets inline styles and loads its icons as `data:` addresses. An `embed`
element additionally needs `frame-src` with the address it shows. If your own pages (such as the
login form) send forms, they need `form-action 'self'`.

### Not in the Go library

Login, `me.*` per user (it is a normal shared path), `keep`, direct links (`link`), user header, TLS, own routes (`route`),
starting the native program, window commands and file dialogs, and the global hotkey. Tested on Linux only; for Windows and macOS it is compiled
but has not been run.

## Web renderer

Web Awesome 3.16.0 (MIT), Tabulator 6.7.1 (MIT) and Chart.js 4.6.3 (MIT) are vendored under
`web/vendor/` with their licence files; nothing is loaded from a CDN. To update a library,
replace its folder from the npm package of the new version.

Known limits of version 1: pages of a paged table load one after the other (100 rows each)
while scrolling, so jumping to the end of 100,000 rows takes a while; column titles of a
table follow a language switch only through the rebuild that `set_lang` triggers; values
sent by a renderer are not type-checked by the library, the application must check them.
A `repeat` rebuilds its entries only when the list's length changes (entries are matched by
position). Text typed into an entry is taken over before a button click, so add/remove buttons
lose nothing; only when the length changes from outside while someone types does the field
lose the focus and the text not yet taken over. `{.x}` works in template strings, not inside
`@key` translations. Table cells show one line unless the table has `lines`; longer text is cut off (web and native).
A table in a `repeat` entry has no height property: a long list makes the entry long.

### Accessibility

Built towards WCAG 2.2 AA; this is no statement of conformance. The web renderer is checked in
Firefox by keyboard tests and by axe-core 4.14.1 (MPL-2.0, `tests/vendor/axe/`, for tests only)
over the catalog in light and dark. Neither renderer is checked with a screen reader yet. The
points below are for both renderers unless they say otherwise.

- Give every `table`, `tree` and `chart` a `label`: it is not shown, screen readers announce it.
  `uikit-check` warns where it is missing. A chart also carries its numbers as a hidden table.
- Table: arrow keys move the selection and the values of the visible columns are read out.
  Shift+F10 or the menu key opens the `context_menu` (arrows, Enter, Escape). Arrow right/left
  expands and collapses the rows of a `tree` table. Tab reaches sortable headers, Enter or
  Space sorts. Native: the table is one Tab stop with a frame around it; Enter sends
  `on_activate`, F2 goes to the first text or select cell of the row.
- `error` texts and `suggestions` are linked to their field (Firefox 136, Chrome 135, Safari 16.4
  or newer; older browsers ignore the link). Native: `error` texts are linked and read out when
  they appear; there are no `suggestions`.
- The divider of a `split` moves with the arrow keys, with Shift in bigger steps.
- Theme: `border_input` (optional, otherwise `border`) is the colour of field borders, so they can
  be stronger than dividers. `uikit-check` warns about weak contrasts in a theme file; a theme
  with warnings still works.

Known deviations: column widths can be changed by dragging only, and the divider of a `split` by
dragging or arrow keys, not by single clicks. Native: a scrolling area without fields or buttons
cannot be scrolled with the keyboard.

### Printing

The browser's own print command (Ctrl+P, also "Save as PDF") prints the whole content of the window
over as many pages as needed. There is nothing to switch on and no print button in the library.

- Printed: the open tab, always in light colours (charts too), `split` areas one below the other.
  Left out: menu, toolbar, status bar, messages and buttons. While a dialog is open, only the dialog
  is printed, in full length.
- Tables take the page width, long texts wrap and the header repeats on every page. A tree table
  prints the expanded levels only. The selected row is not marked.
- A paged table prints the rows loaded so far; if some are missing, a line such as "200 / 100.000"
  below the table says so.
- `embed` prints as the browser delivers it, usually only the visible part. A table with very many
  columns needs landscape or "fit to page width". A heading can end up alone at the bottom of a
  page.
- Tested automatically with Firefox only.

For real reports (all records, page numbers, letterhead) the application creates the file itself and
hands it out with `download`, in the native program with `choose_file(mode="save")`. The native
program cannot print its window.

## Designer

Build a window by clicking: palette and element tree on the left, live preview in the middle,
properties of the selected element on the right. No knowledge of the template format is needed.
Runs in the browser; tested with Firefox on Linux, not yet tried on Windows. Prerequisite:
Python 3.9 or newer, no packages.

Start page for the templates of a project folder:

```bash
python3 designer/app.py my-project
```

Or one template directly:

```bash
python3 designer/app.py catalog/catalog.ui.json --state catalog/state.json
```

On Windows, double click `designer\designer.cmd` and enter the project folder, or call it with the
same parameters in a terminal.

| Parameter | Meaning |
|---|---|
| `FOLDER` | Project folder: opens the start page. Without a parameter it is the current folder. |
| `TEMPLATE` | Template file (`*.ui.json`). If it does not exist, the designer starts with an empty window and creates the file on the first save. |
| `--state FILE` | Test data (the state the preview shows), only together with `TEMPLATE`. Default: `<name>.state.json` next to the template; created on save once it has content. |
| `--theme FILE` | Theme file. Default: `themes/default.theme.json`. |
| `--port N` | Port of the designer. Default: a free one. The preview uses a second free port. |
| `--no-browser` | Print the address (it contains the access token) instead of opening the browser. |
| `--verbose` | Debug log. |

How to use it:

- **Start page**: `New` creates a template from a name and a starter (empty window, form, table
  with toolbar), `Open` lists the templates of the project folder, up to four folders deep, without
  hidden folders, `node_modules`, `vendor` and `venv`. `Start page` in the header leads back.
  `From script` makes a form for an existing PowerShell script, see below.
- **Insert**: select an element in the tree or the preview, then click a type in the palette.
  Elements always land in a container (window, row, column, tab, ...), never at a pixel position.
  The designer assigns ids, bindings and event names and adds matching test data.
- **Drag** with the mouse: from the palette, the tree or the preview (with `Edit`) into the tree or
  the preview. A line shows where the element would land, a dashed frame the empty container it
  would go into. In the tree, the middle of a row means into that element, its edges beside it.
  If something is not possible, the status line says why. Esc cancels. With a finger use the buttons.
- **Select**: with `Edit` a click in the preview selects the element. With `Try` the preview
  works like the real application.
- **Properties**: the most important ones first, the rest under `More`. Columns, options and menu
  entries have their own list. Rarely used nested values are shown with a link to the text.
  Renaming an id, a binding or an event changes every place in the template and the test data,
  but not the language files.
- **Move, duplicate, delete** with the buttons above the tree or the keyboard:

| Key | In the tree |
|---|---|
| Up, Down, Home, End | Select another element |
| Left, Right | Fold, unfold |
| Alt+Up, Alt+Down | Move within the container |
| Alt+Left, Alt+Right | Move out of the container, into the element above |
| Ctrl+D, Del | Duplicate, delete |

- **Into and out of a list** (`repeat`): when an element moves into one, its content belongs to the
  entry from then on (`{city}` becomes `{.city}`); conditions such as `enabled` and lists such as
  `options` stay shared. When it moves out, every binding to the entry gets a name of its own, with the
  value of the first entry. The test data follows, and the status line names the changes.

- **Undo** (Ctrl+Z) and **Redo** (Ctrl+Y) cover everything, including typed text and test data.
- **`Text`** shows the JSON of template and test data (Monaco, the editor of VS Code) with
  completion, hover help and error marks from the template schema. The text stays the only source:
  a change in the tree or the properties touches only its place, the formatting stays.
- The dividers between the areas can be dragged, or moved with the arrow keys.
- **`PowerShell`** writes a start script for the saved template next to it, `Start-<Name>.ps1`, with
  an empty function for every event and every paged table, and shows the command that starts it.
  It happens only once: the script is yours, the designer never changes it. If the template gets new
  events later, the status line names them after saving, and `PowerShell` shows the missing functions
  to copy. The script needs PowerShell 7.5 or newer and finds the uikit library by a relative path;
  adjust `$library` in it when you move it. It understands `$app.On('name', ...)` and
  `$app.Rows('id', ...)` with the name written out; names from variables are reported as missing.
- **`Run`** starts this script with `pwsh` in the folder of the template and shows its output and
  errors. If something is not saved or there is no script yet, it asks once and then does both. One
  script runs at a time: closing the output leaves it running, `Run` shows it again, `Stop` ends it.
  It also ends when the designer ends or another template is opened. `Stop` ends it at once; code in
  the script that cleans up at the end may not run.
- **`Hand over`** writes a zip file for a colleague, `<Name>.zip` in the project folder: the saved
  template, its start script, the test data, the language files, the uikit library with the licence
  texts of the parts it uses, and start files for Windows (`Start.cmd`), macOS (`Start.command`) and
  Linux (`start.sh`) with a short `README.txt`. First it lists the files; check the test data, it
  goes along as it is. The other computer needs PowerShell 7.5 or newer and a browser, but no Python
  and no installation of uikit. Your own script stays as it is, only the copy gets the path to the
  library in the package; for that the script must keep the line `$library = '...'`. The script behind
  a form made with `From script` is packed too, unchanged, and so is its follow-up script. Other files that your scripts use are not
  found and have to be added by hand. The package is not signed: Windows and
  macOS may warn about files from the internet.

### Form from a PowerShell script

`From script` on the start page (since 0.26.0) reads the `param()` block of a script in the project
folder and writes three files: the template, its test data and a start script `Start-<Name>.ps1`. The
script itself is only parsed, never run and never changed. Needs PowerShell 7.5 or newer; a script
that demands Windows PowerShell 5.1 is refused. Afterwards the form is an ordinary project: change it
in the designer and in the start script. If the parameters of the script change later, adapt it by
hand or create the form again; existing files are replaced only after a question.

| In the script | In the form |
|---|---|
| `[string]`, no type, `[uri]`, `[timespan]`, `[System.IO.FileInfo]` and similar | Text field |
| whole and decimal numbers, `[datetime]` | Number (limits from `ValidateRange`), date |
| `[switch]`, `[bool]` | Switch |
| `ValidateSet`, an enumeration | Selection |
| `[string[]]` and lists of numbers, dates or enumerations | Text field with one value per line |
| `[securestring]`, `[pscredential]` | Password field; its content never becomes part of the state |
| `Mandatory` | Required field |
| help text or comment of the parameter | Text below the field |
| fixed default | Stands in the field |
| computed default, e.g. `(Get-Date)` | Only named below the field |
| several parameter sets | You choose one when creating the form |
| `-Modus` with `Manual` and `Automatic` | No field, always `Automatic` |
| any other type | Left out and named; if such a parameter is mandatory, no form is made |

- An empty field is not passed on, so the default of the script counts.
- The fields scroll in the upper part of the window; `Start`, `Reset`, `Cancel`, progress, log and result stay
  in sight below. The script runs through `StartRun`, see "Long runs".
- **Dry run**: a `-DebugMode` or `-WhatIf` switch (the latter with `SupportsShouldProcess`) is on at
  first. Without it the form asks once before the script starts. A script without a dry run starts
  without a question.
- With `SupportsShouldProcess` the start script passes `-Confirm:$false`, because nobody can answer
  in a window without a console. Other places that ask (`Read-Host` and similar) are named with their line numbers
  on the start page; change them in the script.
- **`Cancel`** asks once, then stops the script at once; its work may be left half done. If the script
  can end in good order, let it look for a file in its loop and enter that file as `$cancelFile` in
  the start script.
- `$targetScript` in the start script is the path to your script, relative to the start script.
- **Result as a table** (since 0.28.0): objects the script returns stand under `Result`, with sorting, a
  filter and `Save as CSV`; texts stay in the `Log`. The rows appear when the script has ended.
  - The columns are the ones PowerShell shows by default for the type, otherwise all properties, at
    most 30; what is left out is named. For other columns end the script with `Select-Object`.
    `Format-Table` and similar make text, which goes to the log.
  - At most 5,000 rows, also in the CSV file; the window names the total. `$maxRows` in the start
    script changes the limit, `0` sends the objects to the log as before.
  - After an error or a cancel the rows so far stay there, marked as incomplete. The next start
    empties the table.
  - Dates and numbers with decimals appear as the region of the viewer writes them (since 0.32.0), whole
    numbers as they are. The input fields follow the region too (since 0.33.0), also in older forms; the script
    gets the same values as before. For a fixed region add `-Region de-DE` to `New-UikitApp` in the start script. The
    follow-up script, `Show command` and the comparison keep the neutral values. Forms made before
    0.32.0 stay as they are.
  - Everything the script returns is visible to everybody who has the window open, secrets too.
- **`Show command`** (since 0.28.0) shows the call with the current values for the PowerShell console,
  to select and copy.
  - Passwords and fields whose name sounds like a secret are not in it: the command asks for them
    (`Read-Host`, `Get-Credential`). **A secret in a field with an ordinary name stands there in
    plain text.**
  - Password fields of the window are empty afterwards; fill them in again before `Start`.
- Forms made before 0.28.0 stay as they are; create the form again to get the table and the command.
- **Follow-up script** (since 0.29.0): choose a second script when creating the form, and the window runs
  it once for every row you tick in the result, e.g. a report first, then a change for the chosen
  entries. This script is only read as well when the form is created.
  - **Tick**: single rows, or `Tick shown` for everything the filter leaves over; `Untick all` takes all
    ticks away. The total stands beside the buttons. Rows of an incomplete result can be ticked too.
  - **`Follow-up`**: for every parameter you choose the column its value comes from. Columns of the same
    name are chosen already. With `(own value)`, or without a matching column, a field appears whose
    value counts for all rows. An empty cell is not passed on, so the default of the script counts; a
    column for a list parameter gives a single value. Passwords cannot come from a column.
  - **Dry run**: on at first, as for the first script, and starts without a question. The real run asks
    first and names the number of calls, the columns and the first values; without a dry run it says so.
  - The calls run one after the other in one PowerShell process, with one log for both scripts. An
    error does not stop the remaining rows; `Cancel` does. Every row then shows `Dry run ok`, `Done`,
    `Failed: ...` or that it was not finished. An error the script only writes (`Write-Error`) counts
    as failed too. After a real run the successful rows lose their tick, so the rest can be repeated.
  - Every button in the window empties the password fields: fill them in right before `Start follow-up`.
  - `Save as CSV` includes the columns `Tick` (1 or 0) and, after a run, `Follow-up`.
  - Not possible: more than one follow-up script, calls at the same time, `Show command` for it.
  - Forms made before 0.29.0 stay as they are; create the form again to get this.
- **Comparison with an earlier result** (since 0.30.0): `Keep for comparison` saves the shown result. Later
  results are compared with it until you keep another one.
  - **Key column**: tells the rows apart, e.g. a URL or an ID. The first column with a different value in
    every row is proposed; a column with empty or repeated values is refused.
  - The column `Change` shows `New`, `Removed` or what is different, e.g. `SizeMB: 222 → 225`. `Only
    changes` hides the other rows. Removed rows cannot be ticked. A line above the table names the date
    of the kept result and the totals, also columns that only one of the two results has.
  - After an error, a cancel or with more than 5,000 rows the result is incomplete: it can neither be
    kept nor compared, and the window says why. **An error the script only writes (`Write-Error`) does
    not make the result incomplete**: objects missing because of it appear as `Removed`.
  - `Save as CSV` saves the shown rows, so with the column `Change` and the removed rows.
  - **The kept result is a plain text file** with all rows, `<Name>.compare.json` next to the start
    script. It is only written with this button; `Delete kept result` in the same dialog removes it.
    `Hand over` does not pack it. Keep it out of Git (`*.compare.json`). People who use the form from
    one shared folder share the file.
  - Not possible: several kept results, comparing two files of your choice.
  - Forms made before 0.30.0 stay as they are; create the form again to get this.
- **`Browse` for files and folders** (since 0.31.0): stands beside text fields of the type `FileInfo` or
  `DirectoryInfo` and beside those whose name ends in `Path`, `File`, `Folder` or `Directory` (not
  `$Profile`), also for the follow-up script. Typing the path stays possible.
  - It opens a folder view in the window, the same in the browser and in the native program. It shows the
    folders of the computer the script runs on, with everything the user who started the form may
    read, hidden entries too.
  - It starts at the path in the field, or at the nearest folder that exists, otherwise in the home folder.
    A double click opens a folder or takes a file. `Up` and `Home` lead on.
  - For a new file open its folder and type the name. Nothing is created, renamed or deleted.
  - A field for files takes only files, one for folders only folders. A field ending in `Path` takes both:
    without a name it gets the folder that is open.
  - At most 5,000 entries per folder are shown; type the name of any other.
  - **If the form is opened for other computers** (`-Address` other than `127.0.0.1`, `localhost` or
    `::1`), the button is not there, so nobody else can look through the folders.
  - `Browse` empties password fields like every other button: fill them in last.
  - Forms made before 0.31.0 stay as they are; create the form again to get this.
- **Values of the last run** (since 0.27.0): when the script starts, the form saves text, number, date,
  selection and list fields as `<Name>.last.json` next to the start script and fills them in at the
  next start; a line above the fields says so. `Reset` brings back the defaults of all fields, empties
  password fields and deletes the file.
  - Never saved: password fields and the user name beside them, switches (so the dry run is on again
    at every start) and fields whose name sounds like a secret (`password`, `secret`, `token`,
    `apikey`, `credential` and similar). The saved fields stand in `$remember` in the start script;
    change the list there, `@()` saves nothing.
  - **The file is plain text.** Only the name of a field is checked: a secret in a text field with an
    ordinary name, e.g. `$Access`, is saved. Declare such a parameter as `[securestring]`, or take
    the field off the list.
  - `Hand over` does not pack the file. Keep it out of Git (`*.last.json`). If several people use the
    form from one shared folder, they share the file, and the last run counts.
  - If the file cannot be read or written, the log gets a warning and the form works without it.
  - Forms made before 0.27.0 stay as they are; create the form again to get this.

How it works:

- Every change is checked after a short pause (same checks as the check command). A draft
  without errors appears in the preview at once, **without saving**. With errors the preview
  keeps the last good draft.
- Problems are listed at the bottom and marked in the text; a click selects the element or jumps
  to the place in the text.
  Web-only elements are listed as notes, because the native renderer refuses such a template.
  A binding without test data is a warning, not an error.
- The preview is a real renderer. With `Try`, inputs change the test state, events appear as messages
  (`event form.save {...}`), paged tables get 1000 generated sample rows.
- `Language` and `Mode` switch the preview. Language files are read from disk next to the
  template; they are not edited in the designer.
- `Save` (or Ctrl+S) writes the template and the test data, nothing else. If a file was
  changed on disk in the meantime, the designer asks before overwriting.

Security: bound to 127.0.0.1, access token in the address, requests from other sites refused.
With a project folder the designer opens and creates templates only in there. It writes only the open
template, its test data and, on request, a start script that does not exist yet, the three files of
`From script` and the zip file of `Hand over` (existing ones only after a question). `Run` starts only the
start script of the open template (`Start-<Name>.ps1` next to it), with your rights and only on a
click. Look into a script you got from someone else before you run it. Its output is not logged.

Monaco 0.58.0 (MIT) is vendored under `designer/web/vendor/monaco/` without the workers for
CSS, HTML and TypeScript and without UI translations. It is loaded through its AMD build, which
Monaco marks as deprecated; a later Monaco version may need a different way of loading.

`Native preview` opens the current draft in the native display program as a second window
(the program must be built, see below). A draft with web-only elements is refused with the
list of those elements.

Not planned: editing of language and theme files, start scripts and packages for Python and Go.

## Native display program

`uikit-native` is a standalone program that shows a template in a native window (egui/eframe,
MIT/Apache-2.0; it replaced the earlier Slint program on 2026-12-20, REQUIREMENTS.md section
12). It contains no application logic: the application starts it, and it connects back over
the same WebSocket protocol the browser uses.

Prerequisites: Rust (stable, via rustup) and on Debian/Ubuntu roughly these packages (list
not verified): `build-essential pkg-config libxkbcommon-dev libwayland-dev`. It needs a system
font (egui's bundled fonts are switched off for the licence check): on Linux DejaVu Sans, Noto Sans
or Liberation Sans under `/usr/share/fonts`, on Windows Segoe UI or Arial, on macOS Arial. Without
one it exits with code 1 and lists the paths it tried. Headings, card titles, table headers, stat values
and bold `richtext` use the bold file of the same font (since 0.37.0), e.g. `DejaVuSans-Bold.ttf`; without it
they stay in the normal font.

```bash
cargo build --release --manifest-path native/Cargo.toml
```

```bash
cargo test --manifest-path native/Cargo.toml
```

```bash
cargo deny --manifest-path native/Cargo.toml check licenses
```

The licence check allows only permissive licences in the whole dependency tree
(`native/deny.toml`); a new dependency that fails it has to be replaced.

**Windows and macOS** (the Windows program was built on Linux, 25 MB, one file; not yet run on either
system). Two ways to get the program:

- GitHub: Actions > native > Run workflow (`.github/workflows/native.yml`, started by hand only).
  It builds Windows x64 and macOS arm64, attaches both programs to the run for 14 days and then
  runs the tests there. macOS can only be built this way or on a Mac.
- Windows on a Debian/Ubuntu machine: install `gcc-mingw-w64-x86-64`, then the two commands below.
  The program is `native/target/x86_64-pc-windows-gnu/release/uikit-native.exe`.

```bash
rustup target add x86_64-pc-windows-gnu
```

```bash
cargo build --release --target x86_64-pc-windows-gnu --manifest-path native/Cargo.toml
```

The programs are not signed, so Windows SmartScreen or macOS Gatekeeper may warn or block them. On
macOS the file from GitHub also needs `chmod +x uikit-native`. There is no tray icon and no desktop
message on either system, and `position="pointer"` has no effect there.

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

`uikit-native --version` prints `uikit-native <version>` (since 0.25.0), so an application can notice an outdated
program. Programs up to 0.24.1 print the usage text instead: no number in the answer means outdated.

Exit codes: `0` window closed or application said `close`, `1` `UIKIT_URL` missing or wrong, connection lost, or refused by the application (wrong
protocol version, bad token), `2` the template cannot be shown (invalid, or web-only
elements). The reason is on stderr.

State: version 0.2, built, tested and accepted on Linux/X11 2026-12-20 (block 1); Wayland is
not checked yet. No automated test opens a window. The layout after `web/uikit.css`
(REQUIREMENTS.md R12.8) was added afterwards and checked against the web the same day. Drawn: window, row,
column, grid, split, toolbar, menu and statusbar (fixed at the top and bottom), text, button
(with tooltip), input (single and multi line, password, secret, validation, live, on_submit,
default button), select, checkbox, switch, stat, progress, tabs with
`visible`/`enabled` per tab, dialog (modal; Esc, a click beside it or `✕` close it), table
(virtual scrolling, row selection, double click, sort by header click, paged loading, column
`visible`, `align`, `badges`, `context_menu`), image (png/jpeg data URL, `width`, `height`, `fit`).
Package D (accepted on Linux/X11 2026-12-20): `keys`, `navigates`, `on_blur`, `on_close`,
`hidden`, `app.window`, tray with `checked` entries, `checked` in the main menu.
Package E2: `repeat`, `align` on input and text. Package E3: `width` on dialog, `rows` on
multiline input. Package E4: nested `repeat`, `tree` table, `richtext`, date picker.

Known limits:

- Layout follows the web: `grow` shares the free space, `gap`/`padding` use the theme's
  `spacing` (s/m/l), tables are 240 px high or fill the space with `grow`. A row with growing
  children does not wrap.
- An input is 280 px wide, or as wide as its column in a `grid`. **Changed in 0.34.0:** with `grow` it takes the
  width it gets, and a `multiline` one fills its column also without `grow`. In a column that itself sits in a row, the
  column needs `grow` for that. Windows whose inputs already have `grow` look different now.
- Without `view` the changed ratio of a split lasts until the application sends a new template.
- `choose_file` opens the system's file dialog through the XDG desktop portal; the window waits while it is open. Without a running `xdg-desktop-portal` the
  application gets `{"path": null}`, the same as a cancel.
- Shortcuts work as in the web; a button also counts its parents' `enabled`.
- A closed `select` with the focus: a letter takes the next option that starts with it (case ignored,
  starting over at the end) and sends `on_change`. Each letter counts on its own. In the web a letter
  opens the list and marks the option, Enter takes it.
- Table `context_menu`: a right click selects the row and opens the menu, as in the web; unlike
  the web, entries with `visible` false are left out, as in the main menu.
- An image's `alt` goes to screen readers (accesskit), untested; a `src` that is no png/jpeg
  data URL leaves the box empty and prints a note on stderr.
- The theme file sets colours, radius, font size and row height; the font itself is the system
  font found at start, not `font.family`.
- Inputs: `pattern` uses Rust regex syntax, not JavaScript's; `suggestions` is ignored (free
  text still works).
- A new `init` (language or light/dark switch) forgets typed text and local table settings, except
  what `view` remembers.
- Keys in a `paged` table (also through `navigates`) stop at the last loaded row until the next
  page has arrived; the next key press goes on.
- `app.window` keeps the window on one monitor that starts at 0,0; `"pointer"` reads the mouse
  through X11 (`x11rb`). Wayland: position, `"pointer"` and focus have no effect.
- A menu entry with `checked` shows a tick box instead of its shortcut text (the shortcut still
  works). Table `context_menu` entries show no tick.
- Tray: Linux only; `on_close` and the native `geometry` on connect are not tried in the catalog.
- `repeat`: as in the web, entries are rebuilt when the list's length changes; text typed in an
  entry and not yet taken over is lost then.
- Date picker: labels (Save, Cancel, month names) are English, from egui_extras; a day click
  alone does not set the date, Save does.

## Self-test

```bash
python3 -m unittest discover tests
```

```bash
node --test tests/test_core.mjs tests/test_locate.mjs tests/test_edit.mjs tests/test_build.mjs
```

```bash
pwsh -NoProfile -File tests/Test-UikitPowerShell.ps1
```

The first covers check command, Python library (own WebSocket client), catalog application,
designer server and the start of the native program (with a stand-in script, so no Rust is
needed). Where `pwsh` is installed it also runs the PowerShell self-test (third command), the
self-test of the script GUI example (`tests/Test-DemoReportUi.ps1`), starts a script written by the designer and drives the PowerShell
catalog with the Python test client; without `pwsh` these are skipped. Where `go` is installed it
also runs the Go library's own tests (`go test ./...`), compiles for Windows and macOS and drives
the Go catalog (`tests/test_go.py`).
The second covers the template logic of the web renderer (`web/core.js`) and how
the designer finds and changes places in the text (Node 20 or newer). Where Firefox is installed, the first
command also loads the catalog in a headless Firefox and fails on any error in the page's
console (`tests/test_browser.py`), and operates small templates with real mouse and key presses
(`tests/test_clicks.py`: inputs, table and its cells, filter and CSV file, remembered view, dialog, nested `repeat`, lost connection, the
Content-Security-Policy from "Go library", printing). It drives
Firefox over its built-in remote control (`tests/marionette.py`), nothing has to be installed for
that; only the print tests need `pdftotext` (package `poppler-utils`) and are skipped without it. The
designer is operated the same way (`tests/test_designer_clicks.py`). The native program has its own unit tests
(`cargo test`, see above).

GitHub runs the same tests on Windows, macOS and Linux with every push and on demand
(Actions > tests, `.github/workflows/tests.yml`); the click tests run on Linux only. The log names
every test that was skipped on a system, and why. A failing run blocks nothing.
