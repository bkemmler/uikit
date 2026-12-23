"""Starts the catalog application as a user would and talks to it.
Run: python3 -m unittest discover tests"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_app import Client

ROOT = Path(__file__).resolve().parent.parent


class CatalogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.view = Path(tmp.name) / "view.json"
        self.proc = subprocess.Popen([sys.executable, str(ROOT / "catalog" / "app.py"), "--no-browser", "--view", str(self.view)],
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        address = self.proc.stdout.readline().strip().rsplit(" ", 1)[-1]  # "Open in the browser: <url>#token=<t>"
        url, self.token = address.split("#token=")
        self.client = Client(int(url.rstrip("/").rsplit(":", 1)[-1]))
        self.assertEqual(self.client.hello(self.token)["type"], "init")

    def tearDown(self):
        self.client.close()
        self.proc.kill()
        self.proc.wait()
        self.proc.stdout.close()

    def event(self, name, **data):
        self.client.send({"type": "event", "name": name, "data": data})
        return self.client.recv()

    def test_every_kind_of_answer(self):
        self.assertEqual(self.event("about.open")["ops"], [{"path": "ui.about_open", "value": True}])
        self.assertEqual(self.event("demo.notify")["text"], "@msg.hello")
        self.assertEqual(self.event("demo.desktop")["event"], "tray.show")
        self.assertEqual(self.event("view.toggle_keys")["ops"], [{"path": "ui.single_keys", "value": False}])
        self.assertEqual(self.event("key.search")["ops"], [{"path": "ui.tab", "value": 1}])
        self.assertEqual(self.client.recv(), {"type": "focus", "id": "find"})
        self.assertEqual(self.event("view.toggle_dark")["mode"], "dark")
        self.assertEqual(self.client.recv()["ops"], [{"path": "ui.dark", "value": True}])
        self.assertEqual(self.event("lang.de")["lang"], "de")
        by_ms = self.event("device.sort", key="ms", dir="desc")["ops"][0]["value"]
        ms = [d["ms"] for d in by_ms]
        answered = [m for m in ms if m is not None]
        self.assertGreater(len(set(answered)), 1)
        self.assertEqual(ms, [None] * (len(ms) - len(answered)) + sorted(answered, reverse=True))  # no answer = slowest
        by_id = self.event("device.sort", key="ms", dir="none")["ops"][0]["value"]
        self.assertEqual([d["id"] for d in by_id], list(range(1, len(ms) + 1)))
        for wrong in ({"key": "watch", "value": "yes"}, {"key": "name", "value": "x"}, {}):  # no answer: the next one is from "note"
            self.client.send({"type": "event", "name": "device.edit", "data": {"row_key": 2, **wrong}})
        edited = self.event("device.edit", row_key=2, key="note", value="attic")["ops"][0]["value"]
        self.assertEqual([(d["id"], d["note"]) for d in edited if d["note"] == "attic"], [(2, "attic")])
        self.assertEqual((edited[1]["name"], edited[1]["watch"]), ("nas01", True))
        self.assertEqual(self.event("node.selected", node_id="tmp")["ops"][0]["value"], 'node.selected {"node_id": "tmp"}')

    def test_paged_log_in_both_directions(self):
        self.client.send({"type": "rows_request", "id": "log", "offset": 99_990, "count": 100})
        rows = self.client.recv()
        self.assertEqual((rows["total"], len(rows["rows"]), rows["rows"][-1]["nr"]), (100_000, 10, 100_000))
        self.client.send({"type": "rows_request", "id": "log", "offset": 0, "count": 2, "sort": {"key": "nr", "dir": "desc"}})
        self.assertEqual([r["nr"] for r in self.client.recv()["rows"]], [100_000, 99_999])

    def test_check_run_done_and_cancelled(self):
        phases, job = self.client.catalog_job()
        self.assertEqual((phases, job["percent"], job["result"]), (["running", "done"], 100, "30/40"))
        self.assertEqual((len(job["log"]), job["last"], job["log"][1]["line"]), (40, 40, "nas01: online"))
        phases, job = self.client.catalog_job(cancel=True)
        self.assertEqual(phases, ["running", "cancelling", "cancelled"])
        self.assertLess(job["percent"], 100)

    def test_view_is_reset_and_kept_at_the_end(self):
        self.event("device.sort", key="name", dir="desc")
        self.assertEqual(self.event("view.reset")["ops"], [{"path": "me.view", "value": {}}])
        self.assertEqual([d["id"] for d in self.client.recv()["ops"][0]["value"]], list(range(1, 41)))
        self.client.send({"type": "change", "path": "me.view.tables", "value": {"ratio": 0.6}})
        self.assertEqual(self.event("app.quit")["type"], "close")
        self.assertEqual(self.proc.wait(timeout=10), 0)
        self.assertEqual(json.loads(self.view.read_text()), {"tables": {"ratio": 0.6}})


if __name__ == "__main__":
    unittest.main()
