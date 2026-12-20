"""Self-test for tools/collect_gaps.py with a made-up folder tree. Run: python3 -m unittest discover tests"""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import collect_gaps  # noqa: E402


class CollectGaps(unittest.TestCase):
    def run_tool(self, root, here):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = collect_gaps.main(["--root", str(root)], here=here)
        return code, out.getvalue()

    def test_copies_replaces_and_reports_orphans(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            here = root / "Framework"
            for d in ("Framework", "TaxMe", "tasky", "NoGaps", ".hidden"):
                (root / d).mkdir()
            (root / "TaxMe" / "FRAMEWORK-GAPS.md").write_text("taxme new")
            (root / "tasky" / "FRAMEWORK-GAPS.md").write_text("tasky")
            (root / ".hidden" / "FRAMEWORK-GAPS.md").write_text("never")
            (here / "FRAMEWORK-GAPS.md").write_text("own file is not a project")
            (here / "FRAMEWORK-GAPS-taxme.md").write_text("taxme old")
            (here / "FRAMEWORK-GAPS-gone.md").write_text("old project")

            code, out = self.run_tool(root, here)
            self.assertEqual(code, 0)
            self.assertEqual((here / "FRAMEWORK-GAPS-taxme.md").read_text(), "taxme new")
            self.assertEqual((here / "FRAMEWORK-GAPS-tasky.md").read_text(), "tasky")
            self.assertTrue((here / "FRAMEWORK-GAPS-gone.md").exists())  # orphans stay
            self.assertFalse((here / "FRAMEWORK-GAPS-hidden.md").exists())
            self.assertFalse((here / "FRAMEWORK-GAPS-framework.md").exists())
            for line in ("taxme: kopiert", "tasky: kopiert", "nogaps: keine GAP-Datei", "gone: verwaist",
                         "2 kopiert, 1 keine GAP-Datei, 1 verwaist"):
                self.assertIn(line, out)

            code, out = self.run_tool(root, here)
            self.assertIn("taxme: unverändert", out)

    def test_missing_root_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stderr(io.StringIO()):
                code, _ = self.run_tool(Path(tmp) / "nope", Path(tmp))
            self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
