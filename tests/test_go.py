"""The Go library seen from outside: its own tests (go/uikit), the build for all three systems, and the
catalog (go/catalog) driven by the WebSocket client of test_app.py. Skipped where Go is not installed."""
import os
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

GO = shutil.which("go")


@unittest.skipUnless(GO, "Go is not installed")
class GoTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        # .scratch/gocache: a cache of its own, kept between runs; GOTOOLCHAIN: never download another Go
        self.env = {**os.environ, "GOCACHE": str(ROOT / ".scratch" / "gocache"), "GOTOOLCHAIN": "local"}

    def go(self, *args, **env):
        run = subprocess.run([GO, *args], cwd=ROOT, env={**self.env, **env}, capture_output=True,
                             encoding="utf-8", errors="replace", timeout=300)
        self.assertEqual(run.returncode, 0, run.stdout[-3000:] + run.stderr[-3000:])

    def test_vet_and_tests_of_the_library(self):
        self.go("vet", "./...")
        self.go("test", "./...")

    def test_builds_for_windows_and_macos(self):
        for system in ("windows", "darwin"):
            for arch in ("amd64", "arm64"):
                with self.subTest(system=system, arch=arch):
                    self.go("build", "-o", str(self.dir / "built"), "./go/catalog", GOOS=system, GOARCH=arch, CGO_ENABLED="0")

    def test_catalog_answers_a_renderer(self):
        program = self.dir / ("catalog.exe" if os.name == "nt" else "catalog")
        self.go("build", "-o", str(program), "./go/catalog")
        log = self.dir / "catalog.log"
        with log.open("w") as err:
            proc = subprocess.Popen([str(program), "--no-browser"], cwd=ROOT, stdout=subprocess.PIPE, stderr=err, text=True)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.kill)
        url = proc.stdout.readline().strip()
        self.assertTrue(url.startswith("Open in the browser: "), url)
        token = url.split("#token=")[1]
        c = Client(urlsplit(url.rsplit(" ", 1)[1]).port)
        self.addCleanup(c.close)
        init = c.hello(token, lang="de")
        self.assertEqual((init["type"], init["lang"], init["state"]["form"]["name"]), ("init", "de", "nas01"))

        def event(name, **data):
            c.send({"type": "event", "name": name, "data": data})

        c.send({"type": "rows_request", "id": "log", "offset": 99998, "count": 5})
        rows = c.recv()
        self.assertEqual((rows["total"], [r["nr"] for r in rows["rows"]]), (100000, [99999, 100000]))
        self.assertEqual(rows["rows"][1]["time"], "2026-02-12 19:46:40")
        event("device.sort", key="name", dir="desc")
        names = [d["name"] for d in c.recv()["ops"][0]["value"]]
        self.assertEqual(names, sorted(names, reverse=True))
        event("device.sort", key="ms", dir="none")
        self.assertEqual([d["id"] for d in c.recv()["ops"][0]["value"]], list(range(1, len(names) + 1)))
        c.send({"type": "change", "path": "me.view.devices", "value": {"widths": {"ip": 90}}})  # allowed: no answer
        event("view.reset")
        self.assertEqual({op["path"]: op["value"] for op in c.recv()["ops"]}["me.view"], {})
        for edit in ({"key": "watch", "value": "yes"}, {"key": "name", "value": "x"}, {"key": "note", "value": "attic"}):
            event("device.edit", row_key=2, **edit)  # only the last one is answered
        op = c.recv()["ops"][0]
        self.assertEqual((op["path"], op["value"]["name"], op["value"]["watch"], op["value"]["note"]),
                         ("devices.1", "nas01", True, "attic"))
        event("contacts.phone_add", index=1)
        self.assertEqual(c.recv()["ops"], [{"path": "contacts.1.phones", "value": [{"number": ""}]}])
        c.send({"type": "change", "path": "contacts.1.phones.0.number", "value": "123"})
        event("contacts.phone_remove", index=0, indexes=[1, 0])
        self.assertEqual(c.recv()["ops"], [{"path": "contacts.1.phones.0", "remove": True}])
        event("contacts.edit", index=0)
        self.assertEqual({op["path"]: op["value"] for op in c.recv()["ops"]},
                         {"edit": {"index": 0, "name": "Erika", "amount": 120.5}, "ui.edit_open": True})
        event("contacts.edit_save")
        self.assertEqual([op["path"] for op in c.recv()["ops"]], ["contacts.0.amount", "contacts.0.name", "ui.edit_open"])
        self.assertEqual(c.recv()["ops"], [{"path": "contacts_total", "value": "200.50"}])
        event("form.reset")
        self.assertEqual((c.recv()["type"], c.recv()["type"]), ("patch", "focus"))
        event("view.toggle_dark")
        self.assertEqual(c.recv()["mode"], "dark")
        self.assertEqual(c.recv()["ops"], [{"path": "ui.dark", "value": True}])
        event("tab.changed", index=1)
        self.assertEqual(c.recv()["ops"], [{"path": "status.message", "value": 'tab.changed {"index":1}'}])
        phases, job = c.catalog_job()
        self.assertEqual((phases, job["percent"], job["result"]), (["running", "done"], 100, "30/40"))
        phases, job = c.catalog_job(cancel=True)
        self.assertEqual(phases, ["running", "cancelling", "cancelled"])
        self.assertLess(job["percent"], 100)
        event("app.quit")
        self.assertEqual(c.recv()["type"], "close")
        self.assertEqual(proc.wait(timeout=20), 0)
        self.assertNotIn(token, log.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
