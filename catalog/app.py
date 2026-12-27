#!/usr/bin/env python3
"""uikit catalog: shows every element once and answers every event of catalog.ui.json.

    python3 catalog/app.py              open the catalog in the browser
    python3 catalog/app.py --no-browser print the address instead (it contains the access token)
    python3 catalog/app.py --port 8765  fixed port instead of a free one
    python3 catalog/app.py --native     open it in the native display program instead
                                        (without the tab of web-only elements)
    python3 catalog/app.py --users FILE with the login option (README, "Login option")

Doubles as the reference for how an application uses the Python library.
"""
import argparse
import copy
import json
import logging
import random
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "python"))

from uikit import App, check  # noqa: E402

LOG_ROWS = 100_000
LOG_START = datetime(2026, 1, 1)
TABS = ["inputs", "tables", "web"]  # main_tabs in links (the last one is missing natively)


def native_template():
    """The catalog template without the tabs that hold web-only elements."""
    doc = json.loads((HERE / "catalog.ui.json").read_text(encoding="utf-8"))
    web_only = check.web_only_types(check.load_schema("template.schema.json"))
    for el, _path, _parent in check.elements(doc["root"]):
        if el["type"] == "tabs":
            el["children"] = [tab for tab in el["children"]
                              if not any(e["type"] in web_only for e, _p, _q in check.elements(tab))]
    return doc


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-browser", action="store_true", help="print the address instead of opening the browser")
    parser.add_argument("--port", type=int, default=0, help="port to listen on (default: a free one)")
    parser.add_argument("--native", action="store_true", help="open the native display program instead of the browser")
    parser.add_argument("--users", type=Path, help="user file: switch the login option on (tools/uikit_user.py)")
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on (default: this computer only)")
    parser.add_argument("--tls", nargs=2, metavar=("CERT", "KEY"), help="certificate and key file: serve https")
    parser.add_argument("--view", type=Path, default=HERE / "view.json", help="file that remembers column widths, sorting and splitter (default: catalog/view.json)")
    parser.add_argument("--verbose", action="store_true", help="debug log")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    state = json.loads((HERE / "state.json").read_text(encoding="utf-8"))
    initial_form = copy.deepcopy(state["form"])
    try:
        app = App(HERE / "catalog.ui.json", state=state, port=args.port, renderer="native" if args.native else "web",
                  doc=native_template() if args.native else None, host=args.host, users=args.users, tls=args.tls,
                  icon=HERE / "icon.png")  # with --users the browser can install the catalog
    except (ValueError, OSError) as e:  # broken template, user file or certificate: one line, no traceback
        sys.exit(f"catalog: {e}")
    maximized = [False]  # Alt+3 toggles it
    app.keep("me.view", args.view)  # column widths, sorting and splitter position survive a restart

    @app.on("about.open")
    def about_open(data):
        app.set("ui.about_open", True)

    @app.on("about.close")
    def about_close(data):
        app.set("ui.about_open", False)

    @app.on("about.pin")
    def about_pin(data):  # a secret input: its text arrives only here, never in the state; never log it
        pin = data.get("secrets", {}).get("pin", "")
        app.notify(f"PIN received ({len(pin)} characters); the field is empty again.", "success" if pin else "warning")

    @app.on("file.choose")
    def file_choose(data):  # native only: the browser has no file dialog the application can open
        app.choose_file("file.chosen", filters={"uikit template": "*.ui.json", "JSON": "*.json"})

    @app.on("file.chosen")
    def file_chosen(data):
        app.set("status.message", data["path"] or "no file chosen")

    @app.on("uikit.disconnect")
    def disconnected(data):  # reserved event: a window or browser tab went away
        logging.getLogger("catalog").info("%s renderer disconnected", data["renderer"])

    @app.on("app.quit")
    def quit_(data):
        app.close()

    @app.on("tray.show")
    def tray_show(data):  # native on Linux only: the web has no tray
        app.set("status.message", f"tray.show {json.dumps(data)}")
        app.window(visible=True, focus=True)

    @app.on("view.toggle_dark")
    def toggle_dark(data):
        app.set_mode("light" if app.mode == "dark" else "dark")
        app.set("ui.dark", app.mode == "dark")  # tick in the menu

    @app.on("lang.de")
    def lang_de(data):
        app.set_lang("de")

    @app.on("lang.en")
    def lang_en(data):
        app.set_lang("en")

    for event, region in {"device": None, "de": "de-DE", "ch": "de-CH", "us": "en-US", "iso": "iso"}.items():
        app.on(f"region.{event}")(lambda data, region=region: app.set_region(region))

    @app.on("demo.notify")
    def demo_notify(data):
        app.notify("@msg.hello", "info")

    @app.on("demo.desktop")
    def demo_desktop(data):  # a click on it shows the window
        app.notify("@msg.hello", desktop=True, event="tray.show")

    @app.on("view.toggle_keys")
    def toggle_keys(data):  # speech input and tremor trigger single keys by accident: users must be able to switch them off
        app.set("ui.single_keys", not app.get("ui.single_keys"))

    @app.on("key.search")
    def key_search(data):
        app.set("ui.tab", TABS.index("tables"))
        app.focus("find")

    @app.on("data.reload")
    def reload_(data):
        devices = app.get("devices")
        for d in devices:
            d["ms"] = random.randint(1, 40) if d["state"] == "online" else None
        app.update({"devices": devices, "status.message": datetime.now().strftime("reloaded %H:%M:%S")})

    @app.on("device.sort")
    def device_sort(data):
        key = data.get("key") if data.get("dir") in ("asc", "desc") else "id"
        devices = sorted(app.get("devices"), key=lambda d: (d.get(key) is None, d.get(key) or 0 if key in ("id", "ms") else str(d.get(key))),
                         reverse=data.get("dir") == "desc")
        app.set("devices", devices)

    @app.on("view.reset")
    def view_reset(data):  # the window sends no on_sort for this: put the rows back as well
        app.set("me.view", {})
        app.set("devices", sorted(app.get("devices"), key=lambda d: d["id"]))

    @app.on("device.edit")
    def device_edit(data):  # a cell writes nothing itself: check key and value here, whatever is not stored keeps its old value
        key, value = data.get("key"), data.get("value")
        if isinstance(value, {"watch": bool, "note": str}.get(key, ())):
            app.set("devices", [{**d, key: value} if d["id"] == data.get("row_key") else d for d in app.get("devices")])

    @app.on("receipt.edit")
    def receipt_edit(data):  # columns with a format bring neutral values, whatever the region: "2026-12-26" and 1234.5
        key, value = data.get("key"), data.get("value")
        if isinstance(value, {"date": str, "amount": (int, float), "tax": str}.get(key, ())):
            new = {key: value}
            if key == "amount":  # refused: the old amount stays, the cell shows why until a valid one comes
                new = {"amount_error": "Must not be below 0"} if value < 0 else {"amount": value, "amount_error": ""}
            elif key == "tax" and value not in ("yes", "no", "ask"):
                return
            groups = [{**g, "children": [{**r, **new} if r["id"] == data.get("row_key") else r for r in g["children"]]} for g in app.get("receipts")]
            app.set("receipts", [{**g, "amount": sum(float(r["amount"]) for r in g["children"])} for g in groups])

    @app.on("stat.devices")
    def stat_devices(data):  # a click marks the tile, a second click clears it
        app.set("ui.stat_active", not app.get("ui.stat_active"))

    # shortcut: the application errors below are English only (the library has no translate call), add one when an app needs it
    @app.on("form.save")
    def save(data):  # only arrives if the renderer found all inputs valid; a check only the application can make follows
        taken = app.get("form.name") == "localhost"
        app.set("err.name", "localhost is reserved, choose another name." if taken else "")
        if not taken:
            app.notify("@msg.saved", "success")

    @app.on("form.kind_changed")
    def kind_changed(data):
        printer = app.get("form.kind") == "printer"
        app.set("err.kind", "Printers are not monitored yet." if printer else "")

    @app.on("form.reset")
    def reset(data):
        app.update({"form": copy.deepcopy(initial_form), "err": {"name": "", "kind": ""}})
        app.focus("name")

    def check_devices(run):  # runs in the background; only pretends to ask the devices
        devices, online = app.get("devices"), 0
        time.sleep(1)  # no progress yet: the bar shows "duration unknown"
        for n, d in enumerate(devices, 1):
            if run.cancelled:  # nothing else stops the run
                break
            run.progress(100 * n / len(devices), d["name"])
            run.log(f"{d['name']}: {d['state']}")
            online += d["state"] == "online"
            time.sleep(0.1)
        return f"{online}/{len(devices)}"

    @app.on("job.start")
    def job_start(data):
        app.start_run("job", check_devices)

    @app.on("job.cancel")
    def job_cancel(data):
        app.cancel_run("job")

    @app.route("/healthz", public=True)
    def healthz(request):  # own HTTP path, e.g. for a monitoring system
        return 200, {"ok": True, "devices": len(app.get("devices"))}

    def contacts_total():
        app.set("contacts_total", f"{sum(c.get('amount') or 0 for c in app.get('contacts')):.2f}")

    @app.on("contacts.add")
    def contacts_add(data):  # repeat: a longer list is all it takes, no new template
        app.set("contacts", app.get("contacts") + [{"name": "", "amount": None, "paid": False, "tab": 0, "phones": [], "invoices": []}])

    def set_phones(i, change):  # replace one contact's phone list, the rest stays
        contacts = app.get("contacts")
        app.set("contacts", [{**c, "phones": change(c.get("phones", []))} if n == i else c for n, c in enumerate(contacts)])

    @app.on("contacts.phone_add")
    def phone_add(data):  # button in the outer entry: data.index is the contact
        set_phones(data.get("index"), lambda p: p + [{"number": ""}])

    @app.on("contacts.phone_remove")
    def phone_remove(data):  # nested repeat: data.indexes = [contact, phone]
        c, p = data["indexes"]
        set_phones(c, lambda phones: [x for n, x in enumerate(phones) if n != p])

    @app.on("contacts.remove")
    def contacts_remove(data):  # data.index: the entry whose button was clicked
        app.set("contacts", [c for i, c in enumerate(app.get("contacts")) if i != data.get("index")])
        contacts_total()

    # A dialog cannot sit in a repeat entry (R3.56): one shared dialog edits a copy of the entry.
    @app.on("contacts.edit")
    def contacts_edit(data):
        c = app.get("contacts")[data["index"]]
        app.set("edit", {"index": data["index"], "name": c["name"], "amount": c["amount"]})
        app.set("ui.edit_open", True)

    @app.on("contacts.edit_save")
    def contacts_edit_save(data):
        e = app.get("edit")
        app.set(f"contacts.{e['index']}", {**app.get("contacts")[e["index"]], "name": e["name"], "amount": e["amount"]})
        app.set("ui.edit_open", False)
        contacts_total()

    @app.on("contacts.edit_cancel")
    def contacts_edit_cancel(data):
        app.set("ui.edit_open", False)

    @app.on("contacts.changed")
    def contacts_changed(data):
        contacts_total()

    @app.on("form.delete")
    def delete(data):
        app.notify("@msg.deleted", "warning")

    @app.rows("log")
    def log_rows(offset, count, sort):
        """100,000 rows that exist only as a formula: the renderer never gets more than it shows."""
        descending = bool(sort) and sort.get("dir") == "desc"
        rows = []
        for i in range(offset, min(offset + count, LOG_ROWS)):
            nr = LOG_ROWS - i if descending else i + 1
            rows.append({"nr": nr, "time": (LOG_START + timedelta(seconds=37 * nr)).strftime("%Y-%m-%d %H:%M:%S"),
                         "text": f"log entry {nr}"})
        return LOG_ROWS, rows

    @app.on("key.slot")
    def key_slot(data):  # Alt+1: window to the mouse, Alt+2: hidden for 2 s, Alt+3: maximize/restore; native only, the web just shows the event
        app.set("status.message", f"key.slot {json.dumps(data)}")
        logging.getLogger("catalog").info("key.slot %s", data.get("slot"))
        if data.get("slot") == 1:
            app.window(position="pointer", focus=True)
        elif data.get("slot") == 3:
            # shortcut: the renderer does not report the window state, so a hand-maximized window needs two presses; add a report when an app needs it
            maximized[0] = not maximized[0]
            app.window(maximized=maximized[0])
            logging.getLogger("catalog").info("window maximized=%s sent", maximized[0])
        else:
            app.window(visible=False)
            threading.Timer(2, app.window, kwargs={"visible": True, "focus": True}).start()

    @app.on("tab.changed")
    def tab_changed(data):  # the address then names the open tab: /?tab=tables
        if data.get("value") in range(len(TABS)):
            app.link(tab=TABS[data["value"]])
        app.set("status.message", f"tab.changed {json.dumps(data)}")

    @app.on("uikit.link")
    def link_opened(data):  # reserved event: a link was opened, or Back or Forward; anybody can write one, so check it
        app.set("ui.tab", TABS.index(data["tab"]) if data.get("tab") in TABS else 0)

    @app.on("*")
    def other(name, data):  # selections, ...: just show what arrived
        app.set("status.message", f"{name} {json.dumps(data)}" if data else name)

    try:
        app.run(open_browser=not args.no_browser)
    except RuntimeError as e:  # native display program not built
        sys.exit(str(e))


if __name__ == "__main__":
    main()
