#!/usr/bin/env python3
"""Takes the README screenshots (docs/images/*.png) with a headless Firefox.

    python3 tools/readme_screenshots.py            all shots
    python3 tools/readme_screenshots.py --out DIR  somewhere else (for a look before replacing them)

Each shot starts the catalog template (or the PowerShell example form) with the made-up data of
catalog/state.json plus a few changed values, so no real data ends up in the pictures. Only the web
renderer is shown; a window of the native program cannot be taken without a desktop.
Firefox is driven over Marionette (its built-in remote control), because its --screenshot option
shoots at the load event, before paged rows and progress bars have arrived.
Exit codes: 0 all taken, 1 a shot failed, 2 Firefox missing.
"""
import argparse
import base64
import copy
import json
import logging
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tests")]

from marionette import FIREFOX, Marionette  # noqa: E402
from uikit import App  # noqa: E402

log = logging.getLogger("readme_screenshots")
CATALOG = ROOT / "catalog" / "catalog.ui.json"
DEMO = ROOT / "powershell" / "examples" / "demo-report.ui.json"
WIDTH, HEIGHT = 1200, 1100  # tall enough for a few devices above the catalog's fixed 0.4 split
SETTLE = 2.5  # seconds after the load event for rows, charts and progress bars


def catalog_state(job=None, **ui):
    state = json.loads((ROOT / "catalog" / "state.json").read_text(encoding="utf-8"))
    state["ui"].update(ui)
    state["job"].update(job or {})
    return state


def demo_state():
    lines = [f"2026-12-21 09:14:{n:02d} [INFO] Item {n:03d}: WouldDelete" for n in range(12, 24)]
    return {
        "form": {"site_url": "https://contoso.example.org/sites/demo", "debug": True, "output": "/home/user/reports"},
        "run": {"running": True, "phase": "running", "percent": 46, "status": "Item 023 (23/50)", "result": "", "exit_code": None,
                "log": [{"nr": i + 1, "line": line} for i, line in enumerate(lines)], "last": len(lines)},
        "ui": {"confirm": False},
    }


# name: template, state, light/dark
SHOTS = {
    "catalog-inputs": (CATALOG, lambda: catalog_state(tab=0), "light"),
    "catalog-tables": (CATALOG, lambda: catalog_state({"running": True, "phase": "running", "percent": 62.5, "status": "switch-branch-02"}, tab=1, stat_active=True), "light"),
    "catalog-charts-dark": (CATALOG, lambda: catalog_state(tab=2), "dark"),
    "catalog-dialog": (CATALOG, lambda: catalog_state(tab=0, about_open=True), "light"),
    "powershell-script-gui": (DEMO, demo_state, "light"),
}


def log_rows(offset, count, sort):
    # shortcut: a plain copy of the catalog's paged log, without its sorting; share it if it grows
    return 100_000, [{"nr": i + 1, "time": f"2026-01-01 08:{i // 60 % 60:02d}:{i % 60:02d}",
                      "text": f"log entry {i + 1}"} for i in range(offset, offset + count)]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "images", help="target folder")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not FIREFOX:
        log.error("Firefox not found; install it (apt install firefox-esr) and run again")
        return 2
    args.out.mkdir(parents=True, exist_ok=True)
    failed = 0
    try:
        browser = Marionette(WIDTH, HEIGHT)
    except RuntimeError as e:
        log.error("%s", e)
        return 1
    try:
        for name, (template, state, mode) in SHOTS.items():
            app = App(template, state=copy.deepcopy(state()), mode=mode, lang="en")
            if template == CATALOG:
                app.rows("log")(log_rows)
            try:
                app.start()
                browser.open(app)
                time.sleep(SETTLE)
                png = browser.call("WebDriver:TakeScreenshot", {"full": False, "hash": False})["value"]
                target = args.out / f"{name}.png"
                target.write_bytes(base64.b64decode(png))
                log.info("%s written", target)
            except Exception as e:  # one broken shot must not stop the others
                log.error("%s failed: %s", name, e)
                failed += 1
            finally:
                app.close()
    finally:
        browser.close()
    log.info("%d of %d shots taken", len(SHOTS) - failed, len(SHOTS))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
