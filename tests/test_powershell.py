"""The PowerShell library seen from outside: its own self-test (Test-UikitPowerShell.ps1), and
the catalog started with powershell/Start-UikitCatalog.ps1 and driven by the WebSocket client
of test_app.py. Skipped where PowerShell 7 is not installed."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from test_app import Client  # noqa: E402

PWSH = shutil.which("pwsh")


@unittest.skipUnless(PWSH, "PowerShell 7 (pwsh) is not installed")
class PowerShellTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def catalog(self, *args, env=None):
        proc = subprocess.Popen([PWSH, "-NoProfile", "-File", str(ROOT / "powershell" / "Start-UikitCatalog.ps1"),
                                 "-LogPath", str(self.dir / "catalog.log"), *args],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace", env=env)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.kill)
        return proc

    def self_test(self, script):
        run = subprocess.run([PWSH, "-NoProfile", "-File", str(ROOT / "tests" / script)],
                             capture_output=True, encoding="utf-8", errors="replace", timeout=180)
        # the failed checks (name, got, expected) once more at the end, where a shortened log still has them
        failed = "\n".join(re.findall(r"FAIL .*\n.*\n.*", run.stdout))
        self.assertEqual(run.returncode, 0, f"\n{run.stdout[-3000:]}{run.stderr[-1000:]}\n--- failed checks\n{failed}")

    def test_self_test_of_the_library(self):
        self.self_test("Test-UikitPowerShell.ps1")

    def test_self_test_of_the_demo_report_ui(self):
        self.self_test("Test-DemoReportUi.ps1")

    def test_catalog_answers_a_renderer(self):
        proc = self.catalog("-NoBrowser")
        url = next((line.split(": ", 1)[1].strip() for line in proc.stdout if line.startswith("Open in the browser: ")), None)
        self.assertTrue(url, "the catalog printed no address")
        self.assertNotIn(url.split("#token=")[1], (self.dir / "catalog.log").read_text(encoding="utf-8"))
        c = Client(urlsplit(url).port)
        self.addCleanup(c.close)
        init = c.hello(url.split("#token=")[1], lang="de")
        self.assertEqual((init["type"], init["lang"], init["state"]["form"]["name"]), ("init", "de", "nas01"))

        c.send({"type": "rows_request", "id": "log", "offset": 99998, "count": 5})
        rows = c.recv()
        self.assertEqual((rows["total"], [r["nr"] for r in rows["rows"]]), (100000, [99999, 100000]))
        c.send({"type": "event", "name": "device.sort", "data": {"key": "name", "dir": "desc"}})
        names = [d["name"] for d in c.recv()["ops"][0]["value"]]
        self.assertEqual(names, sorted(names, reverse=True))
        c.send({"type": "change", "path": "me.view.devices", "value": {"widths": {"ip": 90}}})  # allowed: no answer
        c.send({"type": "event", "name": "view.reset"})
        ops = {op["path"]: op["value"] for op in c.recv()["ops"]}
        self.assertEqual((ops["me.view"], [d["id"] for d in ops["devices"]]), ({}, list(range(1, len(names) + 1))))
        for edit in ({"key": "watch", "value": "yes"}, {"key": "name", "value": "x"}, {"key": "note", "value": "attic"}):
            c.send({"type": "event", "name": "device.edit", "data": {"row_key": 2, **edit}})  # only the last one is answered
        edited = {d["id"]: d for d in c.recv()["ops"][0]["value"]}
        self.assertEqual((edited[2]["name"], edited[2]["watch"], edited[2]["note"]), ("nas01", True, "attic"))
        self.assertNotEqual(edited[1]["note"], "attic")
        c.send({"type": "event", "name": "view.toggle_dark"})
        self.assertEqual(c.recv()["mode"], "dark")
        c.send({"type": "event", "name": "tab.changed", "data": {"index": 1}})
        self.assertEqual(c.recv()["ops"], [{"path": "status.message", "value": 'tab.changed {"index":1}'}])
        phases, job = c.catalog_job()
        self.assertEqual((phases, job["percent"], job["result"], job["exit_code"]), (["running", "done"], 100, "30/40", 0))
        lines = [entry["line"] for entry in job["log"]]  # 40 devices, then what the script returned
        self.assertEqual((len(lines), lines[1], lines[-1]), (41, "nas01: online", "30/40"))
        phases, job = c.catalog_job(cancel=True)
        self.assertEqual((phases, job["exit_code"]), (["running", "cancelling", "cancelled"], 0))
        self.assertLess(job["percent"], 100)
        c.send({"type": "event", "name": "app.quit"})
        self.assertEqual(c.recv()["type"], "close")
        self.assertEqual(proc.wait(timeout=20), 0)

    @unittest.skipIf(os.name == "nt", "the stand-in for the display program is a script with a shebang line")
    def test_native_gets_address_and_token_through_the_environment(self):
        stand_in = self.dir / "uikit-native"  # ends at once: 0 if it was given address and token
        stand_in.write_text('#!/bin/sh\n[ -n "$UIKIT_URL" ] && [ -n "$UIKIT_TOKEN" ] && [ $# -eq 0 ] || exit 3\n', encoding="utf-8")
        stand_in.chmod(0o755)
        proc = self.catalog("-Native", env={**os.environ, "UIKIT_NATIVE": str(stand_in)})
        out = proc.communicate(timeout=60)[0]
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("native window ended with exit code 0", out)


if __name__ == "__main__":
    unittest.main()
