#!/usr/bin/env python3
"""Check uikit template and theme files. See python/uikit/check.py and the README."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from uikit.check import main  # noqa: E402

sys.exit(main())
