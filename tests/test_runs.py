"""Long runs of the Python library (start_run, cancel_run): what a renderer sees of them.
Run: python3 -m unittest discover tests"""
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "tests"))
from test_app import Client  # noqa: E402
from uikit import App  # noqa: E402
from uikit import app as uikit_app  # noqa: E402

TEMPLATE = {"uikit": 1, "root": {"type": "window", "title": "Runs", "children": [{"type": "text", "text": "{run.phase}"}]}}


def until_cancelled(run):
    while not run.cancelled:
        time.sleep(0.01)
    return "stopped early"


class RunTest(unittest.TestCase):
    def setUp(self):
        self.app = App("runs.ui.json", state={"run": {"folder": "/data", "phase": ""}}, doc=TEMPLATE)
        self.addCleanup(self.app.close)

    def wait(self, area="run"):
        end = time.monotonic() + 5
        while self.app.get(f"{area}.running"):
            self.assertLess(time.monotonic(), end, "the run did not end")
            time.sleep(0.01)
        return self.app.get(area)

    def test_run_shows_progress_log_and_result(self):
        self.app.start()
        c = Client(self.app.port)
        self.addCleanup(c.close)
        c.hello(self.app.token)
        go = threading.Event()

        def work(run):
            run.progress(150, "copying")
            run.log("first")
            go.wait(5)
            for i in range(5000):
                run.log(i)
            run.progress(None)
            return 42

        with self.assertLogs("uikit.run", level="INFO") as logged:
            self.assertTrue(self.app.start_run("run", work))
            started = {op["path"]: op["value"] for op in c.recv()["ops"]}
            self.assertEqual((started["run.running"], started["run.phase"], started["run.log"]), (True, "running", []))
            news = {op["path"]: op["value"] for op in c.recv()["ops"]}  # sent while the run is still going
            self.assertEqual(news, {"run.percent": 100.0, "run.status": "copying", "run.last": 1,
                                    "run.log": [{"nr": 1, "line": "first"}]})
            go.set()
            patches = 0
            while True:
                last = {op["path"]: op["value"] for op in c.recv()["ops"]}
                patches += 1
                if last.get("run.running") is False:
                    break
        self.assertLess(patches, 50)  # 5000 lines do not become 5000 messages
        self.assertEqual(len(logged.output), 5001)  # but all of them are in the log
        run = self.app.get("run")
        self.assertEqual((run["phase"], run["result"], run["percent"], run["status"]), ("done", "42", 100, "copying"))
        self.assertEqual((len(run["log"]), run["log"][-1], run["last"]), (200, {"nr": 5001, "line": "4999"}, 5001))
        self.assertEqual(run["folder"], "/data")  # own values in the area stay

    def test_second_start_is_refused_other_area_is_not(self):
        self.assertTrue(self.app.start_run("run", until_cancelled))
        self.assertFalse(self.app.start_run("run", until_cancelled))
        self.assertTrue(self.app.start_run("jobs.other", lambda run: None))
        self.assertEqual(self.wait("jobs.other")["phase"], "done")
        self.assertEqual(self.app.get("run.phase"), "running")
        self.assertTrue(self.app.cancel_run("run"))
        self.assertEqual(self.wait()["phase"], "cancelled")
        self.assertEqual(self.app.get("run.result"), "stopped early")
        self.assertFalse(self.app.cancel_run("run"))
        self.assertTrue(self.app.start_run("run", lambda run: None))  # free again

    def test_phase_stays_cancelling_until_the_function_returns(self):
        go = threading.Event()
        self.app.start_run("run", lambda run: go.wait(5))
        self.app.cancel_run("run")
        time.sleep(0.2)
        self.assertEqual((self.app.get("run.phase"), self.app.get("run.running")), ("cancelling", True))
        go.set()
        self.assertEqual(self.wait()["phase"], "cancelled")

    def test_failed_run_keeps_the_details_in_the_log(self):
        def work(run):
            run.log("reading")
            raise RuntimeError("secret detail")

        for func in (work, lambda run: sys.exit(1)):
            with self.assertLogs("uikit.run", level="ERROR") as logged:
                self.app.start_run("run", func)
                run = self.wait()
            self.assertEqual((run["phase"], run["result"], run["percent"]), ("failed", "", 0))
            self.assertNotIn("secret", str(run))
            self.assertIn("Traceback", logged.output[0])

    def test_close_cancels_and_waits(self):
        ended = []
        self.app.start_run("run", lambda run: ended.append(until_cancelled(run)))
        self.app.close()
        self.assertEqual(ended, ["stopped early"])

    def test_close_does_not_wait_for_ever(self):
        go = threading.Event()
        self.addCleanup(go.set)
        self.app.start_run("run", lambda run: go.wait(30))
        with mock.patch.object(uikit_app, "RUN_GRACE", 0.2), self.assertLogs("uikit", level="WARNING"):
            start = time.monotonic()
            self.app.close()
        self.assertLess(time.monotonic() - start, 2)

    def test_run_may_close_the_application_itself(self):
        start = time.monotonic()
        self.app.start_run("run", lambda run: self.app.close())
        self.assertEqual(self.wait()["phase"], "done")
        self.assertLess(time.monotonic() - start, 2)

    def test_area_must_be_shared(self):
        for area in ("", "me", "me.run"):
            with self.assertRaises(ValueError):
                self.app.start_run(area, until_cancelled)


if __name__ == "__main__":
    unittest.main()
