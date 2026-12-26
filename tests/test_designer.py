"""Self-test of the designer server:  python3 -m unittest tests.test_designer"""
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
import zipfile
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "designer"))
sys.path.insert(0, str(ROOT / "python"))

import app as designer_app  # noqa: E402
from test_app import Client  # noqa: E402
from uikit import App  # noqa: E402

GOOD = json.dumps({"uikit": 1, "root": {"type": "window", "title": "T", "children": [
    {"type": "input", "label": "Name", "value": "{form.name}"},
    {"type": "tree", "nodes": "{nodes}"},
    {"type": "table", "id": "log", "paged": True, "columns": [{"key": "msg", "title": "Message"}]},
]}})
STATE = json.dumps({"form": {"name": "x"}, "nodes": []})


class DesignerTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = self.dir / "my.ui.json"
        self.d = designer_app.Designer(self.path)
        self.d.start()
        self.addCleanup(self.d.close)
        self.port = int(self.d.url.rsplit(":", 1)[1].strip("/"))

    def request(self, method, path, body=None, token=True, origin=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"X-Uikit-Token": self.d.token} if token else {}
        if origin:
            headers["Origin"] = origin
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def test_missing_file_starts_with_a_valid_starter(self):
        doc = self.d.doc()
        self.assertEqual((doc["name"], doc["state_name"]), ("my.ui.json", "my.state.json"))
        self.assertIn("template.schema.json", json.loads(doc["template"])["$schema"])
        result = self.d.draft(doc["template"], doc["state"])
        self.assertEqual((result["problems"], result["shown"]), ([], True))
        self.assertFalse(self.path.exists())  # nothing is written without Save

    def test_good_draft_is_shown_with_notes_for_web_only(self):
        result = self.d.draft(GOOD, STATE)
        self.assertTrue(result["shown"])
        self.assertEqual([(p["level"], p["path"]) for p in result["problems"]],
                         [("warning", "root.children[1]"), ("warning", "root.children[2]"), ("info", "root.children[1]")])
        self.assertIn("no label", result["problems"][0]["message"])
        self.assertIn("web only", result["problems"][2]["message"])
        self.assertEqual(self.d.preview.template["root"]["title"], "T")
        self.assertEqual(self.d.preview.state["form"]["name"], "x")
        total, rows = self.d.preview._rows["log"](0, 2, None)
        self.assertEqual((total, rows), (1000, [{"msg": "msg 1", "id": 1}, {"msg": "msg 2", "id": 2}]))

    def test_broken_draft_keeps_the_last_good_preview(self):
        self.d.draft(GOOD, STATE)
        for text in ("{ not json", json.dumps({"uikit": 1, "root": {"type": "window", "children": [{"type": "nope"}]}})):
            result = self.d.draft(text, STATE)
            self.assertFalse(result["shown"])
            self.assertEqual(result["problems"][0]["level"], "error")
            self.assertEqual(self.d.preview.template["root"]["title"], "T")
        result = self.d.draft(GOOD, "[1]")
        self.assertEqual((result["shown"], result["problems"][0]["file"]), (False, "state"))

    def test_missing_test_data_is_only_a_warning(self):
        result = self.d.draft(GOOD, "{}")
        self.assertTrue(result["shown"])
        self.assertIn(("warning", "state"), [(p["level"], p["path"]) for p in result["problems"]])

    def test_values_typed_in_the_preview_survive_template_edits(self):
        self.d.draft(GOOD, STATE)
        self.d.preview.set("form.name", "typed")
        self.d.draft(GOOD.replace('"T"', '"T2"'), STATE)
        self.assertEqual(self.d.preview.get("form.name"), "typed")
        self.d.draft(GOOD, STATE.replace('"x"', '"y"'))
        self.assertEqual(self.d.preview.get("form.name"), "y")

    def test_save_writes_and_notices_changes_on_disk(self):
        doc = self.d.doc()
        self.d.save(GOOD, "{}")
        self.assertEqual(self.path.read_text(encoding="utf-8"), GOOD + "\n")
        self.assertFalse((self.dir / "my.state.json").exists())  # empty test data creates no file
        self.d.save(GOOD, STATE)
        self.assertEqual(json.loads((self.dir / "my.state.json").read_text(encoding="utf-8")), json.loads(STATE))
        self.path.write_text(doc["template"], encoding="utf-8")
        import os
        os.utime(self.path, ns=(1, 1))  # someone else changed the file
        with self.assertRaises(designer_app.Conflict):
            self.d.save(GOOD, STATE)
        self.assertEqual(self.path.read_text(encoding="utf-8"), doc["template"])
        self.d.save(GOOD, STATE, force=True)
        self.assertEqual(self.path.read_text(encoding="utf-8"), GOOD + "\n")
        self.assertEqual(list(self.dir.glob("*.tmp")), [])

    def test_http_needs_token_and_own_origin(self):
        self.assertEqual(self.request("GET", "/api/doc", token=False)[0], 403)
        self.assertEqual(self.request("POST", "/api/save", {"name": "my.ui.json", "template": "x", "state": ""}, token=False)[0], 403)
        self.assertEqual(self.request("POST", "/api/draft", {"name": "my.ui.json", "template": GOOD, "state": STATE},
                                      origin="http://evil.example")[0], 403)
        self.assertFalse(self.path.exists())
        status, data = self.request("GET", "/api/doc")
        self.assertEqual((status, json.loads(data)["name"]), (200, "my.ui.json"))
        self.assertIn("#token=", json.loads(data)["preview"])

    def test_http_draft_save_view_and_bad_requests(self):
        status, data = self.request("POST", "/api/draft", {"name": "my.ui.json", "template": GOOD, "state": STATE})
        self.assertEqual((status, json.loads(data)["shown"]), (200, True))
        status, data = self.request("POST", "/api/save", {"name": "my.ui.json", "template": GOOD, "state": STATE})
        self.assertEqual(status, 200)
        self.assertTrue(self.path.exists())
        self.assertEqual(self.request("POST", "/api/view", {"mode": "dark"})[0], 200)
        self.assertEqual(self.d.preview.mode, "dark")
        self.assertEqual(self.request("POST", "/api/view", {"mode": "pink"})[0], 400)
        self.assertEqual(self.request("POST", "/api/view", {"lang": "xx"})[0], 400)
        self.d.preview.lang = "de"
        self.assertEqual(self.request("POST", "/api/view", {"lang": ""})[0], 200)
        self.assertIsNone(self.d.preview.lang)  # back to the default
        self.assertEqual(self.request("POST", "/api/draft", {"name": "my.ui.json", "template": 5, "state": ""})[0], 400)
        status, data = self.request("POST", "/api/native", {})  # GOOD holds a tree, which is web only
        self.assertEqual((status, "tree" in json.loads(data)["error"]), (409, True))
        self.assertEqual(self.request("POST", "/api/nope", {})[0], 404)

    def test_static_files_schema_and_no_traversal(self):
        for path in ("/", "/designer.js", "/locate.js", "/edit.js", "/build.js", "/panel.js", "/start.js",
                     "/vendor/monaco/vs/loader.js",
                     "/vendor/monaco/vs/editor/editor.main.js", "/schema/template.schema.json"):
            self.assertEqual(self.request("GET", path, token=False)[0], 200, path)
        for path in ("/../app.py", "/%2e%2e/app.py", "/../blank.ui.json", "/nope.js"):
            self.assertEqual(self.request("GET", path, token=False)[0], 404, path)

    def test_no_page_can_frame_the_editor(self):
        with urllib.request.urlopen(self.d.url, timeout=5) as resp:
            self.assertEqual(resp.headers["Content-Security-Policy"], "frame-ancestors 'none'")

    def test_only_the_preview_gets_the_selection_script(self):
        def get(url):
            with urllib.request.urlopen(url, timeout=5) as resp:
                return resp.read().decode()
        self.assertIn("/designer-pick.js", get(self.d.preview.url))
        self.assertIn(f"const DESIGNER = '{self.d.url.rstrip('/')}'", get(f"{self.d.preview.url}designer-pick.js"))
        normal = App(ROOT / "designer" / "blank.ui.json")
        normal.start()
        self.addCleanup(normal.close)
        self.assertNotIn("designer-pick", get(normal.url))
        self.assertEqual(self.d.doc()["rules"]["window_only"], ["dialog", "menu", "statusbar", "toolbar", "tray"])

    def test_existing_broken_file_can_be_opened(self):
        self.d.close()
        self.path.write_text("{ broken", encoding="utf-8")
        self.d = designer_app.Designer(self.path)
        self.d.start()
        doc = self.d.doc()
        self.assertEqual(doc["template"], "{ broken")
        self.assertFalse(self.d.draft(doc["template"], doc["state"])["shown"])

    # ---- project folder ----

    def in_folder(self):
        self.d.close()
        self.d = designer_app.Designer(self.dir)
        self.d.start()
        self.port = int(self.d.url.rsplit(":", 1)[1].strip("/"))

    def post(self, path, **body):
        status, data = self.request("POST", path, body)
        return status, json.loads(data)

    def test_folder_lists_its_templates_only(self):
        (self.dir / "sub").mkdir()
        for name in ("B.ui.json", "a.ui.json", "a.state.json", "sub/c.ui.json"):
            (self.dir / name).write_text("{}", encoding="utf-8")
        for name in (".git", "node_modules", "1/2/3/4/5"):
            (self.dir / name).mkdir(parents=True)
            (self.dir / name / "x.ui.json").write_text("{}", encoding="utf-8")
        with tempfile.TemporaryDirectory() as other:
            Path(other, "out.ui.json").write_text("{}", encoding="utf-8")
            try:
                (self.dir / "link.ui.json").symlink_to(Path(other, "out.ui.json"))
            except OSError:
                pass  # Windows without the right to create links
            self.in_folder()
            status, data = self.request("GET", "/api/files")
            self.assertEqual((status, json.loads(data)["files"]), (200, ["a.ui.json", "B.ui.json", "sub/c.ui.json"]))
            for name in ("link.ui.json", "../x.ui.json", str(self.dir / "a.ui.json"), "a.state.json", ".git/x.ui.json"):
                self.assertEqual(self.post("/api/open", name=name)[0], 400, name)
        self.assertEqual(self.request("GET", "/api/files", token=False)[0], 403)
        self.assertEqual(json.loads(self.request("GET", "/api/doc")[1]), {})  # nothing open yet
        self.assertEqual(self.post("/api/draft", name="a.ui.json", template=GOOD, state="")[0], 400)
        self.assertEqual(self.post("/api/open", name="sub/c.ui.json")[0], 200)
        self.assertEqual((self.d.doc()["name"], self.d.doc()["new"]), ("sub/c.ui.json", False))

    def test_every_starter_is_a_valid_template_for_both_renderers(self):
        self.in_folder()
        for kind in designer_app.STARTERS:
            with self.subTest(kind):
                self.assertEqual(self.post("/api/open", name=f" my {kind} ", kind=kind), (200, {}))
                doc = self.d.doc()
                self.assertEqual((doc["name"], doc["new"]), (f"my {kind}.ui.json", True))
                result = self.d.draft(doc["template"], doc["state"], doc["name"])
                self.assertEqual((result["problems"], result["shown"]), ([], True))
                template = json.loads(doc["template"])
                self.assertEqual(designer_app.check.check_template(
                    template, self.dir, self.d.schema, "native", json.loads(doc["state"])), [])
                self.assertEqual(list(self.dir.iterdir()), [])  # nothing is written without Save

    def test_new_names_are_checked_and_never_replace_a_file(self):
        self.path.write_text(GOOD, encoding="utf-8")
        self.in_folder()
        for name in ("my", "my.ui.json", "", "../up", "a/b", "a\\b", ".x", "C:x", "x" * 65, "a\n"):
            status, data = self.post("/api/open", name=name, kind="blank")
            self.assertEqual(status, 200 if name == "a\n" else 400, (name, data))  # spaces around it are cut off
        self.assertEqual(self.post("/api/open", name="z", kind="nope")[0], 400)
        self.assertEqual(self.path.read_text(encoding="utf-8"), GOOD)

    def test_a_page_with_another_template_cannot_write(self):
        self.path.write_text(GOOD, encoding="utf-8")
        self.in_folder()
        self.post("/api/open", name="my.ui.json")
        self.d.draft(GOOD, STATE)
        self.post("/api/open", name="other", kind="form")
        self.assertEqual(self.d.preview.state, {})  # nothing of the template before stays
        for path in ("/api/save", "/api/draft", "/api/script", "/api/run", "/api/output", "/api/stop", "/api/package"):
            status, data = self.post(path, name="my.ui.json", template="{}", state="{}", force=True)
            self.assertEqual((status, "another template" in data["error"]), (400, True), path)
        self.assertEqual([p.name for p in self.dir.iterdir()], ["my.ui.json"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), GOOD)

    # ---- run ----

    def until_output(self, text):
        for _ in range(300):
            now = self.post("/api/output", name="my.ui.json")[1]
            if text in now["output"]:
                return now
            time.sleep(0.1)
        self.fail(f"{text!r} not in {now}")

    @unittest.skipUnless(shutil.which("pwsh"), "needs PowerShell 7")
    def test_run_shows_output_and_errors_and_ends_with_the_designer(self):
        self.path.write_text(GOOD, encoding="utf-8")
        script = self.dir / "Start-My.ps1"
        script.write_text("Write-Output \"in $((Get-Location).Path)\"\nWrite-Error 'oops'\nWrite-Output 'ready'\nStart-Sleep 60\n",
                          encoding="utf-8")
        with self.assertLogs("uikit.designer") as logged:
            self.assertTrue(self.post("/api/run", name="my.ui.json")[1]["running"])
            now = self.until_output("ready")
        self.assertIn(self.dir.name, now["output"])
        self.assertIn("oops", now["output"])
        self.assertNotIn("\x1b", now["output"])
        self.assertNotIn("ready", "".join(logged.output))  # the output can hold the access token
        first = self.d._process
        self.post("/api/run", name="my.ui.json")
        self.assertIs(self.d._process, first)  # one at a time
        now = self.post("/api/stop", name="my.ui.json")[1]
        self.assertEqual((now["running"], "ready" in now["output"]), (False, True))

        script.write_text("Write-Output 'last words'\nexit 3\n", encoding="utf-8")
        self.post("/api/run", name="my.ui.json")
        self.d._process.wait(30)
        now = self.post("/api/output", name="my.ui.json")[1]
        self.assertEqual((now["running"], now["code"], now["output"].strip()), (False, 3, "last words"))

        script.write_text("Start-Sleep 60\n", encoding="utf-8")
        self.post("/api/run", name="my.ui.json")
        self.d.close()
        self.assertIsNotNone(self.d._process.poll())

    def test_run_needs_powershell_and_a_saved_template(self):
        with mock.patch.object(designer_app.shutil, "which", return_value=None):
            status, data = self.post("/api/run", name="my.ui.json")
        self.assertEqual((status, "aka.ms/powershell" in data["error"]), (400, True))
        with mock.patch.object(designer_app.shutil, "which", return_value="pwsh"):
            status, data = self.post("/api/run", name="my.ui.json")
        self.assertEqual((status, "Save the template first" in data["error"]), (400, True))
        self.assertEqual(self.post("/api/run", name=1)[0], 400)
        self.assertEqual(self.request("POST", "/api/run", {"name": "my.ui.json"}, token=False)[0], 403)
        self.assertEqual(list(self.dir.iterdir()), [])

    # ---- PowerShell start script ----

    EVENTS = json.dumps({"uikit": 1, "root": {"type": "window", "title": "T", "on_close": "app.closed", "children": [
        {"type": "button", "text": "Go", "on_click": "go"},
        {"type": "table", "id": "log", "label": "Log", "paged": True, "on_sort": "log.sort",
         "columns": [{"key": "msg", "title": "Message", "badges": {"on_x": "success"}}]},
    ]}})

    def test_script_is_written_once_and_then_only_compared(self):
        self.assertEqual(self.post("/api/script", name="my.ui.json")[0], 400)  # not saved yet
        self.assertIsNone(self.post("/api/save", name="my.ui.json", template=self.EVENTS, state="{}")[1]["script"])
        status, data = self.post("/api/script", name="my.ui.json")
        self.assertEqual((status, data["script"], data["created"], data["missing"]), (200, "Start-My.ps1", True, []))
        script = self.dir / "Start-My.ps1"
        text = script.read_text(encoding="ascii")
        self.assertNotRegex(text, r"__[A-Z]+__")
        for line in ("$app.On('app.closed', {", "$app.On('go', {", "$app.On('log.sort', {", "$app.Rows('log', {"):
            self.assertEqual(text.count(line), 1, line)
        self.assertNotIn("on_x", text)

        own = text.replace("$app.On('go', {", "# $app.On('go', {").replace("$app.Rows('log'", "$app.rows( \"log\"")
        script.write_text(own, encoding="utf-8")
        data = self.post("/api/script", name="my.ui.json")[1]
        self.assertEqual((data["created"], data["missing"]), (False, ["go"]))  # a comment does not count
        self.assertIn("$app.On('go', {", data["code"])
        self.assertEqual(self.post("/api/save", name="my.ui.json", template=self.EVENTS, state="{}")[1]["script"]["missing"], ["go"])
        script.write_text("$app.On('*', {})", encoding="utf-8")
        self.assertEqual(self.post("/api/script", name="my.ui.json")[1]["missing"], ["log"])
        self.assertEqual(script.read_text(encoding="utf-8"), "$app.On('*', {})")

        self.d.save('{"uikit": 1, "root": {"type": "nope"}}', "{}")
        status, data = self.post("/api/script", name="my.ui.json")
        self.assertEqual((status, "has errors" in data["error"]), (400, True))

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 (pwsh) is not installed")
    def test_the_written_script_starts_and_answers(self):
        self.d.close()
        self.dir = self.dir / "it's \u2019here"  # both marks end a string in PowerShell
        self.dir.mkdir()
        self.in_folder()
        self.post("/api/open", name="it form", kind="form")
        doc = self.d.doc()
        self.post("/api/save", name=doc["name"], template=doc["template"], state=doc["state"])
        script = self.dir / self.post("/api/script", name=doc["name"])[1]["script"]
        self.assertEqual(script.name, "Start-ItForm.ps1")
        text = script.read_text(encoding="utf-8")
        at = text.index("# your code", text.index("$app.On('form.save'"))
        script.write_text(text[:at] + "$app.Close()" + text[at + len("# your code"):], encoding="utf-8")
        proc, c, init = self.started([shutil.which("pwsh"), "-NoProfile", "-File", str(script), "-NoBrowser",
                                      "-LogPath", str(self.dir / "x.log")])
        self.assertEqual(init["state"]["form"], json.loads(doc["state"])["form"])
        c.send({"type": "event", "name": "form.cancel"})  # an empty function: no answer, no error
        c.send({"type": "event", "name": "form.save"})
        self.assertEqual(c.recv()["type"], "close")
        self.assertEqual(proc.wait(timeout=20), 0)

    def started(self, command):
        """Start a window without a browser: (process, connected client, its first message)."""
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        seen = []
        for line in proc.stdout:
            seen.append(line)
            if line.startswith("Open in the browser: "):
                break
        else:
            self.fail("no address: " + "".join(seen))
        url = line.split(": ", 1)[1].strip()
        c = Client(urlsplit(url).port)
        self.addCleanup(c.close)
        return proc, c, c.hello(url.split("#token=")[1])

    # ---- form from a PowerShell script ----

    TARGET = """<#
.SYNOPSIS
Has a parameter of every kind and returns what it was given.
.PARAMETER Name
Text with {form.x} and "quotes".
#>
[CmdletBinding(SupportsShouldProcess, DefaultParameterSetName = 'One')]
param(
    [Parameter(Mandatory)][string]$Name,
    # A comment
    [ValidateRange(1, 10)][int]$Count = 5,
    [datetime]$Day = '2026-01-05',
    [datetime]$Since = (Get-Date),
    [ValidateSet('on', 'off')][string]$Guard,
    [Parameter(Mandatory)][ValidateSet('Low', 'High')][string]$Level,
    [string[]]$Items = @('a', 'b'),
    [securestring]$Secret,
    [pscredential]$Login,
    [bool]$Flag = $true,
    [switch]$Extra,
    [Parameter(ParameterSetName = 'One')][string]$OnlyOne,
    [Parameter(Mandatory, ParameterSetName = 'Two')][hashtable]$Table,
    [scriptblock]$Odd,
    [string]$Path = (Join-Path $HOME 'x.log'),
    [ValidateSet('Manual', 'Automatic')][string]$Modus = 'Manual',
    [switch]$DebugMode
)
if ($Name -eq 'never') { Read-Host 'really?' }
if ($Name -eq 'wait') { Write-Output 'waiting'; Start-Sleep 60 }
Write-Warning 'careful'
$given = @{} + $PSBoundParameters
foreach ($key in @($given.Keys)) { if ($given[$key] -is [switch]) { $given[$key] = [bool]$given[$key] } }
if ($Secret) { $given.Secret = [Net.NetworkCredential]::new('', $Secret).Password }
if ($Login) { $given.Login = $Login.UserName + '/' + $Login.GetNetworkCredential().Password }
foreach ($key in 'Day', 'Since') { if ($given.ContainsKey($key)) { $given[$key] = $given[$key].ToString('yyyy-MM-dd') } }
$given | ConvertTo-Json -Compress
"""

    def target(self, text=None, name="Get It's.ps1"):
        script = self.dir / name
        script.write_text(text or self.TARGET, encoding="utf-8")
        self.in_folder()
        return script

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 (pwsh) is not installed")
    def test_a_script_is_read_and_its_limits_are_named(self):
        script = self.target()
        self.assertEqual(json.loads(self.request("GET", "/api/files")[1])["scripts"], [script.name])
        status, data = self.post("/api/read-script", script=script.name)
        self.assertEqual((status, data["name"], [s["name"] for s in data["sets"]]), (200, "Get It-s", ["One", "Two"]))
        self.assertEqual(data["sets"][0], {"name": "One", "omitted": ["Odd [scriptblock]"], "refused": None})
        self.assertIn("Table is mandatory", data["sets"][1]["refused"])
        self.assertEqual(data["prompts"], ["Read-Host (line 28)"])
        self.assertEqual([p.name for p in self.dir.iterdir()], [script.name])

        for name in ("nope.ps1", "../x.ps1", str(script)):
            self.assertEqual(self.post("/api/read-script", script=name)[0], 400, name)
        for text, reason in (("param([string]$A", "line 1"), ("#Requires -PSEdition Desktop\nparam()", "5.1")):
            script.write_text(text, encoding="utf-8")
            status, data = self.post("/api/read-script", script=script.name)
            self.assertEqual((status, reason in data["error"]), (400, True), data)
        with mock.patch.object(designer_app.shutil, "which", return_value=None):
            status, data = self.post("/api/read-script", script=script.name)
        self.assertEqual((status, "aka.ms/powershell" in data["error"]), (400, True))

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 (pwsh) is not installed")
    def test_a_form_from_a_script_never_replaces_files_unasked(self):
        script = self.target("param([string]$A)", "Start-Tool.ps1")
        status, data = self.post("/api/from-script", script=script.name, name="tool", set="", force=True)
        self.assertEqual((status, "like your script" in data["error"]), (400, True))
        self.assertEqual(self.post("/api/from-script", script=script.name, name="x", set="nope")[0], 400)
        self.assertEqual(self.post("/api/from-script", script=script.name, name="../x", set="")[0], 400)
        self.assertEqual([p.name for p in self.dir.iterdir()], [script.name])
        own = self.dir / "x.state.json"
        own.write_text("mine", encoding="utf-8")
        status, data = self.post("/api/from-script", script=script.name, name="x", set="")
        self.assertEqual((status, own.name in data["error"], own.read_text(encoding="utf-8")), (409, True, "mine"))
        self.assertEqual(self.post("/api/from-script", script=script.name, name="x", set="", force=True), (200, {}))
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["Start-Tool.ps1", "Start-X.ps1", "x.state.json", "x.ui.json"])
        self.assertEqual((self.d.doc()["name"], self.d.doc()["new"]), ("x.ui.json", False))
        self.assertEqual(script.read_text(encoding="utf-8"), "param([string]$A)")

    def until_state(self, client, state, done):
        """Follow the patches of a window until done(state)."""
        while not done(state):
            message = client.recv()
            for op in message.get("ops", []):
                node = state
                *way, last = op["path"].split(".")
                for key in way:
                    node = node[int(key) if isinstance(node, list) else key]
                node[last] = op["value"]
        return state

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 (pwsh) is not installed")
    def test_the_form_runs_the_script_with_the_values_of_its_fields(self):
        script = self.target()
        status, data = self.post("/api/from-script", script=script.name, name="tool", set="One")
        self.assertEqual((status, data), (200, {}))
        doc = self.d.doc()
        result = self.d.draft(doc["template"], doc["state"])
        self.assertEqual((result["problems"], result["shown"]), ([], True))
        form = json.loads(doc["state"])["form"]
        self.assertEqual(form, {"Name": "", "Count": 5, "Day": "2026-01-05", "Since": "", "Guard": "", "Level": "", "Items": "a\nb",
                                "Login": "", "Flag": True, "Extra": False, "OnlyOne": "", "Path": "", "DebugMode": True})
        self.assertIn("Text with { form.x } and", doc["template"])
        self.assertIn("Default: (Join-Path $HOME 'x.log')", doc["template"])
        self.assertEqual(self.post("/api/script", name="tool.ui.json")[1]["missing"], [])

        # from here on the package runs, on its own
        self.assertEqual(self.post("/api/package", name="tool.ui.json", write=True)[0], 200)
        with zipfile.ZipFile(self.dir / "Tool.zip") as z:
            z.extractall(self.dir / "out")
        script.unlink()
        _proc, c, init = self.started([shutil.which("pwsh"), "-NoProfile", "-File", str(self.dir / "out/Tool/app/Start-Tool.ps1"),
                                       "-NoBrowser", "-LogPath", str(self.dir / "x.log")])
        c.sock.settimeout(30)
        state = init["state"]

        def event(name, **data):
            c.send({"type": "event", "name": name, "data": data})

        def change(**values):
            for key, value in values.items():
                c.send({"type": "change", "path": f"form.{key}", "value": value})
                state["form"][key] = value

        def ended():
            self.until_state(c, state, lambda s: s["run"]["running"])
            self.until_state(c, state, lambda s: not s["run"]["running"] and s["result"]["note"])
            return state["run"]

        def command():
            """What the shown command hands to the script; the prompts are answered with the same secrets."""
            event("command.show", secrets=secrets)
            self.until_state(c, state, lambda s: s["ui"]["command"])
            event("command.close")
            self.until_state(c, state, lambda s: not s["ui"]["command"])
            self.assertNotIn("p'w", json.dumps([state["form"], state["ui"]]))  # the script itself prints it into the log
            call = self.dir / "call.ps1"
            call.write_text("""$pw = "p'w ``$x"
function Read-Host { param($Prompt, [switch]$AsSecureString) ConvertTo-SecureString $pw -AsPlainText -Force }
function Get-Credential { param($Message, $UserName) [pscredential]::new($UserName, (ConvertTo-SecureString q -AsPlainText -Force)) }
""".replace("``", "`") + state["ui"]["command_text"], encoding="utf-8")
            done = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-File", str(call)], capture_output=True, encoding="utf-8", timeout=60)
            return json.loads(done.stdout.strip().splitlines()[-1])

        secrets = {"secret_secret": "p'w $x", "secret_login": "q"}
        change(Name="it's \"$HOME\"")
        event("run.start", secrets=secrets)  # no level chosen: refused
        event("command.show", secrets=secrets)
        change(Level="High", Items="one\n\n two\r\n", Login="ada", Path="p", Count=None)
        event("run.start", secrets=secrets)
        run = ended()
        self.assertEqual(run["phase"], "done", run)
        given = json.loads(run["result"])
        self.assertEqual(given, {
            "Name": "it's \"$HOME\"", "Day": "2026-01-05", "Level": "High", "Items": ["one", " two"], "Secret": "p'w $x",
            "Login": "ada/q", "Flag": True, "Path": "p", "Modus": "Automatic", "DebugMode": True, "Confirm": False})
        self.assertIn("WARNING: careful", [row["line"] for row in run["log"]])
        self.assertEqual((state["ui"]["command"], state["ui"]["tab"], state["result"]["note"]), (False, 0, "The script returned no objects."))
        self.assertEqual(command(), given)

        change(DebugMode=False, Flag=False, Extra=True, Since="2026-02-03", Guard="off", Login="", Items="", Count=7)
        for name in ("DebugMode", "Login", "Items"):
            del given[name]
        self.assertEqual(command(), {**given, "Count": 7, "Since": "2026-02-03", "Guard": "off", "Flag": False, "Extra": True})
        event("run.start", secrets=secrets)
        self.until_state(c, state, lambda s: s["ui"]["confirm"])
        event("confirm.no")
        self.until_state(c, state, lambda s: not s["ui"]["confirm"])
        event("run.start", secrets={"secret_secret": "", "secret_login": ""})
        self.until_state(c, state, lambda s: s["ui"]["confirm"])
        event("confirm.yes")
        run = ended()
        self.assertEqual(run["phase"], "done", run)
        self.assertEqual(json.loads(run["result"]), {
            "Name": "it's \"$HOME\"", "Count": 7, "Day": "2026-01-05", "Since": "2026-02-03", "Guard": "off", "Level": "High",
            "Flag": False, "Extra": True, "Path": "p", "Modus": "Automatic", "Confirm": False})

        change(Name="wait", DebugMode=True)
        event("run.start", secrets=secrets)
        self.until_state(c, state, lambda s: s["run"]["running"] and any("waiting" in row["line"] for row in s["run"]["log"]))
        event("run.cancel")
        self.until_state(c, state, lambda s: s["ui"]["stop"])
        event("stop.no")
        self.until_state(c, state, lambda s: not s["ui"]["stop"])
        self.assertTrue(state["run"]["running"])
        event("run.cancel")
        event("stop.yes")
        self.until_state(c, state, lambda s: not s["run"]["running"])
        self.assertIn(state["run"]["phase"], ("cancelled", "stopped"))
        log = (self.dir / "x.log").read_text(encoding="utf-8")
        self.assertNotIn("ERROR", log)
        self.assertNotIn("p'w", log)
        self.assertNotIn("p'w", json.dumps(state["form"]))

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 (pwsh) is not installed")
    def test_the_form_remembers_the_last_run_but_no_secrets(self):
        script = self.target("""param([string]$Site, [int]$Count = 5, [datetime]$Day, [ValidateSet('a', 'b')][string]$Kind = 'a',
            [string[]]$Items, [string]$Keys = 'k', [string]$ApiKey, [string]$DbPasswort, [string]$AccessToken, [securestring]$Pin,
            [pscredential]$Login, [bool]$Flag = $true, [switch]$Extra = (1 -eq 1), [switch]$DebugMode)
            'ran'""", "tool.ps1")
        self.assertEqual(self.post("/api/from-script", script=script.name, name="my tool", set="")[0], 200)
        start, last = self.dir / "Start-MyTool.ps1", self.dir / "my tool.last.json"
        self.assertIn("$remember = @('Site', 'Count', 'Day', 'Kind', 'Items', 'Keys')\n", start.read_text(encoding="utf-8"))
        defaults = json.loads(self.d.doc()["state"])["form"]
        entered = {"Site": "J\u00fcrgen's \"{x}\"", "Count": None, "Day": "2026-02-03", "Kind": "b", "Items": "1\n2", "Keys": ""}
        hidden = {"ApiKey": "s3cret", "DbPasswort": "s3cret", "AccessToken": "s3cret", "Login": "s3cret", "Flag": False, "Extra": "False"}
        log = self.dir / "x.log"

        def window():
            proc, c, init = self.started([shutil.which("pwsh"), "-NoProfile", "-File", str(start), "-NoBrowser", "-LogPath", str(log)])
            c.sock.settimeout(30)
            return proc, c, init["state"]

        def run(c, state):
            c.send({"type": "event", "name": "run.start", "data": {"secrets": {"secret_pin": "s3cret", "secret_login": "s3cret"}}})
            self.until_state(c, state, lambda s: s["run"]["running"])
            self.until_state(c, state, lambda s: not s["run"]["running"] and s["run"]["phase"] == "done")

        proc, c, state = window()
        self.assertEqual((state["form"], state["ui"]["remembered"]), (defaults, False))
        for key, value in {**entered, **hidden}.items():
            c.send({"type": "change", "path": f"form.{key}", "value": value})
        run(c, state)
        self.assertEqual(json.loads(last.read_text(encoding="utf-8")), entered)
        packed = [f["name"] for f in self.post("/api/package", name="my tool.ui.json")[1]["files"]]
        self.assertEqual(sorted(packed), ["Start-MyTool.ps1", "my tool.state.json", "my tool.ui.json", "tool.ps1"])
        proc.kill()

        last.write_text(json.dumps({**entered, "Gone": 1}), encoding="utf-8")  # a field that is no longer there
        proc, c, state = window()
        self.assertEqual((state["form"], state["ui"]["remembered"]), ({**defaults, **entered}, True))
        c.send({"type": "change", "path": "form.DebugMode", "value": False})
        c.send({"type": "event", "name": "form.reset", "data": {}})
        self.until_state(c, state, lambda s: not s["ui"]["remembered"])
        self.assertEqual(state["form"], defaults)
        c.send({"type": "event", "name": "run.cancel", "data": {}})  # answered after the reset is through
        self.until_state(c, state, lambda s: s["ui"]["stop"])
        self.assertFalse(last.exists())
        proc.kill()
        self.assertNotIn("WARN", log.read_text(encoding="utf-8"))

        # a file that cannot be read or written holds nothing up
        last.write_text("{broken", encoding="utf-8")
        proc, c, state = window()
        self.assertEqual((state["form"], state["ui"]["remembered"]), (defaults, False))
        last.unlink()
        last.mkdir()
        run(c, state)
        text = log.read_text(encoding="utf-8")
        self.assertIn("[WARN] uikit: the values of the last run cannot be read", text)
        self.assertIn("[WARN] uikit: the values of this run cannot be remembered", text)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 (pwsh) is not installed")
    def test_the_objects_of_a_script_become_a_table(self):
        script = self.target("""param([string]$Kind, [string]$ApiKey, [string[]]$Tokens, [switch]$Fast, [bool]$Flag)
            if ($Kind -eq 'text') { 'only text'; return }
            foreach ($n in 10, 9, 100) { [pscustomobject]@{ Name = "n$n"; '{ui.tab}' = $n } }
            if ($Kind -eq 'broken') { throw 'no more' }""", "tool.ps1")
        self.assertEqual(self.post("/api/from-script", script=script.name, name="tool", set="")[0], 200)
        start = self.dir / "Start-Tool.ps1"
        text = start.read_text(encoding="utf-8")
        self.assertIn("$maxRows = 5000 ", text)
        start.write_text(text.replace("$maxRows = 5000 ", "$maxRows = 2 "), encoding="utf-8")
        _proc, c, init = self.started([shutil.which("pwsh"), "-NoProfile", "-File", str(start), "-NoBrowser", "-LogPath", str(self.dir / "x.log")])
        c.sock.settimeout(30)
        state, built = init["state"], []

        def recv(real=c.recv):
            message = real()
            if message["type"] == "init":
                built.append(message)
            return message
        c.recv = recv

        def run(kind):
            c.send({"type": "change", "path": "form.Kind", "value": kind})
            c.send({"type": "event", "name": "run.start", "data": {}})
            self.until_state(c, state, lambda s: s["run"]["running"])
            self.until_state(c, state, lambda s: s["result"]["note"] == "" and s["ui"]["tab"] == 0)
            self.assertEqual(state["result"]["rows"], [])
            self.until_state(c, state, lambda s: not s["run"]["running"] and s["result"]["note"])
            return state["run"]["phase"], state["ui"]["tab"], state["result"]["note"], [row["c1"] for row in state["result"]["rows"]]

        def sort(key, way):
            c.send({"type": "change", "path": "result.view", "value": {"sort": {"key": key, "dir": way}}})
            state["result"]["view"] = {"sort": {"key": key, "dir": way}}
            c.send({"type": "event", "name": "result.sort", "data": {"key": key, "dir": way}})

        self.assertEqual(run("text"), ("done", 0, "The script returned no objects.", []))
        self.assertEqual(built, [])
        self.assertEqual(run("rows"), ("done", 1, "2 of 3 rows, also in the CSV.", ["n10", "n9"]))
        self.assertEqual(len(built), 1)  # the columns are new
        self.assertIn('"title": "{ ui.tab }"', json.dumps(built[0]["template"]))
        self.assertNotIn("n10", "".join(row["line"] for row in state["run"]["log"]))
        sort("c2", "asc")  # by value: 9 before 10
        self.until_state(c, state, lambda s: [row["c2"] for row in s["result"]["rows"]] == [9, 10])
        sort("c2", "none")
        self.until_state(c, state, lambda s: [row["c2"] for row in s["result"]["rows"]] == [10, 9])
        sort("c2", "asc")
        self.until_state(c, state, lambda s: [row["c2"] for row in s["result"]["rows"]] == [9, 10])
        phase, tab, note, names = run("broken")  # the sorting stays, the window does not jump
        self.assertEqual((phase, tab, names), ("failed", 0, ["n9", "n10"]))
        self.assertTrue(note.startswith("Incomplete: the script did not finish."), note)
        self.assertEqual(len(built), 1)

        for key, value in (("ApiKey", "s3cret"), ("Tokens", "s3cret\nb"), ("Fast", True), ("Flag", True)):
            c.send({"type": "change", "path": f"form.{key}", "value": value})
        c.send({"type": "event", "name": "command.show", "data": {}})
        self.until_state(c, state, lambda s: s["ui"]["command"])
        self.assertEqual(state["ui"]["command_text"].split("tool.ps1' ")[1],
                         "-Kind 'broken' -ApiKey (Read-Host 'ApiKey' -MaskInput) "
                         "-Tokens ((Read-Host 'Tokens, separated by commas' -MaskInput) -split '\\s*,\\s*') -Fast -Flag:$true")
        self.assertNotIn("ERROR", (self.dir / "x.log").read_text(encoding="utf-8"))

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 (pwsh) is not installed")
    def test_a_script_without_dry_run_or_parameters_starts_unasked(self):
        script = self.target("'hello'", "plain.ps1")
        self.assertEqual(self.post("/api/from-script", script=script.name, name="plain", set="")[0], 200)
        template = self.d.doc()["template"]
        self.assertNotIn("confirm", template)
        self.assertNotIn("form.reset", template)  # nothing to reset
        self.assertEqual(self.d.draft(template, self.d.doc()["state"])["problems"], [])
        # -WhatIf that the script gets from SupportsShouldProcess is offered as the dry run
        script.write_text("[CmdletBinding(SupportsShouldProcess)]param()", encoding="utf-8")
        self.assertEqual(self.post("/api/from-script", script=script.name, name="plain", set="", force=True)[0], 200)
        self.assertEqual(json.loads(self.d.doc()["state"])["form"], {"WhatIf": True})
        self.assertIn("Run without WhatIf?", self.d.doc()["template"])

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 (pwsh) is not installed")
    def test_a_follow_up_script_runs_once_per_ticked_row(self):
        script = self.target("""param([string]$Kind, [string]$next_x)
            if ($Kind -eq 'other') { [pscustomobject]@{ Site = 'a' }; return }
            foreach ($n in 'a', 'b', 'c', 'd', 'e') { [pscustomobject]@{ URL = "x/$n"; Size = 7; Locked = $n -eq 'a'; Note = '' } }""", "list.ps1")
        (self.dir / "act.ps1").write_text("""param([Parameter(Mandatory)][string]$Url, [ValidateRange(1, 9)][int]$Size, [switch]$Locked,
            [string]$Note = 'default', [string]$Reason, [Parameter(Mandatory)][securestring]$Pin, [switch]$DebugMode)
            $given = "$Url $Size $Locked $Note $Reason $([Net.NetworkCredential]::new('', $Pin).Password) $DebugMode"
            Add-Content -LiteralPath (Join-Path $PSScriptRoot 'did.txt') -Value $given
            Set-Location ([IO.Path]::GetTempPath())
            Write-Warning 'careful'
            if ($Url -eq 'x/b') { Write-Error "no`nb" }
            if ($Url -eq 'x/c') { exit 3 }
            if ($Url -eq 'x/d' -and -not $DebugMode) { throw 'no d' }
            if ($Url -eq 'x/e' -and $Reason -eq 'wait') { 'waiting'; Start-Sleep 60 }
            [pscustomobject]@{ Did = $Url }""", encoding="utf-8")
        (self.dir / "none.ps1").write_text("param([securestring]$Pin, [switch]$DebugMode)", encoding="utf-8")
        body = {"script": script.name, "name": "tool", "set": ""}
        code, answer = self.post("/api/from-script", **body, follow="none.ps1")
        self.assertEqual((code, answer["error"]), (400, "none.ps1 has no parameter that could take a value of a row"))
        self.assertEqual(self.post("/api/from-script", **body, follow="gone.ps1")[0], 400)
        self.assertEqual(self.post("/api/from-script", **body, follow="act.ps1", follow_set="No")[0], 400)
        self.assertEqual(self.post("/api/from-script", **body, follow="act.ps1")[0], 200)
        self.assertEqual(self.d.draft(self.d.doc()["template"], self.d.doc()["state"])["problems"], [])
        packed = [f["name"] for f in self.post("/api/package", name="tool.ui.json")[1]["files"]]
        self.assertEqual(sorted(packed), ["Start-Tool.ps1", "act.ps1", "list.ps1", "tool.state.json", "tool.ui.json"])

        log, did = self.dir / "x.log", self.dir / "did.txt"
        _proc, c, init = self.started([shutil.which("pwsh"), "-NoProfile", "-File", str(self.dir / "Start-Tool.ps1"),
                                       "-NoBrowser", "-LogPath", str(log)])
        c.sock.settimeout(30)
        state, notes = init["state"], []

        def recv(real=c.recv):
            message = real()
            if message["type"] == "notify":
                notes.append(message["text"])
            return message
        c.recv = recv
        source, own = "next__map_", "next__own_"  # one more _ because the first script has a parameter next_x

        def send(name, **data):
            c.send({"type": "event", "name": name, "data": data})

        def enter(key, value):
            c.send({"type": "change", "path": f"form.{key}", "value": value})
            state["form"][key] = value

        def refused():
            send("follow.start", secrets={})
            before = len(notes)
            while len(notes) == before:
                c.recv()
            return notes[-1]

        def ended(tab):
            self.until_state(c, state, lambda s: s["run"]["running"])
            self.until_state(c, state, lambda s: not s["run"]["running"] and s["ui"]["tab"] == tab)

        self.assertEqual(state["follow"]["columns"][0]["label"], "(column of the same name)")
        self.assertIn("Tick rows", refused())
        send("run.start")
        self.until_state(c, state, lambda s: s["follow"]["ticked"] == "0 of 5 ticked")
        self.assertEqual([state["form"][source + key] for key in ("Url", "Size", "Locked", "Note", "Reason")],
                         ["URL", "Size", "Locked", "Note", ""])  # same names, in any case
        self.assertEqual([o["value"] for o in state["follow"]["columns"]], ["", "-", "URL", "Size", "Locked", "Note"])
        send("result.edit", row_key=2, key="tick", value=True)
        self.until_state(c, state, lambda s: s["follow"]["ticked"] == "1 of 5 ticked")
        self.assertTrue(state["result"]["rows"][1]["tick"])
        self.assertEqual(refused(), "Fill in or choose a column: Pin.")
        c.send({"type": "change", "path": "result.filter", "value": "  X/ tRue"})
        send("tick.shown")
        self.until_state(c, state, lambda s: s["follow"]["ticked"] == "2 of 5 ticked")  # a added, b stays
        send("tick.none")
        self.until_state(c, state, lambda s: s["follow"]["ticked"] == "0 of 5 ticked")
        c.send({"type": "change", "path": "result.filter", "value": ""})
        send("tick.shown")
        self.until_state(c, state, lambda s: s["follow"]["ticked"] == "5 of 5 ticked")

        # the dry run starts unasked and unticks nothing
        enter(own + "Reason", "why")
        enter(source + "Size", "-")  # an own value, left empty
        send("follow.map")
        self.until_state(c, state, lambda s: not s["follow"]["mapped"][source + "Size"])
        send("follow.start", secrets={"secret_next__own_pin": "s3cret"})
        ended(1)
        self.assertFalse(state["ui"]["follow"])
        self.until_state(c, state, lambda s: s["follow"]["note"])
        self.assertEqual([row["status"] for row in state["result"]["rows"]],
                         ["Dry run ok", "Failed: no b", "Failed: exit code 3", "Dry run ok", "Dry run ok"])
        self.assertEqual((state["run"]["phase"], state["follow"]["note"]), ("failed", "Dry run: 3 ok, 2 failed."))
        self.assertEqual(state["follow"]["ticked"], "5 of 5 ticked")
        self.assertEqual(did.read_text(encoding="utf-8").splitlines(),
                         [f"x/{n} 0 {n == 'a'} default why s3cret True" for n in "abcde"])
        lines = [row["line"] for row in state["run"]["log"]]
        self.assertIn("--- Row 5 of 5 ---", lines)
        self.assertIn("WARNING: careful", lines)

        # the real run asks; what is done loses its tick, "no" changes nothing
        did.unlink()
        enter(own + "DebugMode", False)
        send("follow.start", secrets={"secret_next__own_pin": "s3cret"})
        self.until_state(c, state, lambda s: s["ui"]["follow"])
        self.assertEqual(state["follow"]["question"], "Calls of the script: 5, one per ticked row.")
        self.assertEqual(state["follow"]["plan"][0], {"nr": 1, "name": "-Url", "column": "URL", "first": "x/a | x/b | x/c"})
        send("follow.no")
        send("follow.yes")
        send("follow.start", secrets={"secret_next__own_pin": "s3cret"})
        self.until_state(c, state, lambda s: not s["ui"]["follow"])
        self.until_state(c, state, lambda s: s["ui"]["follow"])
        self.assertFalse(did.exists())
        send("follow.yes")
        ended(1)
        self.until_state(c, state, lambda s: s["follow"]["ticked"] == "3 of 5 ticked")
        self.assertEqual([(row["status"], row["tick"]) for row in state["result"]["rows"]],
                         [("Done", False), ("Failed: no b", True), ("Failed: exit code 3", True), ("Failed: no d", True), ("Done", False)])

        # stopped in the middle: the row that was running has no result
        send("tick.none")
        for nr in (1, 5):
            send("result.edit", row_key=nr, key="tick", value=True)
        self.until_state(c, state, lambda s: s["follow"]["ticked"] == "2 of 5 ticked")
        enter(own + "Reason", "wait")
        send("follow.start", secrets={"secret_next__own_pin": "s3cret"})
        self.until_state(c, state, lambda s: s["ui"]["follow"])
        send("follow.yes")
        self.until_state(c, state, lambda s: any(row["line"] == "waiting" for row in s["run"]["log"]))
        send("stop.yes")
        self.until_state(c, state, lambda s: s["follow"]["ticked"] == "1 of 5 ticked")
        self.assertEqual([(state["result"]["rows"][i]["status"], state["result"]["rows"][i]["tick"]) for i in (0, 4)],
                         [("Done", False), ("No result: the run was stopped", True)])

        # other columns: the choice "own value" stays, the rest is looked up again
        enter("Kind", "other")
        send("run.start")
        self.until_state(c, state, lambda s: s["follow"]["ticked"] == "0 of 1 ticked")
        self.assertEqual([state["form"][source + key] for key in ("Url", "Size")], ["", "-"])
        self.assertFalse(state["follow"]["used"])
        send("tick.shown")
        self.assertIn("Choose a column", refused())
        remembered = json.loads((self.dir / "tool.last.json").read_text(encoding="utf-8"))
        self.assertEqual((remembered[own + "Reason"], remembered[source + "Size"]), ("wait", "-"))
        self.assertNotIn("s3cret", (self.dir / "tool.last.json").read_text(encoding="utf-8") + log.read_text(encoding="utf-8"))
        self.assertNotIn("s3cret", json.dumps(state))
        self.assertNotIn("ERROR", log.read_text(encoding="utf-8"))

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 (pwsh) is not installed")
    def test_a_result_is_compared_with_the_kept_one(self):
        script = self.target("""param([string]$Kind)
            $row = { param($Url, $Size, $Price) [pscustomobject]@{ Kind = 'x'; Url = $Url; Size = $Size; Price = $Price } }
            if ($Kind -eq 'none') { return }
            if ($Kind -eq 'broken') { & $row a 1; throw 'no more' }
            if ($Kind -eq 'other') { [pscustomobject]@{ URL = 'a'; Owner = 'me' }; [pscustomobject]@{ URL = 'c' }; return }
            if ($Kind -eq 'other key') { [pscustomobject]@{ Name = 'a' }; return }
            if ($Kind -eq 'twice') { & $row a 1; & $row a 2; return }
            if ($Kind -eq 'empty') { & $row a 1; & $row '' 2; return }
            if ($Kind -eq 'many') { & $row a 1; & $row b 2; & $row c 3; & $row d 4; & $row e 5; return }
            & $row a 1 1.50d
            if ($Kind -eq 'later') { & $row A 5; & $row c 12 0.1; return }
            & $row b 2; & $row c 10 0.1""", "list.ps1")
        (self.dir / "act.ps1").write_text("param([string]$Url)\nAdd-Content (Join-Path $PSScriptRoot did.txt) $Url", encoding="utf-8")
        self.assertEqual(self.post("/api/from-script", script=script.name, name="my list", set="", follow="act.ps1")[0], 200)
        self.assertEqual(self.d.draft(self.d.doc()["template"], self.d.doc()["state"])["problems"], [])
        start, kept, log = self.dir / "Start-MyList.ps1", self.dir / "my list.compare.json", self.dir / "x.log"
        text = start.read_text(encoding="utf-8")
        text.encode("ascii")
        start.write_text(text.replace("$maxRows = 5000 ", "$maxRows = 4 "), encoding="utf-8")
        _proc, c, init = self.started([shutil.which("pwsh"), "-NoProfile", "-File", str(start), "-NoBrowser", "-LogPath", str(log)])
        c.sock.settimeout(30)
        state, notes = init["state"], []

        def recv(real=c.recv):
            message = real()
            if message["type"] == "notify":
                notes.append(message["text"])
            return message
        c.recv = recv

        def send(name, **data):
            c.send({"type": "event", "name": name, "data": data})

        def change(path, value):
            c.send({"type": "change", "path": path, "value": value})
            node, key = path.split(".")
            state[node][key] = value

        def told():
            before = len(notes)
            while len(notes) == before:
                c.recv()
            return notes[-1]

        def run(kind):
            change("form.Kind", kind)
            send("run.start")
            self.until_state(c, state, lambda s: s["run"]["running"] and not s["result"]["note"] and not s["compare"]["used"])
            self.until_state(c, state, lambda s: not s["run"]["running"] and s["result"]["note"])
            return state["compare"]["note"]

        def changes():
            return [(row.get("c2"), row.get("change")) for row in state["result"]["rows"]]

        def dialog(is_open=True):
            if is_open:
                send("compare.open")
            self.until_state(c, state, lambda s: s["ui"]["compare"] == is_open)

        dialog()
        self.assertEqual((state["compare"]["locked"], state["compare"]["saved"]), ("There is no result yet.", ""))
        send("compare.keep")  # locked: nothing happens
        send("compare.close")
        dialog(False)
        for kind, reason in (("broken", "The script did not finish."), ("many", "Only 4 of 5 rows are here."), ("none", "The result has no rows.")):
            self.assertEqual((run(kind), state["compare"]["locked"]), ("", reason))
            send("compare.keep")
        self.assertFalse(kept.exists())

        # the key column has to fit, nothing is written before
        self.assertEqual((run(""), state["compare"]["locked"]), ("", ""))
        dialog()
        self.assertEqual([(o["value"], o["label"]) for o in state["compare"]["keys"]],
                         [("c1", "Kind"), ("c2", "Url"), ("c3", "Size"), ("c4", "Price")])
        self.assertEqual(state["compare"]["key"], "c2")  # the first with different values
        change("compare.key", "c1")
        send("compare.keep")
        self.assertEqual(told(), "The key column Kind holds x more than once.")
        change("compare.key", "c4")
        send("compare.keep")
        self.assertEqual(told(), "The key column Price is empty in row 2.")
        self.assertFalse(kept.exists())
        change("compare.key", "c2")
        send("compare.keep")
        dialog(False)
        self.until_state(c, state, lambda s: s["compare"]["used"])
        self.assertTrue(state["compare"]["note"].endswith(": 0 new, 0 removed, 0 changed."), state["compare"]["note"])
        data = json.loads(kept.read_text(encoding="utf-8"))
        self.assertEqual((data["key"], data["columns"], data["rows"][0]),
                         ("Url", ["Kind", "Url", "Size", "Price"], {"Kind": "x", "Url": "a", "Size": 1, "Price": 1.5}))
        self.assertEqual(list(self.dir.glob("*.tmp")), [])
        packed = [f["name"] for f in self.post("/api/package", name="my list.ui.json")[1]["files"]]
        self.assertNotIn(kept.name, packed)

        # the same again, then other rows; keys differ by case
        self.assertTrue(run("").endswith(": 0 new, 0 removed, 0 changed."))
        self.assertEqual(changes(), [("a", None), ("b", None), ("c", None)])
        self.assertTrue(run("later").endswith(": 1 new, 1 removed, 1 changed."), state["compare"]["note"])
        self.assertEqual(changes(), [("a", None), ("A", "New"), ("c", "Size: 10 \u2192 12"), ("b", "Removed")])
        change("compare.changes", True)
        send("compare.show")
        self.until_state(c, state, lambda s: len(s["result"]["rows"]) == 3)
        self.assertEqual(changes(), [("A", "New"), ("c", "Size: 10 \u2192 12"), ("b", "Removed")])

        # rows that are gone take no tick and get no call; hidden ones keep theirs
        self.until_state(c, state, lambda s: s["follow"]["ticked"] == "0 of 3 ticked")
        send("result.edit", row_key=4, key="tick", value=True)
        self.assertEqual(told(), "This row is only in the kept result.")
        send("tick.shown")
        self.until_state(c, state, lambda s: s["follow"]["ticked"] == "2 of 3 ticked")
        send("tick.none")
        self.until_state(c, state, lambda s: s["follow"]["ticked"] == "0 of 3 ticked")
        change("result.filter", "size:")
        send("tick.shown")
        self.until_state(c, state, lambda s: s["follow"]["ticked"] == "1 of 3 ticked")
        change("result.filter", "")
        send("follow.start", secrets={})
        self.until_state(c, state, lambda s: s["ui"]["follow"])
        send("follow.yes")
        self.until_state(c, state, lambda s: s["follow"]["note"] == "Follow-up: 1 ok, 0 failed.")
        self.until_state(c, state, lambda s: s["follow"]["ticked"] == "0 of 3 ticked")
        self.assertEqual((self.dir / "did.txt").read_text(encoding="utf-8").split(), ["c"])
        self.assertEqual([row.get("status") for row in state["result"]["rows"]], [None, "Done", None])

        # only the changes, and there are none
        self.assertTrue(run("").endswith(": 0 new, 0 removed, 0 changed."))
        self.assertEqual((state["result"]["rows"], state["ui"]["tab"]), ([], 1))
        change("compare.changes", False)
        send("compare.show")
        self.until_state(c, state, lambda s: len(s["result"]["rows"]) == 3)

        # what cannot be compared says so
        for kind, reason in (("broken", "The script did not finish."), ("many", "Only 4 of 5 rows are here."),
                             ("other key", "The key column Url is missing."), ("twice", "The key column Url holds a more than once."),
                             ("empty", "The key column Url is empty in row 2.")):
            self.assertRegex(run(kind), r"^Not compared with the result of \d{4}-\d\d-\d\d \d\d:\d\d\. " + reason.replace(".", r"\.") + "$")
            self.assertFalse(state["compare"]["used"])
        self.assertTrue(run("other").endswith(": 0 new, 1 removed, 0 changed. Columns only in this result: Owner. "
                                              "Columns only in the kept one: Kind, Size, Price."), state["compare"]["note"])
        self.assertTrue(run("none").endswith(": 0 new, 3 removed, 0 changed."), state["compare"]["note"])
        self.assertEqual(changes(), [("a", "Removed"), ("b", "Removed"), ("c", "Removed")])
        self.assertEqual((state["ui"]["tab"], state["compare"]["locked"]), (1, "The result has no rows."))
        self.assertNotIn("WARN", log.read_text(encoding="utf-8"))

        # a file that cannot be read is named; deleting it ends the comparison
        kept.write_text('{"kept": "2026-01-05T10:00:00+01:00", "key": "Url", "columns": ["Url"], "rows": [1]}', encoding="utf-8")
        self.assertEqual(run(""), "Not compared. The kept result cannot be read, see the log file.")
        self.assertIn("[WARN] uikit: the kept result cannot be read", log.read_text(encoding="utf-8"))
        dialog()
        self.assertTrue(state["compare"]["saved"])
        send("compare.delete")
        dialog(False)
        self.until_state(c, state, lambda s: not s["compare"]["note"])
        self.assertFalse(kept.exists())
        (self.dir / "my list.compare.json.tmp").mkdir()  # nothing can be written
        send("compare.open")
        self.until_state(c, state, lambda s: s["ui"]["compare"])
        send("compare.keep")
        self.assertEqual(told(), "The result cannot be kept, see the log file.")
        self.assertFalse(kept.exists())
        self.assertNotIn("ERROR", log.read_text(encoding="utf-8"))

    def test_fields_that_get_browse(self):
        kind = designer_app.from_script.path_kind
        for name, wanted in (("Path", "any"), ("path", "any"), ("OutputPath", "any"), ("out_path", "any"), ("CsvFile", "file"),
                             ("LogFolder", "folder"), ("directory", "folder"), ("Profile", None), ("Filed", None), ("Name", None)):
            self.assertEqual(kind({"kind": "text", "type": "string", "name": name}), wanted, name)
        for type_, wanted in (("System.IO.FileInfo", "file"), ("io.directoryinfo", "folder")):
            self.assertEqual(kind({"kind": "text", "type": type_, "name": "Source"}), wanted, type_)
        self.assertIsNone(kind({"kind": "select", "type": "string", "name": "Path"}))

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 (pwsh) is not installed")
    def test_a_path_is_chosen_in_the_folder_view(self):
        script = self.target("param([string]$OutPath, [System.IO.FileInfo]$Source, [IO.DirectoryInfo]$Target, [string]$Name)", "list.ps1")
        self.dir.joinpath("act.ps1").write_text("param([string]$Id, [string]$LogFile)", encoding="utf-8")
        self.assertEqual(self.post("/api/from-script", script=script.name, name="list", set="", follow="act.ps1")[0], 200)
        self.assertEqual(self.d.draft(self.d.doc()["template"], self.d.doc()["state"])["problems"], [])
        start, log = self.dir / "Start-List.ps1", self.dir / "x.log"
        tree = Path(os.path.realpath(self.dir)) / "it's [a] {b}"
        (tree / "sub" / "deep").mkdir(parents=True)
        for name in ("b.csv", "A.csv", ".hidden", "sub/c.csv"):
            (tree / name).write_text("", encoding="utf-8")
        command = [shutil.which("pwsh"), "-NoProfile", "-File", str(start), "-NoBrowser", "-LogPath", str(log)]
        _proc, c, init = self.started(command)
        c.sock.settimeout(30)
        state, notes = init["state"], []

        def recv(real=c.recv):
            message = real()
            if message["type"] == "notify":
                notes.append(message["text"])
            return message
        c.recv = recv

        def send(name, **data):
            c.send({"type": "event", "name": name, "data": data})

        def change(path, value):
            c.send({"type": "change", "path": path, "value": value})
            node, key = path.split(".")
            state[node][key] = value

        def browse(field, value):
            change(f"form.{field}", str(value))
            state["browse"]["folder"] = None
            send(f"browse.for.{field.lower()}")
            self.until_state(c, state, lambda s: s["ui"]["browse"] and s["browse"]["folder"] is not None)
            return state["browse"]["folder"], state["browse"]["name"]

        def go(name, **data):
            state["browse"]["folder"] = None
            send(name, **data)
            self.until_state(c, state, lambda s: s["browse"]["folder"] is not None)
            return state["browse"]["folder"], state["browse"]["name"]

        def chosen(field, name="browse.choose", **data):
            send(name, **data)
            self.until_state(c, state, lambda s: not s["ui"]["browse"])
            return state["form"][field]

        def told():
            before = len(notes)
            while len(notes) == before:
                c.recv()
            return notes[-1]

        def names():
            return [row["name"] for row in state["browse"]["rows"]]

        home = str(Path.home())
        self.assertTrue(state["browse"]["allowed"])
        # where it starts
        self.assertEqual(browse("OutPath", ""), (home, ""))
        self.assertEqual(browse("OutPath", "~"), (home, ""))
        self.assertEqual(browse("OutPath", "nope:/x"), (home, ""))
        self.assertEqual(browse("OutPath", tree / "gone" / "x.csv"), (str(tree), ""))
        self.assertEqual(browse("OutPath", tree / "new.csv"), (str(tree), "new.csv"))
        self.assertEqual(names(), ["sub", ".hidden", "A.csv", "b.csv"])
        self.assertEqual([row["kind"] for row in state["browse"]["rows"]], ["Folder", "File", "File", "File"])
        # a new name stays on the way to its folder; without a name it is the folder
        self.assertEqual(go("browse.open", row_key="sub"), (str(tree / "sub"), "new.csv"))
        self.assertEqual(chosen("OutPath"), str(tree / "sub" / "new.csv"))
        self.assertEqual(browse("OutPath", tree / "sub"), (str(tree / "sub"), ""))
        self.assertEqual(chosen("OutPath"), str(tree / "sub"))
        # a file: a click names it, another folder forgets it, a double click takes it
        browse("Source", tree / "b.csv")
        self.assertEqual(go("browse.open", row_key="sub"), (str(tree / "sub"), ""))
        send("browse.choose")
        self.assertEqual(told(), "Choose an entry or type a name.")
        send("browse.select", row_key="deep")  # no file: the name stays empty
        send("browse.select", row_key="c.csv")
        self.until_state(c, state, lambda s: s["browse"]["name"])
        self.assertEqual(state["browse"]["name"], "c.csv")
        self.assertEqual(go("browse.up"), (str(tree), ""))
        change("browse.name", "sub")  # a folder is no file: it opens
        self.assertEqual(go("browse.choose"), (str(tree / "sub"), ""))
        self.assertEqual(chosen("Source", "browse.open", row_key="c.csv"), str(tree / "sub" / "c.csv"))
        # a folder
        browse("Target", tree)
        self.assertEqual(names(), ["sub"])
        change("browse.name", "b.csv")
        send("browse.choose")
        self.assertEqual(told(), "This is a file, not a folder.")
        send("browse.select", row_key="sub")
        self.until_state(c, state, lambda s: s["browse"]["name"] == "sub")
        self.assertEqual(chosen("Target"), str(tree / "sub"))
        # the field of the follow-up script; the top; a folder that cannot be read; events after closing do nothing
        self.assertEqual(browse("next_own_LogFile", "/")[0], "/")
        self.assertFalse(state["browse"]["up"])
        if os.geteuid():
            (tree / "sub" / "deep").chmod(0)
            self.addCleanup((tree / "sub" / "deep").chmod, 0o700)
            browse("Target", tree / "sub" / "deep")
            self.assertEqual(names(), [])
            self.assertIn("cannot be read", state["browse"]["note"])
        send("browse.close")
        self.until_state(c, state, lambda s: not s["ui"]["browse"])
        for name in ("browse.up", "browse.home", "browse.choose"):
            send(name)
        browse("OutPath", tree)
        self.assertNotIn("ERROR", log.read_text(encoding="utf-8"))

        # open to other computers: no folders for them
        text = start.read_text(encoding="utf-8")
        text.encode("ascii")
        start.write_text(text.replace("-Port $Port", "-Port $Port -Address '*'"), encoding="utf-8")
        _proc, c, init = self.started(command)
        c.sock.settimeout(30)
        self.assertFalse(init["state"]["browse"]["allowed"])
        c.send({"type": "change", "path": "browse.allowed", "value": True})
        c.send({"type": "event", "name": "browse.for.outpath", "data": {}})
        c.send({"type": "event", "name": "browse.home", "data": {}})
        c.send({"type": "event", "name": "command.show", "data": {}})
        seen = self.until_state(c, init["state"], lambda s: s["ui"]["command"])
        self.assertEqual((seen["ui"]["browse"], seen["browse"]["rows"]), (False, []))

    # ---- package for a colleague ----

    def handed_over(self):
        """A project with a language file beside the template folder; the template is open."""
        (self.dir / "ui app").mkdir()
        (self.dir / "lang").mkdir()
        (self.dir / "lang" / "de.json").write_text('{"title": "Titel"}', encoding="utf-8")
        (self.dir / "secret.txt").write_text("not named anywhere", encoding="utf-8")
        text = json.dumps({"uikit": 1, "i18n": {"de": "../lang/de.json"}, "default_lang": "de", "root": {
            "type": "window", "title": "@title", "on_close": "end",
            "children": [{"type": "input", "label": "N", "value": "{form.name}"}]}})
        (self.dir / "ui app" / "my.ui.json").write_text(text, encoding="utf-8")
        (self.dir / "ui app" / "my.state.json").write_text('{"form": {"name": "J\u00fcrgen"}}', encoding="utf-8")
        self.in_folder()
        self.post("/api/open", name="ui app/my.ui.json")
        return self.dir / "ui app" / "Start-My.ps1"

    def package(self, **body):
        return self.post("/api/package", name="ui app/my.ui.json", **body)

    def test_package_shows_its_files_first_and_asks_before_replacing(self):
        script = self.handed_over()
        status, data = self.package()
        self.assertEqual((status, "PowerShell" in data["error"]), (400, True))
        self.post("/api/script", name="ui app/my.ui.json")
        before = script.read_bytes()
        target = self.dir / "My.zip"
        status, data = self.package()
        self.assertEqual((status, data["exists"], target.exists()), (200, False, False))
        self.assertEqual([f["name"] for f in data["files"]],
                         ["ui app/my.ui.json", "ui app/Start-My.ps1", "lang/de.json", "ui app/my.state.json"])
        self.assertEqual(self.package(write=True)[0], 200)
        self.assertEqual(script.read_bytes(), before)  # only the copy gets another path

        with zipfile.ZipFile(target) as z:
            names = z.namelist()
            self.assertEqual({n.split("/")[0] for n in names}, {"My"})
            self.assertFalse([n for n in names if "secret" in n or n.endswith((".py", ".pyc")) or "/." in n])
            for name in ("uikit/web/index.html", "uikit/web/vendor/webawesome/LICENSE.md", "uikit/web/vendor/chart/LICENSE.md",
                         "uikit/web/vendor/tabulator/LICENSE", "uikit/schema/template.schema.json"):
                self.assertIn(f"My/{name}", names)
            self.assertIn(b"$library = '../../uikit/powershell/uikit' ", z.read("My/app/ui app/Start-My.ps1"))
            for name in ("Start.command", "start.sh"):
                self.assertEqual(z.getinfo(f"My/{name}").external_attr >> 16, 0o100755)
                self.assertNotIn(b"\r", z.read(f"My/{name}"))
            command = z.read("My/Start.cmd").decode("ascii")
            self.assertEqual(command.count("\n"), command.count("\r\n"))
            self.assertIn('-File "app\\ui app\\Start-My.ps1" %*', command)
            for name in ("Start.cmd", "start.sh", "README.txt"):
                self.assertNotRegex(z.read(f"My/{name}").decode(), r"__[A-Z]+__")

        target.write_bytes(b"other")
        self.assertEqual((self.package(write=True)[0], target.read_bytes()), (409, b"other"))
        self.assertTrue(self.package()[1]["exists"])
        self.assertEqual(self.package(write=True, force=True)[0], 200)
        self.assertTrue(zipfile.is_zipfile(target))
        self.assertEqual(list(self.dir.glob("*.tmp")), [])

    def test_package_needs_a_library_line_and_relative_files(self):
        script = self.handed_over()
        for text in ("Import-Module uikit", "$library = 'a'\n$library = 'b'\n", "# $library = 'a'\n$library = Join-Path 'a' 'b'\n"):
            script.write_text(text, encoding="utf-8")
            status, data = self.package(write=True)
            self.assertEqual((status, "$library" in data["error"]), (400, True), text)
        own = b"\xef\xbb\xbf# \xfc\r\n  $Library = %s # mine\r\n"  # other bytes stay as they are
        script.write_bytes(own % b'"C:\\it\'s"')
        self.assertEqual(self.package(write=True)[0], 200)
        with zipfile.ZipFile(self.dir / "My.zip") as z:
            self.assertEqual(z.read("My/app/ui app/Start-My.ps1"), own % b"'../../uikit/powershell/uikit'")
        path = self.dir / "ui app" / "my.ui.json"
        absolute = json.dumps((self.dir / "lang" / "de.json").as_posix())
        path.write_text(path.read_text(encoding="utf-8").replace('"../lang/de.json"', absolute), encoding="utf-8")
        status, data = self.package()
        self.assertEqual((status, "full path" in data["error"]), (400, True))

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 (pwsh) is not installed")
    def test_the_package_starts_on_its_own(self):
        script = self.handed_over()
        self.post("/api/script", name="ui app/my.ui.json")
        script.write_text(script.read_text(encoding="utf-8").replace("# your code", "$app.Close()"), encoding="utf-8")
        self.assertEqual(self.package(write=True)[0], 200)
        top = self.dir / "it's here" / "My"
        with zipfile.ZipFile(self.dir / "My.zip") as z:
            z.extractall(top.parent)
        shutil.rmtree(self.dir / "ui app")
        start = [str(top / "Start.cmd")] if sys.platform == "win32" else ["sh", str(top / "start.sh")]
        proc, c, init = self.started([*start, "-NoBrowser"])
        self.assertEqual(init["state"]["form"]["name"], "J\u00fcrgen")
        c.send({"type": "event", "name": "end"})
        self.assertEqual(c.recv()["type"], "close")
        self.assertEqual(proc.wait(timeout=20), 0)

    @unittest.skipIf(sys.platform == "win32", "needs sh")
    def test_the_start_file_names_what_is_missing(self):
        self.handed_over()
        self.post("/api/script", name="ui app/my.ui.json")
        self.package(write=True)
        with zipfile.ZipFile(self.dir / "My.zip") as z:
            z.extractall(self.dir / "out")
        tools = self.dir / "bin"  # a PATH without pwsh
        tools.mkdir()
        (tools / "dirname").symlink_to(shutil.which("dirname"))
        done = subprocess.run([shutil.which("sh"), str(self.dir / "out" / "My" / "start.sh")], env={"PATH": str(tools)},
                              capture_output=True, encoding="utf-8")
        self.assertEqual((done.returncode, "learn.microsoft.com" in done.stderr), (2, True), done.stderr)


if __name__ == "__main__":
    unittest.main()
