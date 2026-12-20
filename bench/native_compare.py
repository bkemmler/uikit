#!/usr/bin/env python3
"""Messung R12.4: natives Anzeigeprogramm Slint gegen egui-Prototyp, am Katalog.

Aufruf:
    python3 bench/native_compare.py [--runs N] [--settle S]

Startet je Programm N-mal (Standard 3) `python3 catalog/app.py --native` mit UIKIT_NATIVE auf
das jeweilige Binary und misst:
  verbunden_s   Start der Python-Anwendung bis Log "renderer connected (native)"
  nativ_s       davon der Anteil des Anzeigeprogramms: "listening on" bis "renderer connected"
  fenster_s     Start bis sichtbares X11-Fenster des Programms (xdotool, nur mit DISPLAY;
                mit WAYLAND_DISPLAY nicht gemessen, dort startet winit unter Wayland: dann null)
  nativ_mb      PSS des Anzeigeprogramms nach S Sekunden Ruhe (Standard 3)
  gesamt_mb     PSS von Python-Anwendung + Anzeigeprogramm
Ergebnis: JSON je Lauf auf stdout, Mediane am Ende, alles in bench/native_compare.json.
Binaries vorher bauen:
    cargo build --release --manifest-path native/Cargo.toml
    cargo build --release --manifest-path native-egui/Cargo.toml
Nur Standardbibliothek.
"""
import argparse
import json
import os
import queue
import shutil
import signal
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

from run_bench import tree_memory_mb

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PROGRAMS = {
    "slint": ROOT / "native" / "target" / "release" / "uikit-native",
    "egui": ROOT / "native-egui" / "target" / "release" / "uikit-native-egui",
}
TIMEOUT = 30


def child_pid(parent, exe):
    """Kindprozess von parent, der exe ausfuehrt, oder None."""
    for p in Path("/proc").iterdir():
        if not p.name.isdigit():
            continue
        try:
            ppid = int((p / "stat").read_text().rsplit(")", 1)[1].split()[1])
            if ppid == parent and Path(os.readlink(p / "exe")) == exe:
                return int(p.name)
        except (OSError, IndexError, ValueError):
            pass
    return None


def window_seconds(pid, t0):
    """Sekunden ab t0, bis ein sichtbares X11-Fenster von pid da ist; None ohne X11/xdotool."""
    # winit prefers Wayland when WAYLAND_DISPLAY is set; xdotool would then wait TIMEOUT s for nothing
    if os.environ.get("WAYLAND_DISPLAY") or not os.environ.get("DISPLAY") or not shutil.which("xdotool"):
        return None
    try:
        subprocess.run(["xdotool", "search", "--sync", "--onlyvisible", "--pid", str(pid)],
                       capture_output=True, timeout=TIMEOUT, check=True)
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError):
        return None
    return round(time.time() - t0, 3)


def run_once(exe, settle):
    env = {**os.environ, "UIKIT_NATIVE": str(exe)}
    t0 = time.time()
    app = subprocess.Popen([sys.executable, str(ROOT / "catalog" / "app.py"), "--native"], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    lines = queue.Queue()
    log = []

    def read():
        for line in app.stderr:
            lines.put((time.time(), line))
            log.append(line)
    threading.Thread(target=read, daemon=True).start()
    result = {}
    try:
        listening = connected = None
        while connected is None:
            try:
                at, line = lines.get(timeout=max(0.1, TIMEOUT - (time.time() - t0)))
            except queue.Empty:
                return {"fehler": f"keine Verbindung nach {TIMEOUT} s", "log": "".join(log)[-1500:]}
            if "listening on" in line:
                listening = at
            elif "renderer connected (native)" in line:
                connected = at
            elif app.poll() is not None:
                return {"fehler": f"Anwendung endete mit {app.returncode}", "log": "".join(log)[-1500:]}
        result["verbunden_s"] = round(connected - t0, 3)
        result["nativ_s"] = round(connected - listening, 3) if listening else None
        pid = child_pid(app.pid, exe)
        if pid is None:
            return {"fehler": "Anzeigeprogramm nicht unter den Kindprozessen gefunden", **result}
        result["fenster_s"] = window_seconds(pid, t0)
        time.sleep(settle)
        if not Path(f"/proc/{pid}").exists():
            app.wait(10)
            return {"fehler": "Anzeigeprogramm endete vor der Speichermessung", **result, "log": "".join(log)[-1500:]}
        result["nativ_mb"], art = tree_memory_mb(pid)
        result["gesamt_mb"], _ = tree_memory_mb(app.pid)
        result["speicher_art"] = art
        try:
            os.kill(pid, signal.SIGTERM)  # wie Fenster schliessen: die Anwendung endet danach selbst
        except ProcessLookupError:
            pass
        return result
    finally:
        try:
            app.wait(10)
        except subprocess.TimeoutExpired:
            app.kill()
            app.wait()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--settle", type=float, default=3.0)
    args = ap.parse_args()
    results = {}
    for name, exe in PROGRAMS.items():
        if not exe.exists():
            results[name] = [{"fehler": f"{exe} fehlt (bauen, siehe --help)"}]
            print(f"{name}: {exe} fehlt", flush=True)
            continue
        results[name] = []
        for i in range(args.runs):
            r = run_once(exe, args.settle)
            results[name].append(r)
            print(f"{name} Lauf {i + 1}: {json.dumps(r, ensure_ascii=False)}", flush=True)
    print("\nMediane (nur fehlerfreie Laeufe):")
    for name, runs in results.items():
        good = [r for r in runs if "fehler" not in r]
        means = {k: round(statistics.median(r[k] for r in good), 3) if good and all(r[k] is not None for r in good) else None
                 for k in ("verbunden_s", "nativ_s", "fenster_s", "nativ_mb", "gesamt_mb")}
        print(f"  {name}: {len(good)}/{len(runs)} Laeufe, {json.dumps(means)}")
    out = HERE / "native_compare.json"
    out.write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Gespeichert: {out}")
    if any("fehler" in r for runs in results.values() for r in runs):
        sys.exit(1)


if __name__ == "__main__":
    main()
