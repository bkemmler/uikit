"""Self-test for the type hints (R7.8): a small application using the public API passes
mypy --strict, and a wrong call is caught (so the hints are really read, not Any).
Run: python3 -m unittest discover tests (skipped if uvx or mypy cannot be loaded)."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UVX = shutil.which("uvx")

SAMPLE = '''
from __future__ import annotations
from pathlib import Path
from typing import Any
from uikit import App, Run, find_native
from uikit import auth, check

app = App("my.ui.json", state={"count": 0}, renderer="web", users=lambda name, pw: False)


@app.on("count.up")
def up(data: dict[str, Any]) -> None:
    count: int = app.get("count", 0)
    app.set("count", count + 1)
    app.update({"a": 1, "b": "x"})
    app.notify("@msg.saved", level="success", timeout=3)
    app.window(position=(10, 20), size=[800, 600], on_top=True)
    app.download("text", "a.txt")
    user: str | None = app.user


@app.rows("list")
def rows(offset: int, count: int, sort: dict[str, Any] | None) -> tuple[int, list[dict[str, Any]]]:
    return 0, []


@app.route("/health", public=True)
def health(request: Any) -> tuple[int, str]:
    return 200, "ok"


def work(run: Run) -> str:
    run.progress(50, "half")
    run.log("line")
    return "early" if run.cancelled else "done"


started: bool = app.start_run("run", work)
cancelled: bool = app.cancel_run("run")
exe: str | None = find_native()
url: str = app.start()
problems: list[str] = check.check_file(Path("my.ui.json"), "native")
code: int = check.main(["my.ui.json"])
name: str = auth.set_user("users.json", "anna", "a long password")
page: bytes = auth.login_page("App", {}, "light", "de")
'''


@unittest.skipUnless(UVX, "uvx not installed")
class Typing(unittest.TestCase):
    def mypy(self, source):
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "sample.py"
            sample.write_text(source, encoding="utf-8")
            # follow-imports=silent: like an installed package, uikit's own body is not reported
            return subprocess.run(
                [UVX, "mypy", "--strict", "--follow-imports=silent", "--cache-dir", str(Path(tmp) / "cache"),
                 str(sample)], capture_output=True, text=True, cwd=tmp,
                env={**os.environ, "MYPYPATH": str(ROOT / "python")})

    @classmethod
    def setUpClass(cls):
        if subprocess.run([UVX, "mypy", "--version"], capture_output=True).returncode:
            raise unittest.SkipTest("mypy cannot be loaded (offline?)")

    def test_sample_application_passes_strict(self):
        r = self.mypy(SAMPLE)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_wrong_call_is_caught(self):
        r = self.mypy(SAMPLE + 'app.set(1, 2)\nn: int = app.logout("anna") + "x"\n')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('"set" of "App" has incompatible type "int"', r.stdout)
        self.assertIn('Unsupported operand types for + ("int" and "str")', r.stdout)


if __name__ == "__main__":
    unittest.main()
