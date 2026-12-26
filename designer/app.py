#!/usr/bin/env python3
"""uikit designer: build a window from a palette, an element tree and a properties panel next to
a live web preview, or edit the template text itself (button "Text").
"Native preview" opens the same draft in the native display program as well.

    python3 designer/app.py                               start page: templates of the current folder
    python3 designer/app.py my-project                    start page: templates of this folder
    python3 designer/app.py my.ui.json                    edit a template (created on first save)
    python3 designer/app.py my.ui.json --state test.json  test data file (default: my.state.json)
    python3 designer/app.py my.ui.json --no-browser       print the address (contains the access token)

Every change in the editor is checked; a draft without errors is shown in the preview at once,
without saving. Events of the preview appear there as messages. Only "Save" writes the template
and its test data, and only "PowerShell" writes a start script, if there is none yet. All of them
lie in the project folder or next to the template named on the command line. "From script" on the
start page makes all three for an existing PowerShell script, which is only read. "Run" starts that
script and shows its output; missing files are written first, after asking. The script ends with
the designer. "Hand over" writes a zip file for a colleague: the window, the uikit library and
start files for Windows, macOS and Linux.
"""
import argparse
import hmac
import json
import logging
import mimetypes
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "python"))

import from_script  # noqa: E402
from from_script import Refused  # noqa: E402
from uikit import App, check  # noqa: E402

log = logging.getLogger("uikit.designer")
WEB_DIR = HERE / "web"
BLANK = HERE / "blank.ui.json"
STARTERS = ("blank", "form", "table")  # <kind>.ui.json and <kind>.state.json in this folder
LIBRARY = HERE.parent / "powershell" / "uikit"
NEW_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,63}")
SKIP = {"node_modules", "vendor", "venv", "__pycache__"}  # and every hidden folder
MAX_DEPTH = 4
MAX_BODY = 5_000_000
SAMPLE_ROWS = 1000
MAX_OUTPUT = 100_000  # characters of a running script that are kept
REGIONS = list(json.loads((HERE.parent / "web" / "regions.js").read_text(encoding="utf-8").rpartition("export default")[2].strip().rstrip(";")))


class Conflict(Exception):
    """A file was changed on disk after the designer read it."""


def stem(template):
    return template.name[:-len(".ui.json")] if template.name.endswith(".ui.json") else template.stem


def start_script(template):
    """The path of the start script of a template and the name in it."""
    words = re.findall(r"[A-Za-z0-9]+", stem(template))
    title = "".join(w[0].upper() + w[1:] for w in words) or "Ui"
    return template.with_name(f"Start-{title}.ps1"), title


def relative(path, folder):
    """The path as seen from the folder; absolute if there is none (another drive on Windows)."""
    try:
        return Path(os.path.relpath(path, folder)).as_posix()
    except ValueError:
        return Path(path).as_posix()


# ---- PowerShell start script ----------------------------------------------------------------

def handlers(doc):
    """What an application has to answer: ("On", event) and, for paged tables, ("Rows", id)."""
    events = set()

    def collect(node):
        for key, value in node.items() if isinstance(node, dict) else enumerate(node):
            if isinstance(value, (dict, list)):
                if key not in ("badges", "data"):  # their keys are values, not properties
                    collect(value)
            elif isinstance(key, str) and key.startswith("on_"):
                events.add(value)
    collect(doc["root"])
    paged = [el["id"] for el, _path, _parent in check.elements(doc["root"]) if el["type"] == "table" and el.get("paged")]
    return [("On", name) for name in sorted(events)] + [("Rows", name) for name in paged]


def functions(wanted):
    """Empty PowerShell functions. Names of a checked template need no quoting."""
    body = {"On": "        param($data, $app)\n        # your code\n",
            "Rows": "        param($offset, $count, $sort)\n        @{ total = 0; rows = @() }   # your rows\n"}
    return "\n\n".join(f"    $app.{kind}('{name}', {{\n{body[kind]}    }})" for kind, name in wanted)


def missing_in(script, wanted):
    """The entries of wanted that a script does not answer; comments do not count."""
    code = re.sub(r"(?s:<#.*?#>)|(?m:^\s*#.*$)", "", script)
    found = {(kind.lower(), name) for kind, name in re.findall(r"""(?i)\.(On|Rows)\(\s*['"]([^'"]+)['"]""", code)}
    return [(kind, name) for kind, name in wanted
            if (kind.lower(), name) not in found and not (kind == "On" and ("on", "*") in found)]


