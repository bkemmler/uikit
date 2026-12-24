"""All tests as on GitHub (R7.10): like `python -m unittest discover -v tests`, and every failure
also as an annotation of the run, which can be read without signing in and without the long log.
Arguments: folder and file pattern for unittest's discovery. Run: python tests/run_github.py [tests [pattern]]"""
import sys
import unittest


def annotation(test, trace):
    # the end of the text says what went wrong; %, CR and LF are escaped as GitHub wants it
    text = trace[-3000:].replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    title = test.id().replace("%", "%25").replace(":", "%3A").replace(",", "%2C").replace("\n", " ")
    return f"::error title={title}::{text}"


if __name__ == "__main__":
    result = unittest.main(module=None, argv=[sys.argv[0], "discover", "-v", *(sys.argv[1:] or ["tests"])], exit=False).result
    sys.stdout.reconfigure(encoding="utf-8")
    # shortcut: GitHub shows the first 10 of a step, the others are only in the log
    for failure in result.errors + result.failures:
        print(annotation(*failure))
    sys.exit(not result.wasSuccessful())
