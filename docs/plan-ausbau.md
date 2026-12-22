# Detailplanung Ausbau

Stand 2026-12-22, Version 0.4.0 (`d22e992`). Betrifft R5.7 (Go, Rust), R5.13 (mehrere Fenster, bearbeitbare Zellen)
und R7.6 (Klick-Tests, Druck/PDF). Empfehlungen angenommen am 2026-12-22; den Stand je Paket führt `REQUIREMENTS.md`,
Abschnitt 14.

## Überblick

| Paket | Thema | Wer braucht es | Empfehlung | Umfang (geschätzte Zeilen) |
|---|---|---|---|---|
| P0 | Fehler bei Listen in Listen | jede App mit Eingaben in verschachteltem `repeat` | sofort | 20 |
| P1 | Klick-Tests Web | wir selbst, vor P2 | bauen | 200 |
| P2 | Klickbare und bearbeitbare Zellen | Tasky G5 (mittel) | bauen, in zwei Stufen | 300 |
| P3 | Go-Bibliothek | Dashboard G1 (hoch) | bauen, ohne Login | 900 |
| P4 | Druck/PDF | niemand gemeldet | nur das Druck-CSS | 30 |
| P5 | Mehrere Fenster | Screenshot G5 (hoch, aber siehe unten) | nur dokumentieren und testen | 60 |
| P6 | Klick-Tests nativ | wir selbst | mit dem ersten nativen Teil von P2 | 100 |
| P7 | Rust-Bibliothek | niemand gemeldet | weiter zurückstellen | 0 |

Reihenfolge: P0 → P1 → P2 mit P6 → P3. P4 und P5 sind unabhängig und passen überall dazwischen.
P3 hängt an keinem anderen Paket und kann vorgezogen werden, wenn Dashboard zuerst drankommt.

Für alle Pakete gilt:
- `protocol` bleibt 1. Neue Felder sind optional, ältere Gegenstellen ignorieren sie.
- Eine neue Template-Eigenschaft berührt immer: `schema/template.schema.json`, `python/uikit/check.py` (falls eigene
  Regel), `web/uikit.js`, `native/src/main.rs`, Katalog (Python und PowerShell), `README.md`, bei Nachrichten
  `docs/protocol.md`.
- Rust baut und testet der Nutzer, denn `cargo` fehlt in der Sandbox. Go, Python, PowerShell und Firefox laufen dort.

---

## P0 Fehler: Eingaben in einer Liste in einer Liste

Bei der Planung gefunden und nachgestellt.

- **Fehler:** `may_write` (`python/uikit/app.py:139`) wertet nur den ersten `*` eines Pfads aus. Für `a.*.b.*.x` lehnt der
  Server die Änderung `a.0.b.0.x` ab, obwohl die Prüfung das Template annimmt und die README (Zeile 171) es zusagt.
  Die Eingabe steht dann im Fenster, kommt aber nie in der App an.
- **Lösung:** Pfad Segment für Segment vergleichen. Bei `*` muss der Index in der Liste an dieser Stelle existieren.
- **Test:** ein Fall in `tests/test_app.py` mit zwei Ebenen, dazu Index außerhalb der inneren Liste (abgelehnt).
- **PowerShell:** `Get-UikitWritablePath` (`uikit.psm1:167`) kennt `repeat` gar nicht. Nach dem Code werden dort schon
  Eingaben in einer einfachen Liste abgelehnt; ausgeführt wurde das nicht. Gleiche Lösung plus Fall in
  `tests/Test-UikitPowerShell.ps1`.

---

## P1 Klick-Tests Web

**Ziel:** Das, was heute in Klicklisten von Hand geprüft wird, läuft mit `python3 -m unittest discover tests`.

**Stand:** `tests/test_browser.py` öffnet den Katalog nur und liest die Konsole. `tools/readme_screenshots.py:72` hat
schon eine Fernsteuerung für Firefox (Marionette, nur Standardbibliothek).

**Nachgewiesen im Probelauf** (Firefox headless, Sandbox): Knopf klicken, Häkchen setzen, Text tippen und Tabellenzeile
wählen kommen in der App an.

