#!/usr/bin/env python3
"""Maintain the user file of the uikit login option. See "Login option" in the README.

    python3 tools/uikit_user.py add FILE NAME      new user; asks for the password twice
    python3 tools/uikit_user.py passwd FILE NAME   new password; ends that user's sessions
    python3 tools/uikit_user.py remove FILE NAME   delete the user; ends that user's sessions
    python3 tools/uikit_user.py list FILE          user names

The running application notices the change by itself. Exit code 0 = done, 1 = refused.
"""
import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
from uikit import auth  # noqa: E402


def main(argv=None, ask=getpass.getpass):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("action", choices=["add", "passwd", "remove", "list"])
    ap.add_argument("file", type=Path, help="user file (created by 'add' if missing)")
    ap.add_argument("name", nargs="?", help="user name (not for 'list')")
    args = ap.parse_args(argv)
    try:
        if args.action == "list":
            print("\n".join(sorted(auth.read_users(args.file))))
            return 0
        if not args.name:
            raise ValueError("user name is missing")
        if args.action == "remove":
            auth.remove_user(args.file, args.name)
            return 0
        exists = args.file.exists() and auth.clean_name(args.name) in auth.read_users(args.file)
        if exists != (args.action == "passwd"):
            raise ValueError(f"user {args.name!r} " + ("already exists; use passwd" if exists else "does not exist; use add"))
        password = ask(f"Password (at least {auth.MIN_PASSWORD} characters): ")
        if len(password) < auth.MIN_PASSWORD:  # say so before asking a second time
            raise ValueError(f"password has {len(password)} characters, needs at least {auth.MIN_PASSWORD}")
        if ask("Repeat: ") != password:
            raise ValueError("the two passwords differ")
        auth.set_user(args.file, args.name, password)
        return 0
    except ValueError as e:
        print(f"uikit_user: {e}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nuikit_user: cancelled, nothing changed", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
