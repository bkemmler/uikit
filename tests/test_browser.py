"""Loads the catalog in a headless Firefox and fails on any error in the page's console.
Catches what node --check and the logic tests cannot: a page that throws while it builds.
Skipped without Firefox. Run: python3 -m unittest discover tests"""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIREFOX = shutil.which("firefox") or shutil.which("firefox-esr")


@unittest.skipUnless(FIREFOX, "firefox not installed")
class BrowserTest(unittest.TestCase):
    def test_catalog_builds_without_console_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "profile").mkdir()
            # copies the page's console to stdout, so the test can read it
            (tmp / "profile" / "user.js").write_text('user_pref("devtools.console.stdout.content", true);\n')
            log = (tmp / "app.log").open("w+")
            app = subprocess.Popen([sys.executable, str(ROOT / "catalog" / "app.py"), "--no-browser", "--view", str(tmp / "view.json")],
                                   stdout=subprocess.PIPE, stderr=log, text=True)
            try:
                url = app.stdout.readline().strip().rsplit(" ", 1)[-1]  # "Open in the browser: <url>#token=<t>"
                # --screenshot waits for the page to load; the WebSocket init arrives before it is taken
                ff = subprocess.run([FIREFOX, "--headless", "--no-remote", "--profile", str(tmp / "profile"),
                                     "--screenshot", str(tmp / "shot.png"), "--window-size", "1200,900", url],
                                    capture_output=True, text=True, timeout=90)
            finally:
                app.kill()
                app.wait()
                app.stdout.close()
            log.seek(0)
            app_log = log.read()
            log.close()
            console = [line for line in (ff.stdout + ff.stderr).splitlines()
                       if line.startswith(("console.error", "JavaScript error"))]
            self.assertEqual(console, [])
            self.assertIn("renderer connected (web)", app_log)
            self.assertTrue((tmp / "shot.png").exists())


if __name__ == "__main__":
    unittest.main()