**Lösung**
1. Klasse `Marionette` und `free_port` nach `tests/marionette.py` verschieben; `readme_screenshots.py` importiert sie von
   dort. Dazu `find`, `click`, `type` und `until(bedingung)`. Kein festes Warten, sondern Abfragen bis zur Frist.
2. Ein Firefox für die ganze Testklasse, je Test eine eigene `App` im selben Prozess. So prüft der Test direkt
   `app.get(...)` und die empfangenen Ereignisse.
3. Element-Suche über das vorhandene `data-uk` (die `id` im Template), nicht über Texte. Bei Eingabefeldern muss das innere
   Element angesprochen werden (`[data-uk="x"] wa-input`), der Rahmen nimmt keine Tasten an.

**Testfälle der ersten Fassung**

| Bereich | Fälle |
|---|---|
| Eingaben | Text, Auswahl, Häkchen; Pflichtfeld leer blockiert den Klick; `secret` landet nie im Zustand |
| Tabelle | wählen, Doppelklick, Sortieren, Kontextmenü, Pfeiltasten, Nachladen beim Rollen |
| Dialog | öffnen, Escape, Kürzel nur im offenen Dialog |
| `repeat` | Klick liefert `index`/`indexes`; Eingabe auf zwei Ebenen (sichert P0) |
| Verbindung | Server weg und wieder da: Hinweis erscheint und verschwindet |

**Risiken:** Nur Firefox wird geprüft, Chromium startet in der Sandbox nicht. Zeitabhängige Tests vermeidet `until`.

**Nicht geplant:** Bildvergleiche, Playwright oder Selenium (neue Abhängigkeit ohne Mehrwert für diese Fälle).

---

## P2 Klickbare und bearbeitbare Zellen

**Bedarf:** Tasky G5 will vor allem Klickbares in der Zeile: Häkchen „erledigt“, Prioritäts-Badge, Knopf bestätigen/erneut
öffnen. Text direkt in der Zelle ändern steht erst an zweiter Stelle. Umweg heute: Doppelklick, Kontextmenü, Werkzeugleiste.

### Format

Zwei neue Eigenschaften je Spalte und ein neues Ereignis der Tabelle:

```json
{"type": "table", "id": "tasks", "rows": "{tasks}", "row_key": "id", "on_edit": "task.edit",
 "columns": [
   {"key": "done",  "title": "Fertig", "edit": "checkbox"},
   {"key": "prio",  "title": "Prio",   "badges": {"hoch": "danger"}, "on_click": "task.prio"},
   {"key": "title", "title": "Aufgabe", "edit": "text"}
 ]}
```

| Ereignis | Daten |
|---|---|
| `on_click` der Spalte | `{row_key, key}` |
| `on_edit` der Tabelle | `{row_key, key, value}`; `value` ist `true`/`false` oder Text |

In einem `repeat` kommen wie bisher `index` und `indexes` dazu.

### Ablauf

Die Zelle schreibt **nicht** selbst in den Zustand. Die Anwendung bekommt das Ereignis, prüft den Wert und setzt ihn mit
`app.set`. Bei seitenweise geladenen Tabellen ruft sie `refresh_rows`.

Gründe:
- Funktioniert gleich für normale, seitenweise und Baumtabellen. Seitenweise Zeilen liegen gar nicht im Zustand.
- Nach dem Sortieren stimmt der Zeilenindex nicht mehr, der `row_key` schon.
- `may_write` bleibt unverändert, es entsteht kein neuer Schreibweg.

Folge: Lehnt die App ab, zeigt die Zelle wieder den alten Wert. Der Server prüft die Daten eines Ereignisses wie bisher nicht
gegen das Template. Das muss in der README stehen: Der Handler prüft `key` und `value` selbst.

### Stufe 1: Häkchen und Klick
- **Web** (`web/uikit.js:698`): Formatter liefert ein echtes `<input type="checkbox">` bzw. `<button>` mit
  Beschriftung aus dem Spaltentitel. `stopPropagation`, damit der Klick weder die Zeile wählt noch als Doppelklick zählt.
