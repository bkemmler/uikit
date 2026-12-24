"""Self-test for the installable package (pyproject.toml, R7.4): build the wheel, install it into a
fresh venv outside the repo and check that the library finds its data there.
Run: python3 -m unittest discover tests (skipped without uv; needs network for hatchling once)."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UV = shutil.which("uv")


class Version(unittest.TestCase):
    def test_all_parts_carry_the_same_version(self):
        found = {name: re.search(r"""^(?:export const VERSION|version) = ["'](.+?)["']""",
                                 (ROOT / name).read_text(encoding="utf-8"), re.M)[1]
                 for name in ("pyproject.toml", "native/Cargo.toml", "web/diagnostics.js")}
        self.assertEqual(len(set(found.values())), 1, found)


@unittest.skipUnless(UV, "uv not installed")
class Package(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls.tmp.name)
        # not captured: with -q uv only writes why it failed
        subprocess.run([UV, "build", "-q", "--wheel", "--out-dir", str(tmp / "dist"), str(ROOT)], check=True)
        cls.wheel = next((tmp / "dist").glob("uikit-*.whl"))
        subprocess.run([UV, "venv", "-q", str(tmp / "venv")], check=True)
        bindir, exe = (tmp / "venv" / "Scripts", ".exe") if os.name == "nt" else (tmp / "venv" / "bin", "")
        cls.python = bindir / f"python{exe}"
        cls.uikit_check = bindir / f"uikit-check{exe}"
        subprocess.run([UV, "pip", "install", "-q", "--python", str(cls.python), str(cls.wheel)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_wheel_carries_the_data(self):
        names = set(zipfile.ZipFile(self.wheel).namelist())
        for name in ("uikit/check.py", "uikit/py.typed", "uikit/_data/web/uikit.js", "uikit/_data/web/core.js",
                     "uikit/_data/web/diagnostics.js",
                     "uikit/_data/schema/template.schema.json",
                     "uikit/_data/themes/default.theme.json"):
            self.assertIn(name, names)

    def test_installed_library_reads_its_data_from_the_package(self):
        # -I: the repo's python/ must not be on the path, only the installed package
        out = subprocess.run(
            [str(self.python), "-I", "-c",
             "from uikit import app, check; print(check.SCHEMA_DIR); print(app.WEB_DIR);"
             "print(app.DEFAULT_THEME.is_file())"],
            check=True, capture_output=True, text=True, cwd=self.tmp.name).stdout.split()
        self.assertTrue(all("site-packages" in p for p in out[:2]), out)
        self.assertEqual(out[2], "True")

    def test_console_script_checks_the_catalog(self):
        r = subprocess.run([str(self.uikit_check), str(ROOT / "catalog" / "catalog.ui.json")],
                           capture_output=True, text=True, cwd=self.tmp.name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
