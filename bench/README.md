# bench: web vs. native list benchmark (R9.1)

Decides whether Slint is fast enough to be the native renderer. Both sides show the same
list of 100,000 rows (three columns, only visible rows are built) and run the same script:
one sweep through the whole list in 3 s, then 300 selection steps.

## Prerequisites

- Linux desktop session (the benchmark opens real windows)
- `chromium` on the PATH (or pass `--browser`)
- Python 3.11+ and, for the native side, a venv with the Slint package:

```bash
python3 -m venv bench/.venv
```

```bash
bench/.venv/bin/pip install --pre slint
```

## Usage

```bash
python3 bench/run_bench.py both
```

| Parameter | Meaning |
|---|---|
| `web` / `native` / `both` | which renderer to measure |
| `--runs N` | runs per renderer (default 3) |
| `--manual` | no measurement; window stays open, try arrow keys / PgUp / PgDn / Home / End by hand |
| `--browser NAME` | browser binary (default `chromium`) |
| `--browser-arg ARG` | extra browser argument, repeatable |

## Output

One JSON line per run on stdout, all runs in `bench/results.json`. Exit code 1 if a run failed;
the full error text is in the `fehler` field.

| Field | Web | Native |
|---|---|---|
| `start_ms` | process start until first paint | process start until first event-loop pass after `show()` (about one frame early) |
| `speicher_mb` | PSS of the whole browser process tree | PSS of the process (includes the Python interpreter) |
| scroll | `scroll_bildabstand`: time between frames | `scroll_blockade`: gaps between 1 ms timer ticks, i.e. how long drawing blocked the event loop |
| selection | `auswahl_bis_gezeichnet`: change until painted | `auswahl_blockade`: same gap metric |

## Limits

- The two sides use different metrics for scroll and selection; compare `max_ms`/`p95_ms`
  as "longest stall", not as identical quantities. Judge keyboard feel with `--manual`.
- Native runs Slint through its Python binding (beta). The real renderer will be Rust, so
  start time and memory here are an upper bound.
- The web side uses a hand-written virtual list, not the table library chosen for the framework.