- **Nativ** (`native/src/main.rs:2143`, `cell`): `ui.checkbox` auf einer Kopie bzw. klickbares Badge; das Ergebnis wird wie
  `select` und `activate` gesammelt und nach der Tabelle gesendet.
- **Prüfung:** `edit` ohne `on_edit` ist ein Fehler; `edit` zusammen mit `badges` oder `on_click` ebenso.

### Stufe 2: Text
- Bedienung in beiden Darstellungen: ein Klick auf die Zelle oder F2 auf der gewählten Zeile öffnet das Feld. Enter und
  Verlassen übernehmen, Escape verwirft. Doppelklick auf eine Textzelle löst kein `on_activate` aus.
- **Web:** Tabulator bringt den Editor mit.
- **Größtes Risiko:** Jede Änderung an den Zeilen ruft `replaceData` auf (`web/uikit.js:648`) und schlösse das offene Feld.
  Lösung: Solange ein Feld offen ist, die neuen Zeilen zurückhalten und danach einspielen. Dafür ein eigener Klick-Test.
- **Nativ:** ein Feld `editing` (Tabelle, Zeilenschlüssel, Spalte, Text) in `Rt`.

### Tests
Klick-Tests für beide Stufen (P1), Prüfregeln in `test_check.py`, nativ über P6. Der Katalog bekommt in der Gerätetabelle je eine
Spalte pro Art.

**Nicht geplant:** Auswahlliste, Zahl und Datum in der Zelle, mehrere Zeilen zugleich bearbeiten, Einfügen aus Excel. `edit` ist
ein Text, weitere Arten lassen sich später ergänzen.

**Dabei miterledigen:** Das Schema nennt `visible` und `badges` der Spalten „web renderer only“; das native Programm kann beides.

---

## P3 Go-Bibliothek

**Bedarf:** Dashboard G1. Der Server ist ein einzelnes Go-Programm je System plus Docker und soll es bleiben. Damit hängt
Dashboard G3 zusammen: Die Browser-Erweiterung ruft von fremder Herkunft `/api/pair` und `/api/state` auf.

### Aufbau

| Teil | Entscheidung | Grund |
|---|---|---|
| Ort | `go.mod` und `assets.go` im Wurzelordner, Bibliothek in `go/uikit/` | `go:embed` kann nicht auf `../web` zugreifen; so entsteht keine Kopie |
| Dateien | `web/`, `themes/`, `schema/` eingebettet, zusammen knapp 6 MB | ein einzelnes Programm ohne Begleitdateien |
| WebSocket | eigene kleine Umsetzung wie in Python | keine Abhängigkeit; `proxy.golang.org` ist in der Sandbox gesperrt |
| Router | `app.Handler()` liefert ein `http.Handler` | das Programm behält seine eigenen Routen, damit entfällt G3 im Framework |
| Template-Prüfung | nur JSON, Formatversion und Elementtypen; voll mit `tools/uikit_check.py` beim Bauen | sonst müsste die ganze Prüfung in Go nachgebaut werden |
| Gleichzeitigkeit | ein Mutex wie `_lock`, Handler laufen je Verbindung | gleiches Verhalten wie Python |

Alternative zum eigenen WebSocket: `github.com/coder/websocket` (ISC, ohne eigene Abhängigkeiten). Sinnvoll, falls die eigene
Fassung im Betrieb Probleme macht. Dann muss der Paketserver freigegeben werden.

### Schnittstelle

```go
app, err := uikit.New(uikit.Options{Template: tmplFS, Path: "main.ui.json", State: state})
app.On("task.add", func(e uikit.Event) { app.Set("tasks", tasks) })
app.Rows("log", func(offset, count int, sort *uikit.Sort) (int, []any) { … })
mux.Handle("/", app.Handler())   // eigener Server
app.Run()                        // oder: selbst starten, Browser öffnen
```

Erste Fassung: `New`, `On`, `Rows`, `Get`, `Set`, `Update`, `Remove`, `Notify`, `RefreshRows`, `Focus`, `Download`,
`SetLang`, `SetMode`, `Handler`, `Start`, `URL`, `Run`, `Close`, Zugriffstoken.

