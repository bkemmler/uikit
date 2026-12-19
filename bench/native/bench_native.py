"""Messprogramm R9.1, nativer Teil. Aufruf nur ueber ../run_bench.py.

Argumente: <t0 als Epoch-Sekunden> [manual]
Gibt eine Zeile 'RESULT {json}' aus. Im Modus 'manual' bleibt das Fenster offen (Pfeiltasten).
"""
import json
import sys
import time
from pathlib import Path

import slint

T0 = float(sys.argv[1])
MANUAL = len(sys.argv) > 2 and sys.argv[2] == "manual"
SWEEP_S = 3.0      # einmal durch die ganze Liste
STEPS = 300        # Auswahl-Schritte (simulierte Pfeiltaste)
STEP_S = 0.016

App = slint.load_file(Path(__file__).with_name("list.slint")).App


def stats(gaps_ms):
    g = sorted(gaps_ms)
    if not g:
        return {}
    return {
        "mittel_ms": round(sum(g) / len(g), 2),
        "p95_ms": round(g[int(len(g) * 0.95) - 1], 2),
        "max_ms": round(g[-1], 2),
        "n": len(g),
    }


def pss_mb():
    for line in Path("/proc/self/smaps_rollup").read_text().splitlines():
        if line.startswith("Pss:"):
            return round(int(line.split()[1]) / 1024, 1)
    return None


class Bench(App):
    def __init__(self):
        super().__init__()
        self.start_ms = None
        self.last = None
        self.phase = "settle"
        self.phase_t = None
        self.gaps = {"scroll": [], "auswahl": []}
        self.steps_done = 0

    @slint.callback
    def tick(self):
        now = time.time()
        if self.start_ms is None:
            # Erster Durchlauf der Ereignisschleife nach show(): auf etwa ein Bild genau.
            self.start_ms = round((now - T0) * 1000)
            self.phase_t = now
            if MANUAL:
                print(f"Start nach {self.start_ms} ms. Pfeiltasten/Bild auf/ab testen, Fenster schliessen zum Beenden.", flush=True)
        if MANUAL:
            return
        gap = (now - self.last) * 1000 if self.last else 0.0
        self.last = now
        el = now - self.phase_t

        if self.phase == "settle":
            if el > 1.0:
                self.phase, self.phase_t = "scroll", now
        elif self.phase == "scroll":
            # Laengere Luecken zwischen Ticks = Ereignisschleife war durch Zeichnen blockiert.
            self.gaps["scroll"].append(gap)
            total = self.rows * self.row_h - self.view_h
            self.vy = -min(1.0, el / SWEEP_S) * total
            if el > SWEEP_S:
                self.vy = 0
                self.current = 0
                self.phase, self.phase_t = "auswahl", now
        elif self.phase == "auswahl":
            self.gaps["auswahl"].append(gap)
            if el >= STEP_S:
                self.phase_t = now
                self.current = self.current + 1
                self.keep_visible()
                self.steps_done += 1
                if self.steps_done >= STEPS:
                    self.phase = "done"
                    print("RESULT " + json.dumps({
                        "start_ms": self.start_ms,
                        "speicher_mb": pss_mb(),
                        "scroll_blockade": stats(self.gaps["scroll"]),
                        "auswahl_blockade": stats(self.gaps["auswahl"]),
                    }), flush=True)
                    slint.quit_event_loop()


Bench().run()
