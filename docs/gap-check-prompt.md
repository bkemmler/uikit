# Gap check before moving a project to uikit

Prompt for a Claude session in **another project**. It lists what the project's UI needs that
uikit cannot do yet, **before** any code is rebuilt. Output: `FRAMEWORK-GAPS.md` in the
project root (same format as the NetWatcher gap file).

Use: add the uikit folder to the session (or clone `https://github.com/bkemmler/uikit`), then say:
`Run the gap check in <uikit path>/docs/gap-check-prompt.md`. The same prompt re-checks an
existing gap file after uikit has changed.

---

## Prompt

You check whether this project's user interface can be built with uikit. **Do not change any
project code.** The only file you write is `FRAMEWORK-GAPS.md` in the project root.

**Sources of truth for uikit** (read these, never answer from memory):
- `schema/template.schema.json`: every element and property. This decides what exists.
- `README.md`: sections "Template in short", the additions table, "Python library" (login option),
  "PowerShell library", "Native display program" (native limits).
- `docs/protocol.md`: what the application can send and receive (state, patch, notify, events).
- `python3 tools/uikit_check.py --list-elements`: the element list, with `web only` marks.
- Note the uikit commit you checked against: `git -C <uikit path> rev-parse --short HEAD`.

**Step 1: inventory the project UI.** Read the current UI code (templates, pages, routes, JS,
forms). List every part with `file:line`:
- Views and navigation: pages, tabs, dialogs, menus, deep links / URLs per record.
- Inputs and forms: field types, validation, autocomplete, file upload, buttons beside fields.
- Lists and tables: sorting, filtering, paging, column choice, cell colours, row actions, bulk edit.
- Display: charts, stat tiles, badges, rich text, images, live updates.
- Layout details that matter to the look: alignment, widths, side by side vs. stacked.
- Server side next to the pages: downloads/exports, own HTTP/JSON routes, health checks,
  login, TLS, sessions, per-user state, background jobs pushing updates.

**Step 2: map each part to uikit.** For each part name the element and properties that cover it,
with evidence (`schema/template.schema.json:<line>` or the README section). Combinations count:
`row` with `align` and `grow`, conditions with `visible`/`enabled`, state paths, events.
Also note whether the native renderer supports it (README native limits, `web only`).

**Step 3: prove doubtful cases.** Before you call anything a gap, search the schema, `web/uikit.js`
and `README.md` for it (`grep -n`). If a mapping is unsure, write a small template using it to
`.scratch/gapcheck.ui.json` and run `python3 <uikit path>/tools/uikit_check.py
.scratch/gapcheck.ui.json`. A part is a gap **only** if no combination of existing elements,
properties and protocol messages covers it. Claiming a feature is missing when it exists is the
worst mistake here; say which search you ran.

**Step 4: separate framework gaps from project choices.** If the problem comes from how the project
would use uikit (wrong container, missing `grow`), it is not a gap: put it in the mapping as a
hint. Only what uikit itself cannot express goes into the gap table.

**Step 5: write `FRAMEWORK-GAPS.md`.** If the file exists, keep its numbers, continue numbering
(never renumber), and re-check every open gap against the current uikit: closed ones get
~~strikethrough~~ and urgency `closed`. Structure:

```markdown
# Framework gaps (uikit) found by <project>

uikit commit used: `<hash>`. Nothing here is rebuilt inside <project>; each gap lists the interim workaround.

**Still open: G1, ...** <one sentence: which gaps block the switch>

| # | Missing | Needed for | Urgency | Workaround for now |
|---|---|---|---|---|
| G1 | <what uikit lacks, as a capability> | <the project feature, file:line> | high/medium/low | <what to do until it exists> |

## Mapping (covered by uikit)

| Project part (file:line) | uikit | Evidence | Native |
|---|---|---|---|
```

Urgency: **high** blocks the switch, **medium** the switch works but loses a feature,
**low** cosmetic or rarely used.

**Step 6: report and stop.** Tell the user in a few lines: number of gaps by urgency, which ones
block the switch, and anything you could not check. Then wait. The rebuild starts only after the
user has decided what to do with the gaps.