Zustand als `map[string]any`. Beim Setzen läuft ein Wert einmal durch JSON, damit Go-Strukturen erlaubt sind und
niemand später am gemeinsamen Zustand vorbei ändert.

**Nicht in der ersten Fassung:** eigenes Login, `user_header` mit `me.*`, TLS, natives Programm, `window`, `choose_file`.
Dashboard ist eine reine Web-Anwendung. **Vor dem Bau zu klären:** Dashboard hat eine Anmeldung. Reicht es, wenn die App
`app.Handler()` selbst dahinterlegt, oder braucht sie Zustand je Benutzer? Im zweiten Fall kommt `me.*` dazu.

### Sicherheit
Pflicht ab der ersten Fassung, je mit Test: Herkunftsprüfung am WebSocket, Token-Vergleich in konstanter Zeit,
Größengrenze je Nachricht, Schreibschutz über `may_write` (inklusive P0), Download-Links einmalig und befristet.

### Schritte
1. Pfade und Schreibschutz mit Go-Tests (gleiche Fälle wie `test_app.py`).
2. WebSocket und Verbindungsablauf.
3. HTTP: eingebettete Dateien, Downloads, Token.
4. Katalog in Go unter `go/catalog/`.
5. `tests/test_go.py` wie `test_powershell.py`: startet den Go-Katalog und prüft ihn mit dem vorhandenen Testclient.
6. README-Abschnitt (Englisch), Go in Versionsregel R7.3 aufnehmen.

**Risiken**
- Wird eine dritte Bibliothek gepflegt, muss jede Protokolländerung dreimal umgesetzt werden. Gegenmittel ist der gemeinsame Test aus
  Schritt 5.
- Das Go-Modul lädt das ganze Repository samt Monaco aus dem Designer. Das kostet Downloadzeit, landet aber nicht im
  fertigen Programm.
- Ist das Repository privat, braucht Dashboard `GOPRIVATE` oder ein `replace` auf den lokalen Ordner.

---

## P4 Druck/PDF

**Bedarf:** keiner gemeldet. TaxMe erzeugt sein PDF selbst.

**Stand, gemessen:** Ein langes Fenster druckt aus Firefox genau **1 Seite**, der Rest fehlt. Ursache ist
`body { overflow: hidden }` mit fester Höhe (`web/uikit.css:4-10`). Mit aufgehobener Höhe wurden daraus **11 Seiten**.

**Lösung (klein)**
1. `@media print` in `web/uikit.css`: Höhen und Überlauf freigeben; Menü, Werkzeugleiste, Statusleiste und Meldungen ausblenden;
   Karten nicht über den Seitenumbruch teilen; helle Farben.
2. Tabulator-Option `printAsHtml`, damit alle geladenen Zeilen gedruckt werden, nicht nur die sichtbaren. Von einer seitenweise
   geladenen Tabelle fehlt alles, was noch nicht geladen ist. *Beim Bau ersetzt durch eine eigene Drucktabelle, siehe R14.5.*
3. Test: Firefox druckt über die Fernsteuerung in ein PDF, geprüft wird die Seitenzahl.

Ausgelöst wird der Druck mit Strg+P. Ein eigener Druckknopf (`app.print()`) kommt erst, wenn ihn ein Projekt braucht.

**Richtige Berichte** (Seitenzahlen, Kopfzeilen, alle Datensätze) erzeugt weiterhin die Anwendung und gibt sie mit
`app.download` aus, nativ mit `choose_file(mode="save")`. Das kommt als Hinweis in die README. Nativ gibt es keinen Fensterdruck.

---

## P5 Mehrere Fenster

**Bedarf:** nur Screenshot G5 (Steuerfenster, Editor, Tastenhilfe). Screenshot braucht aber auch die randlose Vollbildfläche aus G3,
und die ist dauerhaft ausgeschlossen (R1.2). Mehrere Fenster allein bringen Screenshot also nicht auf das Framework.

