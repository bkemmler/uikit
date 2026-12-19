#!/usr/bin/env python3
"""Messung R9.1: Web (Chromium) gegen nativ (Slint), Liste mit 100.000 Zeilen.

Aufruf:
    python3 bench/run_bench.py web|native|both [--manual] [--runs N]
                               [--browser chromium] [--browser-arg ARG ...]

--manual   Fenster bleibt offen, Pfeiltasten/Bild auf/ab von Hand testen (kein Messlauf).
--runs     Anzahl Messlaeufe je Darstellung (Standard 3); ausgegeben wird jeder Lauf.
Ergebnis:  JSON je Lauf auf stdout und in bench/results.json.
Nur Standardbibliothek; der native Teil braucht bench/.venv mit dem Paket 'slint'.
"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENV_PY = HERE / ".venv" / "bin" / "python"


def tree_memory_mb(root_pid):
    """Speicher des Prozessbaums: PSS, wo lesbar, sonst RSS (dann eher zu hoch)."""
    children = {}
    for p in Path("/proc").iterdir():
        if p.name.isdigit():
            try:
                ppid = int((p / "stat").read_text().rsplit(")", 1)[1].split()[1])
                children.setdefault(ppid, []).append(int(p.name))
            except (OSError, IndexError, ValueError):
                pass
    todo, kb, exact = [root_pid], 0, True
    while todo:
        pid = todo.pop()
        todo += children.get(pid, [])
        try:
            for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines():
                if line.startswith("Pss:"):
                    kb += int(line.split()[1])
        except OSError:
            exact = False
            try:
                kb += int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * 4
            except OSError:
                pass
    return round(kb / 1024, 1), "PSS" if exact else "PSS+RSS gemischt"


def run_web(args):
    result = {}
    done = threading.Event()

    class Handler(SimpleHTTPRequestHandler):
        def do_POST(self):
            result.update(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(204)
            self.end_headers()
            done.set()

        def log_message(self, *a):
            pass

    # Nur localhost, zufaelliger freier Port
    srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(HERE / "web")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    profile = tempfile.mkdtemp(prefix="uikit-bench-")  # eigenes Profil = eigener, frischer Browserprozess
    url = f"http://127.0.0.1:{srv.server_port}/index.html?"
    url += "manual=1&" if args.manual else ""
    t0 = time.time()
    proc = subprocess.Popen(
        [args.browser, f"--app={url}t0={int(t0 * 1000)}", f"--user-data-dir={profile}",
         "--no-first-run", "--window-size=1000,700", *args.browser_arg],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if args.manual:
            proc.wait()
            return None
        if not done.wait(60):
            return {"fehler": "kein Ergebnis nach 60 s (Browser gestartet? Fenster sichtbar?)"}
        result["speicher_mb"], result["speicher_art"] = tree_memory_mb(proc.pid)
        return result
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
        srv.shutdown()
        shutil.rmtree(profile, ignore_errors=True)


def run_native(args):
    if not VENV_PY.exists():
        return {"fehler": f"{VENV_PY} fehlt: python3 -m venv bench/.venv, dann bench/.venv/bin/pip install --pre slint"}
    cmd = [str(VENV_PY), str(HERE / "native" / "bench_native.py"), repr(time.time())]
    if args.manual:
        subprocess.run(cmd + ["manual"])
        return None
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return {"fehler": "kein Ergebnis nach 60 s"}
    for line in out.stdout.splitlines():
        if line.startswith("RESULT "):
            return json.loads(line[7:])
    return {"fehler": (out.stderr or out.stdout).strip()[-1500:] or f"Exit-Code {out.returncode}"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", choices=["web", "native", "both"])
    ap.add_argument("--manual", action="store_true")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--browser", default="chromium")
    ap.add_argument("--browser-arg", action="append", default=[])
    args = ap.parse_args()

    results = {}
    for name, fn in (("web", run_web), ("native", run_native)):
        if args.target in (name, "both"):
            results[name] = []
            for i in range(1 if args.manual else args.runs):
                r = fn(args)
                if r is not None:
                    results[name].append(r)
                    print(f"{name} Lauf {i + 1}: {json.dumps(r, ensure_ascii=False)}", flush=True)
    if not args.manual:
        (HERE / "results.json").write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Gespeichert: {HERE / 'results.json'}")
        if any("fehler" in r for rs in results.values() for r in rs):
            sys.exit(1)


if __name__ == "__main__":
    main()