def quoted(text):
    """For a PowerShell string in '...': it also takes the typographic marks for a quote."""
    return re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", text)


# ---- package for a colleague ----------------------------------------------------------------

LIBRARY_LINE = re.compile(rb"""(?mi)^([ \t]*\$library[ \t]*=[ \t]*)('(?:[^'\r\n]|'')*'|"[^"\r\n]*")""")
TARGET_LINE = re.compile(rb"""(?mi)^[ \t]*\$(targetScript|followScript)[ \t]*=[ \t]*'((?:[^'\r\n]|'')*)'""")
INSTALL = "https://learn.microsoft.com/powershell/scripting/install"
WINGET = "winget install --id Microsoft.PowerShell --source winget"

START_CMD = r"""@echo off
rem Starts __NAME__ on Windows: double click
setlocal
chcp 65001 >nul
pushd "%~dp0"
where pwsh >nul 2>nul
if errorlevel 1 (
  echo PowerShell 7.5 or newer is needed. Install it with this command, then start again:
  echo   __WINGET__
  pause
  exit /b 2
)
pwsh -NoProfile -ExecutionPolicy Bypass -File "__SCRIPT__" %*
set "CODE=%errorlevel%"
if not "%CODE%"=="0" pause
popd
exit /b %CODE%
"""

START_SH = """#!/bin/sh
# Starts __NAME__ on macOS and Linux
cd "$(dirname "$0")" || exit 1
if ! command -v pwsh >/dev/null 2>&1; then
  echo "PowerShell 7.5 or newer is needed. How to install it: __INSTALL__" >&2
  exit 2
fi
exec pwsh -NoProfile -File __SCRIPT__ "$@"
"""

README = """__NAME__
========

This window needs PowerShell 7.5 or newer and a web browser. It works offline.

Install PowerShell, if it is missing:
  Windows:       __WINGET__
  macOS, Linux:  __INSTALL__

Start (unpack the zip file first):
  Windows:  double click Start.cmd
  macOS:    double click Start.command. If macOS blocks it, open the Terminal in this
            folder and enter:  sh Start.command
  Linux:    open a terminal in this folder and enter:  sh start.sh

The window opens in the browser. End it with Ctrl+C in the console window.
A log file is written to this folder.

app/    the window: template, start script and data
uikit/  the library that shows it, with the licence texts of the parts it uses
"""


def fill(text, **parts):
    return re.sub(r"__([A-Z]+)__", lambda m: parts[m[1]], text)


def library_files():
    """What a start script needs of uikit: {path below the uikit folder: file}."""
    root = LIBRARY.parents[1]
    found = {}
    for folder in (LIBRARY, root / "web", root / "schema", root / "themes"):
        for path in sorted(folder.rglob("*")):
            rel = path.relative_to(root)
            if path.is_file() and not any(part.startswith((".", "__")) for part in rel.parts):
                found[rel.as_posix()] = path
    return found


class Preview(App):
    """The application in the preview: its page also gets pick.js, so that a click can select."""

    def _index(self, page):
        script = b'  <script type="module" src="/designer-pick.js"></script>\n</head>'
        return super()._index(page).replace(b"</head>", script, 1)