| Weg | Was | Bewertung |
|---|---|---|
| A | je Fenster eine eigene `App` im selben Prozess, nativ je ein `open_native()` | im Web im Probelauf bestätigt; Zustand ist getrennt |
| B | ein `App`-Objekt mit benannten Fenstern, Name im `hello`, je Verbindung ein Template | gemeinsamer Zustand; Eingriff in `load`, `_writable`, `_init_message`, `_targets` und in alle Bibliotheken |
| C | ein natives Programm mit mehreren Fenstern (egui Viewports) | größter Umbau, weil `Rt` alles für genau ein Fenster hält |

**Empfehlung: A, jetzt nur dokumentieren.**
1. README-Abschnitt „Several windows“: zweite `App`, `start()`, `open_native(on_exit=…)`, gemeinsame Werte in beide setzen,
   die Haupt-App läuft mit `run()` und schließt die anderen am Ende.
2. Ein Test mit zwei Apps: Ereignisse und Änderungen bleiben getrennt, das Schließen der einen lässt die andere laufen.
3. Vom Nutzer nativ zu prüfen: zwei Fenster gleichzeitig, Tray nur im Hauptfenster.

B erst, wenn ein Projekt Fenster mit vielen gemeinsamen Daten braucht. Dann ist das zugleich der Weg für mehrere Ansichten im Browser.
„Randlos“ und „nimmt nie den Fokus“ sind eigene kleine Fenster-Optionen und brauchen ebenfalls erst ein Projekt; unter Wayland
sind sie nur eingeschränkt möglich.

---

## P6 Klick-Tests nativ

**Stand:** `catalog_fits_the_window_on_every_tab` (`native/src/main.rs:2815`) zeichnet den Katalog schon ohne Fenster.

**Lösung:** `egui_kittest` (0.38, MIT/Apache, passend zu egui 0.38) nur als Entwicklungsabhängigkeit. Es findet Elemente über
ihre Beschriftung und klickt sie ohne Bildschirm. Als Gegenstelle dienen wie bisher die zwei Kanäle von `Rt`.

**Erste Fälle:** Knopf, Häkchen, Eingabe und dann Klick (Reihenfolge `change` vor `event`), Zeile wählen, Dialog mit Escape, danach die
Zellen aus P2.

**Alternative ohne neue Abhängigkeit:** Mausereignisse mit festen Koordinaten einspeisen. Bricht bei jeder Layoutänderung, daher
nicht empfohlen.

**Risiko:** Der Nutzer muss bauen und testen; Fehler laufen über eine Runde im Terminal. Elemente ohne Beschriftung sind nicht
auffindbar. Das wäre zugleich ein echter Fund für die Barrierefreiheit. `cargo deny` muss die neuen Pakete annehmen.

---

## P7 Rust-Bibliothek

**Empfehlung: nicht bauen.** Kein Projekt in den Gap-Dateien fragt danach, und jede weitere Bibliothek verteuert jede Protokolländerung.

**Auslöser:** Ein Rust-Projekt meldet es in seiner Gap-Datei.

**Dann so:** eigenes Paket `rust/uikit/` nach dem Muster der Go-Bibliothek (gleiche Funktionen, gleicher Test mit dem Katalog),
`tungstenite` und `serde_json` wie im nativen Programm, Webdateien mit `include_dir` oder einem Bauskript eingebettet. Vorher
klären, ob ein Rust-Projekt nicht besser direkt egui nutzt, statt über einen lokalen Server mit einem egui-Programm zu sprechen.

---

## Entscheidungen

| Nr. | Frage | Empfehlung |
|---|---|---|
| E1 | Reihenfolge | P0, P1, P2 mit P6, dann P3 |
| E2 | Zellen: Ereignis an die App oder direkt in den Zustand schreiben | Ereignis |
| E3 | Zellen: Umfang | Stufe 1 und 2, keine Auswahlliste |
| E4 | Go: WebSocket selbst oder Paket | selbst |
| E5 | Go: Login und Benutzerzustand | erst nach Blick in Dashboard entscheiden |
| E6 | Mehrere Fenster | Weg A, nur README und Test |
| E7 | Druck | nur CSS und `printAsHtml` |
| E8 | Rust | zurückgestellt lassen |

Alle wie empfohlen entschieden am 2026-12-22.
