"""Drives a headless Firefox over Marionette, its built-in remote control. Standard library only.
Used by tests/test_clicks.py and tools/readme_screenshots.py."""
import base64
import json
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

FIREFOX = shutil.which("firefox") or shutil.which("firefox-esr")
ELEMENT = "element-6066-11e4-a52e-4f735466cecf"  # the key under which WebDriver hands out elements
KEYS = {"Enter": "\ue007", "Tab": "\ue004", "Escape": "\ue00c", "Ctrl": "\ue009", "F2": "\ue032",
        "Home": "\ue011", "ArrowUp": "\ue013", "ArrowRight": "\ue014", "ArrowDown": "\ue015", "PageDown": "\ue00f",
        "ArrowLeft": "\ue012", "Shift": "\ue008", "F10": "\ue03a", "Space": " ", "Alt": "\ue00a", "Delete": "\ue017"}
WAIT = 10  # seconds until something expected must have happened


def until(condition, what="condition"):
    """Polls until condition() is truthy and returns that value; no fixed waiting in the tests."""
    deadline = time.monotonic() + WAIT
    while True:
        value = condition()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"not reached within {WAIT} s: {what}")
        time.sleep(0.05)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Marionette:
    """Starts Firefox and speaks the few commands needed: messages are 'length:json'.
    The page's console goes to the file self.console, downloads to the folder self.downloads."""

    def __init__(self, width=1200, height=900):
        if not FIREFOX:
            raise RuntimeError("Firefox not found; install it (apt install firefox-esr)")
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        port = free_port()
        profile = Path(self.tmp.name) / "profile"
        profile.mkdir()
        self.downloads = Path(self.tmp.name) / "downloads"
        self.downloads.mkdir()
        # no proxy: only 127.0.0.1 is needed, and a proxy asking for a login would block the page
        (profile / "user.js").write_text(f'user_pref("marionette.port", {port});\n'
                                         'user_pref("network.proxy.type", 0);\n'
                                         'user_pref("intl.accept_languages", "en");\n'
                                         'user_pref("browser.download.folderList", 2);\n'
                                         f'user_pref("browser.download.dir", {json.dumps(str(self.downloads))});\n'
                                         'user_pref("devtools.console.stdout.content", true);\n')
        self.console = Path(self.tmp.name) / "console.log"
        self.sock = None
        with self.console.open("wb") as out:
            self.process = subprocess.Popen([FIREFOX, "--headless", "--no-remote", "--marionette",
                                             "--remote-allow-system-access",  # for calendar()
                                             "--profile", str(profile)], stdout=out, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 60
            while not self.sock:
                try:
                    self.sock = socket.create_connection(("127.0.0.1", port), timeout=60)
                except OSError:
                    if time.monotonic() > deadline:
                        raise RuntimeError("Firefox did not open its remote control port") from None
                    time.sleep(0.3)
            self.file = self.sock.makefile("rb")
            self.next_id = 0
            self._read()  # greeting
            self.call("WebDriver:NewSession", {"capabilities": {}})
            self.call("WebDriver:SetWindowRect", {"width": width, "height": height})
        except BaseException:
            self.close()
            raise

    def _read(self):
        size = b""
        while not size.endswith(b":"):
            ch = self.file.read(1)
            if not ch:
                raise RuntimeError("Firefox closed the remote control connection")
            size += ch
        return json.loads(self.file.read(int(size[:-1])))

    def call(self, command, params):
        self.next_id += 1
        body = json.dumps([0, self.next_id, command, params]).encode()
        self.sock.sendall(str(len(body)).encode() + b":" + body)
        _kind, _id, error, result = self._read()
        if error:
            raise RuntimeError(f"{command}: {error.get('error')}: {error.get('message')}")
        return result

    def close(self):
        if self.sock:
            self.file.close()
            self.sock.close()
        self.process.kill()
        self.process.wait()
        self.tmp.cleanup()

    # ---- pages ----

    def open(self, app):
        """Shows a started uikit App."""
        self.call("WebDriver:Navigate", {"url": f"{app.url}#token={app.token}"})

    def js(self, script, *args):
        return self.call("WebDriver:ExecuteScript", {"script": script, "args": list(args)})["value"]

    def calendar(self, script="return true"):
        """Runs script with d, the document of Firefox's own calendar; None while that is closed."""
        self.call("Marionette:SetContext", {"value": "chrome"})
        try:
            return self.js("const p = document.getElementById('DateTimePickerPanel');"
                           "const d = p?.state === 'open' && p.querySelector('iframe, browser')?.contentDocument;"
                           "if (!d || !d.querySelector('.days-view .selection, .days-view .today')) return null;" + script)
        finally:
            self.call("Marionette:SetContext", {"value": "content"})

    def choose(self, label=None):
        """Takes this entry of the open list of a <select>, or closes the list; keys do not reach it."""
        def done():
            self.call("Marionette:SetContext", {"value": "chrome"})
            try:
                return self.js("const p = document.getElementById('ContentSelectDropdown')?.menupopup;"
                               "if (p?.state !== 'open') return false;"
                               "if (arguments[0] === null) { p.hidePopup(); return true; }"
                               "const item = [...p.querySelectorAll('menuitem')].find((i) => i.label === arguments[0]);"
                               "if (item) p.activateItem(item);"
                               "return !!item;", label)
            finally:
                self.call("Marionette:SetContext", {"value": "content"})
        until(done, f"the open list has {label!r}")

    def print_pages(self):
        """Prints the page like Ctrl+P and returns the text of each sheet (needs pdftotext)."""
        pdf = base64.b64decode(self.call("WebDriver:Print", {"background": True})["value"])
        out = subprocess.run(["pdftotext", "-layout", "-", "-"], input=pdf, capture_output=True, check=True).stdout
        return out.decode("utf-8").split("\f")[:-1]

    def text(self, css):
        return self.js("return document.querySelector(arguments[0])?.textContent ?? null", css)

    def texts(self, css):
        return self.js("return [...document.querySelectorAll(arguments[0])].map((n) => n.textContent)", css)

    def visible(self, css):
        return self.js("return !!document.querySelector(arguments[0])?.checkVisibility()", css)

    def find(self, css):
        """The first visible element, once it has stopped moving (dialogs and lists open animated)."""
        last = [None]

        def settled():
            try:
                found = self.js("""
                    const n = [...document.querySelectorAll(arguments[0])].find((e) => e.checkVisibility());
                    if (!n) return null;
                    n.scrollIntoView({ block: 'nearest', inline: 'nearest' });
                    if (!n.isConnected) return null;  // scrolling made a table draw its rows again
                    const r = n.getBoundingClientRect();
                    return [n, r.x, r.y, r.width, r.height];""", css)
            except RuntimeError as e:
                if "stale element" not in str(e):
                    raise
                found = None  # drawn again before the answer was on its way: not settled yet
            before, last[0] = last[0], found and found[1:]
            return found and found[1:] == before and found[0]
        return until(settled, f"{css} is visible")

    def click(self, css, count=1, button=0):
        """A real mouse click in the middle; button 2 is the right one."""
        press = [{"type": "pointerDown", "button": button}, {"type": "pointerUp", "button": button}] * count
        self._act({"type": "pointer", "id": "mouse", "parameters": {"pointerType": "mouse"}, "actions": [
            {"type": "pointerMove", "x": 0, "y": 0, "origin": self.find(css)}, *press]})

    def pull(self, *points):
        """Presses at the first point (x, y in the window) and moves over the others; release() ends it."""
        (x, y), *others = points
        self._perform({"type": "pointer", "id": "mouse", "parameters": {"pointerType": "mouse"}, "actions": [
            {"type": "pointerMove", "x": int(x), "y": int(y)}, {"type": "pointerDown", "button": 0},
            *({"type": "pointerMove", "x": int(x), "y": int(y), "duration": 60} for x, y in others)]})

    def release(self):
        self._perform({"type": "pointer", "id": "mouse", "parameters": {"pointerType": "mouse"},
                       "actions": [{"type": "pointerUp", "button": 0}]})
        self.call("WebDriver:ReleaseActions", {})

    def type(self, text):
        """Types into whatever has the focus."""
        self._act({"type": "key", "id": "keys", "actions": [
            {"type": kind, "value": ch} for ch in text for kind in ("keyDown", "keyUp")]})

    def press(self, spec):
        """One key or shortcut as in a template: 'Escape', 'Ctrl+S'."""
        keys = [KEYS.get(k, k.lower()) for k in spec.split("+")]
        self._act({"type": "key", "id": "keys", "actions": [
            *({"type": "keyDown", "value": k} for k in keys),
            *({"type": "keyUp", "value": k} for k in reversed(keys))]})

    def _perform(self, source):
        self.call("WebDriver:PerformActions", {"actions": [source]})

    def _act(self, source):
        self._perform(source)
        self.call("WebDriver:ReleaseActions", {})  # also ends a series of clicks: the next is no double click