class Designer:
    def __init__(self, target, state=None, theme=None):
        """target: a template file, or a project folder; then the page starts with its templates."""
        target = Path(target).resolve()
        self.folder = target if target.is_dir() else None
        self.template_path = self.state_path = None
        self.token = secrets.token_urlsafe(32)
        self.schema = check.load_schema("template.schema.json")
        self._lock = threading.Lock()
        self._run_lock = threading.RLock()  # starting and ending the script; taken before _lock
        self._process = self._reader = None
        self._output = ""
        # The preview starts on a blank template, so that the designer also opens files that
        # are missing or broken; the real draft follows with the first draft() call.
        self.preview = Preview(BLANK, theme=theme, token=True)
        if not self.folder:
            self._use(target, state)

        @self.preview.route("/designer-pick.js", public=True)  # a script tag sends no token
        def pick(_request):
            script = (WEB_DIR / "pick.js").read_text(encoding="utf-8")
            return 200, script.replace("__DESIGNER_ORIGIN__", self.url.rstrip("/")), {"Content-Type": "text/javascript"}

        @self.preview.on("*")
        def show_event(name, data):
            self.preview.notify(f"event {name} {json.dumps(data, ensure_ascii=False)}", timeout=3)

    # ---- files ------------------------------------------------------------------------

    def _use(self, template, state=None, kind="blank"):
        """Work on this template from now on; kind: the starter if the file does not exist."""
        self.template_path = template
        self.state_path = Path(state).resolve() if state else template.with_name(stem(template) + ".state.json")
        self._kind = kind
        self._mtime = {}
        self._state_text = None
        self.preview.template_path = template  # language files relative to the real file

    @property
    def name(self):
        return self.template_path.relative_to(self.folder).as_posix() if self.folder else self.template_path.name

    def _same(self, name):
        """A page that still shows another template must not write its text into this one."""
        if name is not None and (self.template_path is None or name != self.name):
            raise Refused("another template was opened in this designer meanwhile; copy what you need and reload the page")

    def files(self, ending=".ui.json"):
        """The templates of the project folder (or its scripts, ".ps1"), as paths below it."""
        if not self.folder:
            raise Refused("the designer was started for one file, not for a folder")
        found = []
        # shortcut: looks MAX_DEPTH folders deep, so that a start in the home folder stays quick;
        # make it an option if a project nests deeper
        for folder, dirs, names in os.walk(self.folder):
            deep = len(Path(folder).relative_to(self.folder).parts) >= MAX_DEPTH
            dirs[:] = [] if deep else [d for d in dirs if not d.startswith(".") and d not in SKIP]
            found += [path for name in names if name.endswith(ending) for path in [Path(folder, name)]
                      if self.folder in path.resolve().parents]  # no link that leads out of the folder
        return sorted((p.relative_to(self.folder).as_posix() for p in found), key=str.lower)

    def open(self, name, kind=None):
        """Open a template of the project folder, or with kind a new one made from a starter."""
        files = self.files()
        if kind is None:
            if name not in files:
                raise Refused(f"{name} is not a template of this folder")
        else:
            if kind not in STARTERS:
                raise ValueError(f"unknown starter {kind!r}")
            name = self._new_name(name)
            if (self.folder / name).exists():
                raise Refused(f"{name} exists already; open it in the list")
        self._switch(self.folder / name, kind or "blank")

    @staticmethod
    def _new_name(name):
        name = name.strip().removesuffix(".ui.json")
        if not NEW_NAME.fullmatch(name):
            raise Refused("The name needs 1 to 64 letters (a-z), digits, spaces, - or _, with a letter or digit first")
        return name + ".ui.json"

    def _own_script(self, name):
        if name not in self.files(".ps1"):
            raise Refused(f"{name} is not a script of this folder")
        return self.folder / name

    def read_script(self, name):
        """What "From script" can make of a script: {name, sets, prompts}; only reads it."""
        script = self._own_script(name)
        info = from_script.summary(from_script.read(script))
        return {"name": re.sub(r"[^A-Za-z0-9 _-]+", "-", script.stem).strip(" _-")[:64], **info}

    def from_script(self, script, name, chosen="", force=False, follow="", follow_set=""):
        """Write template, state and start script for a script of the project folder and open them.
        follow: a second script of the folder, which the form runs once per ticked row of the result."""
        template = self.folder / self._new_name(name)
        start, title = start_script(template)
        state = template.with_name(stem(template) + ".state.json")
        found = []
        for file, wanted in ((script, chosen), *(((follow, follow_set),) if follow else ())):
            path = self._own_script(file)
            if start.exists() and start.samefile(path):
                raise Refused(f"the start script would be called {start.name} like your script; choose another name")
            info = from_script.read(path)
            if wanted not in (info["sets"] or [""]):
                raise Refused(f"{path.name} has no parameter set {wanted!r}")
            found.append((info, wanted, relative(path, self.folder)))
        script, (info, _set, seen) = self.folder / script, found[0]
        doc, data, code = from_script.build(info, chosen, stem(template), seen, quoted, *found[1:])
        problems = check.check_template(doc, self.folder, self.schema, "web", data)
        if problems:
            raise Refused(f"no form can be made for {script.name}: {problems[0]}")
        exist = [p.name for p in (template, state, start) if p.exists()]
        if exist and not force:
            raise Conflict(f"{', '.join(exist)} exists already")
        texts = {state: json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                 start: self._start_text(template, state, code),
                 template: json.dumps({"$schema": relative(check.SCHEMA_DIR / "template.schema.json", self.folder), **doc},
                                      indent=2, ensure_ascii=False) + "\n"}
        for path, text in texts.items():
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_bytes(text.encode("utf-8"))
            os.replace(tmp, path)
        log.info("made %s, %s and %s from %s", *(p.name for p in texts), script)
        self._switch(template)

    @staticmethod
    def _start_text(template, state, code):
        parts = {"NAME": start_script(template)[1], "TEMPLATE": quoted(template.name),
                 "STATE": quoted(relative(state, template.parent)),
                 "LIBRARY": quoted(relative(LIBRARY, template.parent)), "FUNCTIONS": code}
        return fill((HERE / "start-script.ps1").read_text(encoding="utf-8"), **parts)

    def _switch(self, template, kind="blank"):
        with self._run_lock, self._lock:
            self._end()
            self._output, self._process = "", None
            self._use(template, kind=kind)
            # nothing of the template before may stay visible
            self.preview.lang = None
            self.preview.state = {}
            self.preview._rows.clear()
            self.preview.load(json.loads(BLANK.read_text(encoding="utf-8")))

    def _read(self, path, default):
        try:
            text = path.read_text(encoding="utf-8")
            self._mtime[path] = path.stat().st_mtime_ns
            return text
        except FileNotFoundError:
            self._mtime[path] = None
            return default

    def _write(self, path, text, force):
        try:
            now = path.stat().st_mtime_ns
        except FileNotFoundError:
            now = None
        if now != self._mtime.get(path) and not force:
            raise Conflict(f"{path.name} was changed on disk since the designer read it")
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
        os.replace(tmp, path)  # atomic: a crash never leaves a half-written file
        self._mtime[path] = path.stat().st_mtime_ns

    def _starter(self):
        doc = json.loads((HERE / f"{self._kind}.ui.json").read_text(encoding="utf-8"))
        schema = relative(check.SCHEMA_DIR / "template.schema.json", self.template_path.parent)
        return json.dumps({"$schema": schema, **doc}, indent=2) + "\n"

    # ---- operations called by the page --------------------------------------------------

    def doc(self):
        """Everything the page needs to start; {} while no template is open: the start page."""
        with self._lock:
            if self.template_path is None:
                return {}
            template = self._read(self.template_path, None)
            new = template is None
            return {
                "name": self.name,
                "folder": self.folder and str(self.folder),
                "new": new,
                "state_name": self.state_path.name,
                "template": self._starter() if new else template,
                "state": self._read(self.state_path, (HERE / f"{self._kind}.state.json").read_text(encoding="utf-8") if new else "{}\n"),
                "schema": self.schema,
                "rules": {"in_repeat": sorted(check.IN_REPEAT), "window_only": sorted(check.WINDOW_ONLY)},
                "preview": f"{self.preview.url}#token={self.preview.token}",
                "mode": self.preview.mode,
                "region": self.preview.region or "",
                "regions": REGIONS,
            }

    def draft(self, template_text, state_text, name=None):
        """Check a draft; if it has no errors, show it in the preview.
        name: the template the page shows; raises Refused if it is not the open one any more.
        Returns {"problems": [{file, path, message, level}], "langs": [...], "shown": bool}."""
        self._same(name)
        problems = []

        def add(file, level, text):
            path, sep, message = text.partition(": ")
            problems.append({"file": file, "level": level, "path": path if sep else "", "message": message if sep else text})

        doc = state = None
        try:
            doc = json.loads(template_text)
        except ValueError as e:
            add("template", "error", f"not valid JSON: {e}")
        try:
            state = json.loads(state_text) if state_text.strip() else {}
            if not isinstance(state, dict):
                state = None
                add("state", "error", "test data must be a JSON object")
        except ValueError as e:
            add("state", "error", f"not valid JSON: {e}")
        if doc is None:
            return {"problems": problems, "langs": [], "shown": False}

        found = check.check_template(doc, self.template_path.parent, self.schema, "web", state)
        for text in found:
            # a binding without test data is no reason to hide the preview
            add("template", "warning" if text.startswith(("state:", "warning:")) else "error", text.removeprefix("warning: "))
        errors = [p for p in problems if p["level"] == "error"]
        if not any(p["file"] == "template" for p in errors):
            web_only = check.web_only_types(self.schema)
            for el, path, _parent in check.elements(doc["root"]):
                if el["type"] in web_only:
                    add("template", "info", f"{path}: {el['type']} is web only; the native renderer refuses this template")
        shown = False
        if not errors:
            with self._lock:
                self._same(name)
                if state_text != self._state_text:  # keep what was typed in the preview otherwise
                    self.preview.state = state
                    self._state_text = state_text
                for el, _path, _parent in check.elements(doc["root"]):
                    if el["type"] == "table" and el.get("paged"):
                        self.preview._rows[el["id"]] = self._sample_rows(el)
                try:
                    self.preview.load(doc)
                    shown = True
                except (ValueError, OSError) as e:
                    add("template", "error", str(e))
        langs = sorted(doc.get("i18n", {})) if isinstance(doc, dict) and isinstance(doc.get("i18n"), dict) else []
        return {"problems": problems, "langs": langs, "shown": shown}

    @staticmethod
    def _sample_rows(table):
        keys = [c["key"] for c in table["columns"]]
        row_key = table.get("row_key", "id")

        def provider(offset, count, sort):
            numbers = range(offset, min(offset + count, SAMPLE_ROWS))
            if sort and sort.get("dir") == "desc":
                numbers = [SAMPLE_ROWS - 1 - n for n in numbers]
            return SAMPLE_ROWS, [{**{k: f"{k} {n + 1}" for k in keys}, row_key: n + 1} for n in numbers]
        return provider

    def script(self, name=None, create=False):
        """The PowerShell start script next to the template: {script, path, created, missing, code},
        or None if there is none. create: write it if there is none; an existing one stays as it is."""
        with self._lock:
            self._same(name)
            path, _title = start_script(self.template_path)
            if not create and not path.exists():
                return None
            try:
                doc = json.loads(self.template_path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                raise Refused("Save the template first; the start script belongs to the saved file") from None
            except ValueError as e:
                raise Refused(f"the saved template is not valid JSON: {e}") from None
            errors = [p for p in check.check_template(doc, self.template_path.parent, self.schema)
                      if not p.startswith(("state:", "warning:"))]
            if errors:
                raise Refused(f"the saved template has errors: {errors[0]}")
            wanted = handlers(doc)
            created = not path.exists()
            if created:
                text = self._start_text(self.template_path, self.state_path,
                                        functions(wanted) or "    # The template has no events yet.")
                with path.open("x", encoding="utf-8", newline="\n") as f:  # x: never overwrites
                    f.write(text)
                log.info("created %s", path)
            missing = missing_in(path.read_text(encoding="utf-8", errors="replace"), wanted)
            return {"script": path.name, "path": str(path), "created": created,
                    "missing": [n for _kind, n in missing], "code": functions(missing)}

    def package(self, name=None, write=False, force=False):
        """The zip file for a colleague: what goes in, and with write also the file itself.
        {zip, path, exists, files: [{name, size}], library: {count, size}, missing}"""
        info = self.script(name)
        if info is None:
            raise Refused('There is no start script yet; write it with "PowerShell" first')
        with self._lock:
            self._same(name)
            script, title = start_script(self.template_path)
            folder = self.template_path.parent
            texts = json.loads(self.template_path.read_text(encoding="utf-8")).get("i18n", {}).values()
            absolute = [t for t in texts if Path(t).is_absolute()]
            if absolute:
                raise Refused(f"the language file {absolute[0]} has a full path, which no other computer has; "
                              "name it relative to the template")
            own = [self.template_path, script, *(Path(os.path.normpath(folder / t)) for t in texts)]
            if self.state_path.exists():
                own.append(self.state_path)
            for variable, line in TARGET_LINE.findall(script.read_bytes()):  # made "From script": the scripts it runs
                runs = re.sub("(['\u2018\u2019\u201a\u201b])\\1", r"\1", line.decode("utf-8", "replace"))
                path = Path(os.path.normpath(folder / runs))
                if Path(runs).is_absolute() or not path.is_file():
                    raise Refused(f"${variable.decode()} in {script.name} has to name an existing script, relative to the start script; "
                                  f"it says {runs!r}")
                own.append(path)
            try:
                base = os.path.commonpath([p.parent for p in own])  # "../lang/de.json" has to work in the package too
            except ValueError:
                raise Refused("the template and its files lie on different drives") from None
            files = {p.relative_to(base).as_posix(): p.read_bytes() for p in own}
            start = script.relative_to(base).as_posix()
            # only the copy gets the path to the library in the package
            files[start], count = LIBRARY_LINE.subn(
                lambda m: m[1] + b"'" + b"../" * (start.count("/") + 1) + b"uikit/powershell/uikit'", files[start])
            if count != 1:
                raise Refused(f"{script.name} has no single line $library = '...' with the path to the uikit library; "
                              "the package needs it to put its own path there")
            library = {rel: path.read_bytes() for rel, path in library_files().items()}
            target = (self.folder or folder) / f"{title}.zip"
            if write:
                if target.exists() and not force:
                    raise Conflict(f"{target.name} exists already")
                parts = {"NAME": title, "WINGET": WINGET, "INSTALL": INSTALL}
                shell = fill(START_SH, SCRIPT=shlex.quote(f"app/{start}"), **parts)
                command = fill(START_CMD, SCRIPT=f"app/{start}".replace("/", "\\").replace("%", "%%"), **parts)
                content = {"README.txt": fill(README, **parts), "Start.cmd": command.replace("\n", "\r\n"),
                           "Start.command": shell, "start.sh": shell,
                           **{f"app/{rel}": data for rel, data in files.items()},
                           **{f"uikit/{rel}": data for rel, data in library.items()}}
                tmp = target.with_name(target.name + ".tmp")
                with zipfile.ZipFile(tmp, "w") as package:
                    for rel, data in content.items():
                        entry = zipfile.ZipInfo(f"{title}/{rel}", time.localtime()[:6])
                        entry.compress_type = zipfile.ZIP_DEFLATED
                        entry.create_system = 3  # Unix, also when written on Windows: carries the right to execute
                        entry.external_attr = (0o100755 if data is shell else 0o100644) << 16
                        package.writestr(entry, data)
                os.replace(tmp, target)
                log.info("wrote %s", target)
            return {"zip": target.name, "path": str(target), "exists": target.exists(), "missing": info["missing"],
                    "files": [{"name": rel, "size": len(data)} for rel, data in files.items()],
                    "library": {"count": len(library), "size": sum(map(len, library.values()))}}

    def run(self, name=None):
        """Start the start script (written if missing) unless it runs already; returns output()."""
        with self._run_lock:
            self._same(name)
            if self._process is None or self._process.poll() is not None:
                pwsh = shutil.which("pwsh")
                if not pwsh:
                    raise Refused("PowerShell 7 (pwsh) was not found; how to install it: https://aka.ms/powershell")
                path = self.script(name, create=True)["path"]
                self._output = ""
                # stderr goes into the same pipe: errors stand where they happened
                # shortcut: read as UTF-8, on Windows umlauts of the output can be wrong; set
                # [Console]::OutputEncoding in the start script if that matters
                self._process = subprocess.Popen(
                    [pwsh, "-NoProfile", "-File", path], cwd=self.template_path.parent,
                    env={**os.environ, "NO_COLOR": "1"}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
                self._reader = threading.Thread(target=self._collect, args=(self._process,), daemon=True)
                self._reader.start()
                log.info("started %s", path)
            return self.output(name)

    def _collect(self, process):
        with process.stdout:
            for line in process.stdout:  # not logged: it can hold the address with the token
                if process is self._process:
                    self._output = (self._output + line)[-MAX_OUTPUT:]

    def output(self, name=None):
        """{script, exists, running, code, output} of the start script; code: how it ended."""
        with self._run_lock:
            self._same(name)
            path, _title = start_script(self.template_path)
            code = self._process.poll() if self._process else None
            if code is not None:
                self._reader.join(1)  # the last lines; a browser it opened may keep the pipe open
            return {"script": path.name, "exists": path.exists(), "running": bool(self._process) and code is None,
                    "code": code, "output": self._output}

    def stop(self, name=None):
        with self._run_lock:
            self._same(name)
            self._end()
            return self.output(name)

    def _end(self):
        if self._process is None or self._process.poll() is not None:
            return
        self._process.terminate()
        try:
            self._process.wait(5)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()

    def save(self, template_text, state_text, force=False, name=None):
        """Write both files (the test data file only if it exists or has content)."""
        with self._lock:
            self._same(name)
            self._write(self.template_path, template_text, force)
            if self.state_path.exists() or state_text.strip() not in ("", "{}"):
                self._write(self.state_path, state_text, force)
        log.info("saved %s", self.template_path)

    def native(self):
        """Open the draft shown in the preview in the native display program as well.
        Raises ValueError with the reason if that cannot work."""
        web_only = check.web_only_types(self.schema)
        found = sorted({el["type"] for el, _path, _parent in check.elements(self.preview.template["root"])
                        if el["type"] in web_only})
        if found:
            raise ValueError(f"the native renderer refuses this template: web-only elements {', '.join(found)}")
        try:
            self.preview.open_native()
        except (RuntimeError, OSError) as e:
            raise ValueError(str(e)) from e

    def view(self, lang=None, mode=None, region=None):
        if mode:
            self.preview.set_mode(mode)
        if region is not None:  # "": the one of the browser
            self.preview.set_region(region)
        if lang:
            self.preview.set_lang(lang)
        elif lang == "":  # "Default": the language the browser or the template asks for
            self.preview.lang = None
            self.preview._reinit()

    # ---- server -----------------------------------------------------------------------

    def start(self, host="127.0.0.1", port=0):
        designer = self
        self.preview.start()

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                log.debug("http %s", fmt % args)

            def reply(self, status, body, content_type="application/json"):
                if not isinstance(body, bytes):
                    body = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-cache")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
                self.end_headers()
                self.wfile.write(body)

            def allowed(self):
                """API calls need the token; a page from another site is refused."""
                origin = self.headers.get("Origin")
                if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                    log.warning("request refused: origin %s does not match host %s", origin, self.headers.get("Host"))
                    self.reply(403, {"error": "foreign origin"})
                    return False
                if not hmac.compare_digest(self.headers.get("X-Uikit-Token", ""), designer.token):
                    self.reply(403, {"error": "access token missing or wrong"})
                    return False
                return True

            def do_GET(self):
                path = urlsplit(self.path).path
                if path == "/api/doc":
                    return self.allowed() and self.reply(200, designer.doc())
                if path == "/api/files":
                    if not self.allowed():
                        return
                    try:
                        return self.reply(200, {"folder": str(designer.folder), "files": designer.files(),
                                                "scripts": designer.files(".ps1")})
                    except Refused as e:
                        return self.reply(400, {"error": str(e)})
                if path.endswith("/template.schema.json"):
                    # the editor asks for the schema under whatever path "$schema" points to
                    return self.reply(200, designer.schema)
                rel = "index.html" if path == "/" else path.lstrip("/")
                file = (WEB_DIR / rel).resolve()
                if WEB_DIR.resolve() not in file.parents or not file.is_file():
                    return self.reply(404, {"error": "not found"})
                self.reply(200, file.read_bytes(), mimetypes.guess_type(file.name)[0] or "application/octet-stream")

            def do_POST(self):
                if not self.allowed():
                    return
                try:
                    length = int(self.headers.get("Content-Length", ""))
                    if not 0 <= length <= MAX_BODY:
                        return self.reply(413, {"error": "request too large"})
                    body = json.loads(self.rfile.read(length))
                    path = urlsplit(self.path).path
                    if path in ("/api/draft", "/api/save"):
                        name, template, state = body["name"], body["template"], body["state"]
                        if not all(isinstance(text, str) for text in (name, template, state)):
                            raise ValueError("name, template and state must be strings")
                        if path == "/api/draft":
                            return self.reply(200, designer.draft(template, state, name))
                        designer.save(template, state, body.get("force") is True, name)
                        result = designer.draft(template, state, name)
                        try:
                            result["script"] = designer.script(name)
                        except Refused:  # saved with errors: the list of problems says so
                            result["script"] = None
                        return self.reply(200, result)
                    if path in ("/api/open", "/api/script"):
                        name, kind = body["name"], body.get("kind")
                        if not isinstance(name, str) or not isinstance(kind, (str, type(None))):
                            raise ValueError("name and kind must be strings")
                        if path == "/api/script":
                            return self.reply(200, designer.script(name, create=True))
                        designer.open(name, kind)
                        return self.reply(200, {})
                    if path in ("/api/read-script", "/api/from-script"):
                        texts = [body["script"], *((body["name"], body["set"]) if path == "/api/from-script" else ())]
                        follow = [body.get("follow", ""), body.get("follow_set", "")]
                        if not all(isinstance(text, str) for text in texts + follow):
                            raise ValueError("script, name, set, follow and follow_set must be strings")
                        if path == "/api/read-script":
                            return self.reply(200, designer.read_script(*texts))
                        designer.from_script(*texts, body.get("force") is True, *follow)
                        return self.reply(200, {})
                    if path in ("/api/run","/api/output", "/api/stop"):
                        if not isinstance(body["name"], str):
                            raise ValueError("name must be a string")
                        return self.reply(200, getattr(designer, path[len("/api/"):])(body["name"]))
                    if path == "/api/package":
                        if not isinstance(body["name"], str):
                            raise ValueError("name must be a string")
                        return self.reply(200, designer.package(body["name"], body.get("write") is True, body.get("force") is True))
                    if path == "/api/view":
                        designer.view(body.get("lang"), body.get("mode"), body.get("region"))
                        return self.reply(200, {})
                    if path == "/api/native":
                        try:
                            designer.native()
                        except ValueError as e:  # a reason for the user, not a bad request
                            return self.reply(409, {"error": str(e)})
                        return self.reply(200, {})
                    self.reply(404, {"error": "not found"})
                except Conflict as e:
                    self.reply(409, {"error": str(e)})
                except Refused as e:
                    self.reply(400, {"error": str(e)})
                except (ValueError, KeyError, TypeError) as e:
                    self.reply(400, {"error": f"bad request: {e}"})
                except OSError as e:
                    log.exception("request %s failed", self.path)
                    self.reply(500, {"error": f"{type(e).__name__}: {e}"})

        mimetypes.add_type("text/javascript", ".js")
        self._server = ThreadingHTTPServer((host, port), Handler)
        self._server.daemon_threads = True
        self.url = f"http://{host}:{self._server.server_address[1]}/"
        self.preview.frame_ancestors = self.url.rstrip("/")
        threading.Thread(target=self._server.serve_forever, daemon=True, name="designer-server").start()
        log.info("designer on %s, preview on %s", self.url, self.preview.url)
        return self.url

    def close(self):
        with self._run_lock:
            self._end()
        self.preview.close()
        self._server.shutdown()
        self._server.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("target", type=Path, nargs="?", metavar="TEMPLATE|FOLDER",
                        help="template file (*.ui.json), created on first save if missing, or a project folder "
                             "for the start page (default: the current folder)")
    parser.add_argument("--state", type=Path, help="test data file (default: <name>.state.json next to the template)")
    parser.add_argument("--theme", type=Path, help="theme file (default: the framework's default theme)")
    parser.add_argument("--port", type=int, default=0, help="port of the designer (default: a free one)")
    parser.add_argument("--no-browser", action="store_true", help="print the address instead of opening the browser")
    parser.add_argument("--verbose", action="store_true", help="debug log")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    target = args.target or Path.cwd()
    if not args.target and target.resolve() == HERE:  # double click on designer.cmd: nobody's project is in here
        try:
            target = Path(input("Project folder: ").strip().strip('"'))
        except EOFError:
            parser.error("name a template or a project folder")
        if not target.is_dir():
            parser.error(f"folder {target} does not exist")
    if not target.is_dir():
        if not target.parent.is_dir():
            parser.error(f"folder {target.parent} does not exist")
        if not target.name.endswith(".json"):
            parser.error(f"{target} is neither a folder nor a template (*.ui.json)")
    elif args.state:
        parser.error("--state needs a template file, not a folder")
    try:
        designer = Designer(target, args.state, args.theme)
    except (ValueError, OSError) as e:
        parser.error(str(e))
    full = designer.start(port=args.port) + f"#token={designer.token}"
    if args.no_browser or not webbrowser.open(full):
        print(f"Open in the browser: {full}", flush=True)  # not via logging: contains the token
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        designer.close()


if __name__ == "__main__":
    main()
