#!/usr/bin/env python3
"""Collect the FRAMEWORK-GAPS.md files of the projects next to the framework. See README.

    python3 tools/collect_gaps.py [--root DIR]

Every folder in DIR (default: the folder that holds the framework), except the framework
and folders starting with ".", is looked at; its FRAMEWORK-GAPS.md is copied into the
framework folder as FRAMEWORK-GAPS-<folder name in lower case>.md, replacing an older copy.
Copies whose project has no gap file any more are left alone and reported as orphaned.
Exit code 0 = done, 1 = at least one project failed (the others are still collected).
"""
import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
SOURCE = "FRAMEWORK-GAPS.md"


def main(argv=None, here=HERE):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=here.parent, help="folder with the projects")
    args = ap.parse_args(argv)
    counts = dict.fromkeys(("kopiert", "unverändert", "keine GAP-Datei", "Fehler", "verwaist"), 0)
    failed = False
    taken = set()

    def report(name, result):
        counts[result.split(":")[0]] += 1
        print(f"{name}: {result}")

    try:
        projects = sorted(p for p in args.root.iterdir()
                          if p.is_dir() and not p.name.startswith(".") and not p.samefile(here))
    except OSError as e:
        print(f"Fehler: {args.root} nicht lesbar: {e}", file=sys.stderr)
        return 1
    for project in projects:
        name = project.name.lower()
        source, target = project / SOURCE, here / f"FRAMEWORK-GAPS-{name}.md"
        try:
            if not source.is_file():
                report(name, "keine GAP-Datei")  # an old copy of it is reported as orphaned below
                continue
            taken.add(target.name)
            data = source.read_bytes()
            if target.is_file() and target.read_bytes() == data:
                report(name, "unverändert")
                continue
            target.write_bytes(data)
            report(name, "kopiert")
        except OSError as e:
            failed = True
            report(name, f"Fehler: {e}")
    for copy in sorted(here.glob("FRAMEWORK-GAPS-*.md")):
        if copy.name not in taken:
            report(copy.stem.removeprefix("FRAMEWORK-GAPS-"), "verwaist")
    print(", ".join(f"{n} {k}" for k, n in counts.items() if n) or "keine GAP-Dateien gefunden")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
