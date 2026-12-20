# Requirements: uikit (Arbeitsname)

UI-Framework für alle künftigen Projekte mit grafischer Oberfläche. Ein Template, zwei
Darstellungen (Web und nativ), sprachneutrales Protokoll.

Status: ⬜ offen, 🔧 implementiert, ✅ getestet. Stand: 2026-12-19 (Ergebnis der Grill-Session).

## 1 Ziel und Umfang
- ⬜ R1.1 Standard für alle neuen Projekte mit grafischer Oberfläche, privat und beruflich.
- ⬜ R1.2 Ausgenommen: Terminal-/SSH-Werkzeuge und frei gezeichnete Oberflächen (3D, Video).
- ⬜ R1.3 Anwendungen sind datenzentriert (Formulare, Tabellen, Bäume, Dialoge, Dashboards).
- ⬜ R1.4 Mobil nur als Web im WebView; MyChecker und Kochen bleiben unverändert.
- ⬜ R1.5 Betrieb als lokales Einzelplatz-Werkzeug und als Dienst im LXC.
- ⬜ R1.6 Standard: keine eigene Benutzerverwaltung; Anmeldung und TLS macht der Reverse-Proxy. Ausnahme als Option: Abschnitt 11.

## 2 Template und Theme
- 🔧 R2.1 Template beschreibt die Oberfläche als JSON-Datei, zur Laufzeit geladen, ohne Neukompilieren. Format steht (`schema/template.schema.json`); Web-Darstellung lädt es zur Laufzeit (`web/uikit.js`), im echten Browser noch nicht angesehen.
- ✅ R2.2 JSON-Schema für das Template-Format (Prüfung und Eingabehilfe im Editor). Geprüft 2026-12-19 mit `tools/uikit_check.py` am Katalog.
- 🔧 R2.3 Template-Format trägt eine eigene Versionsnummer; ältere Templates bleiben ladbar. Feld `uikit: 1`; Regel für ältere Fassungen in `docs/protocol.md`.
- 🔧 R2.4 Keine Logik im Template: nur Datenfelder und Ereignisnamen. Im Format umgesetzt.
- 🔧 R2.5 Ausnahme zu R2.4: einfache Bedingungen für Sichtbar/Gesperrt. `visible`/`enabled`: `{pfad}`, `{!pfad}` oder Vergleich `eq`/`ne`.
- 🔧 R2.6 Eingabeprüfung (Pflichtfeld, Bereich, Muster) wird im Template beschrieben. Im Format (`required`, `min`, `max`, `min_length`, `max_length`, `pattern`, `message`); Prüfung macht die Darstellung. Web: Regeln in `web/core.js` (Selbsttest `tests/test_core.mjs` gelaufen 2026-12-19), Anzeige am Feld im Browser noch nicht angesehen.
- 🔧 R2.7 Gemeinsame Theme-Datei (Farben, Schriften, Abstände, Rundungen) für beide Darstellungen. `themes/default.theme.json` mit Schema; besteht die Schema-Prüfung.
- 🔧 R2.8 Hell- und Dunkel-Theme. Beide Paletten in der Theme-Datei.
- ⬜ R2.9 Grundlook beider Darstellungen sichtbar verwandt, nicht pixelgleich.
- 🔧 R2.10 Mehrsprachigkeit DE/EN. `@schlüssel` plus Sprachdateien; Prüfbefehl meldet fehlende Schlüssel je Sprache.
- ⬜ R2.11 Templates ändert nur der Entwickler (kein Endanwender-Editor, keine Rechteverwaltung).

## 3 Elemente (Version 1)
Alle Elemente sind im Template-Format beschrieben (Schritt 2). Stand 2026-12-19: ✅ heißt hier
bei Elementen für beide Darstellungen: vom Nutzer am Katalog im Browser und im nativen Fenster
angesehen ("alles passt"). Die nativen Grenzen der Version 0.1 stehen im README
("Native display program").
- ✅ R3.1 Fenster/Seite
- ✅ R3.2 Layout: Zeile, Spalte, Raster
  Bekannte Grenzen (Grill-Runde Layout 2026-12-20): Slint bricht eine Zeile nicht um; Slint-Tabelle dehnbar ab 100 px, Web fest 240 px; `grow` wirkt im Raster nicht (Web, Slint, egui); `padding` am Raster nur in Slint.
- ✅ R3.3 Tabs
- ✅ R3.4 Geteilte Fläche (Splitter); nativ Eigenbau, da in Slint nicht vorhanden
  ✅ egui (Grill-Runde Splitter 2026-12-20): Trenner 6 px mit der Maus ziehen, 10–90 %, Verhältnis bleibt bei Größenänderung und Tab-Wechsel bis zum nächsten `init`; kein Ereignis, keine Speicherung, keine Tastatur. `cargo test` 12/12 grün, vom Nutzer im Katalog geprüft 2026-12-20 („Trenner ok“, X11).
- ✅ R3.5 Text
- ✅ R3.6 Eingabefeld
- ✅ R3.7 Auswahlliste
- ✅ R3.8 Checkbox/Schalter
  ✅ egui (Grill-Runde Schalter 2026-12-20): eigener Schalter nach egui-Demo (Schiene mit gleitendem Knopf, an in `primary`, Text rechts, Klick auf Schalter oder Text, Leertaste, accesskit-Rolle Switch); Tooltip an Checkbox und Schalter mitgenommen (R3.29). Geprüft 2026-12-20: `cargo test` 17/17, Release-Build ok, Sichtprüfung im Katalog durch Nutzer ok (Expertenmodus schaltet, hell und dunkel, Tab+Leertaste, Tooltip an „Tab Web anzeigen“); Screenreader-Rolle ungeprüft.
- ✅ R3.9 Knopf; mit `validate: true` löst er nur aus, wenn alle Eingaben gültig sind.
- ✅ R3.10 Tabelle, virtuell (100.000 Zeilen), sortierbar, seitenweises Nachladen. Web: Tabulator, Seiten zu 100 Zeilen nacheinander beim Scrollen; Sprung ans Ende dauert entsprechend.
- ✅ R3.11 Baum (Web, angesehen 2026-12-19); zunächst "nur Web", nativ erst, wenn ncmd ihn verlangt (dann über Gap-Datei)
- ✅ R3.12 Menü/Werkzeugleiste
- ✅ R3.13 Dialog
- ✅ R3.14 Statuszeile
- ✅ R3.15 Meldung (Toast) Als Protokoll-Nachricht `notify`, kein Template-Element. Python: `app.notify`.
- ✅ R3.16 Nur Web: Chart (Chart.js 4.6.3, MIT). Angesehen 2026-12-19.
- ✅ R3.17 Nur Web: formatierter Text (eigene kleine Markdown-Teilmenge, keine Bibliothek). Angesehen 2026-12-19.
- ✅ R3.18 Nur Web: Einschub-Element für Sonderfälle (iframe mit Sandbox, nur http/https). Angesehen 2026-12-19.
- ✅ R3.19 Jedes Element ist im Katalog als "beide" oder "nur Web" markiert. Markierung `x-target` im Schema; `uikit_check.py --list-elements`, Selbsttest gelaufen 2026-12-19.
- ⬜ R3.20 Weitere Elemente nur, wenn ein Projekt sie braucht (über Gap-Datei, R8).
- 🔧 R3.21 Tabelle: farbige Marken je Zelle (`badges`, auch für Listen-Zellen). Aus NetWatcher-Lücke G5. Nur Web; nativ bleibt es Klartext. Regeln getestet (`tests/test_core.mjs`, `tests/test_check.py`) 2026-12-19, im Browser noch nicht angesehen.
- 🔧 R3.22 Tabelle: Spalten per Bedingung ein-/ausblenden (`visible` je Spalte), Spaltenwähler baut das Projekt aus Checkboxen. Aus G4. Nur Web; nativ wird die Spalte immer gezeigt. Im Browser noch nicht angesehen.
- 🔧 R3.23 Kachel (`stat`) mit großem Text und Beschriftung, optional anklickbar. Aus G11. Web und nativ. Nativ 2026-12-19 durch den Nutzer gebaut, `cargo test` 11 bestanden, Katalog nativ gestartet (Exit-Code 0, das Slint-Markup der Kachel übersetzt also). Sichtprüfung nativ und im Browser noch nicht bestätigt.
- 🔧 R3.24 Chart: Stufenlinie (`stepped`) und eigene Beschriftung der Y-Achse (`y_labels`). Aus G9. Nur Web. Im Browser noch nicht angesehen.
- 🔧 R3.25 Eingabefeld mit Vorschlagsliste (`suggestions`), freie Eingabe bleibt erlaubt. Aus G10. Nur Web; nativ ohne Vorschläge. Filterregel getestet 2026-12-19, im Browser noch nicht angesehen.
- ✅ R3.26 Kachel (`stat`) als aktiv markieren (`active`, Bedingung wie `visible`; nur lesend, die Anwendung setzt sie). Aus G12. Web und nativ. Check-Test und Rust-Markup-Test; vom Nutzer im Browser und nativ geprüft 2026-12-19.
- ✅ R3.27 Einzelnen Tab per Bedingung aus-/einblenden oder sperren (`visible`, `enabled` am `tab`). Wird der aktive Tab ausgeblendet, springt die Ansicht auf den ersten sichtbaren. Aus G13. Nur Web; nativ werden beide ignoriert (Slints `Tab` kennt nur `title`). Check-Test; vom Nutzer im Browser geprüft 2026-12-19 (Katalog: Häkchen "Tab Web anzeigen").
- ✅ R3.28 Nativ: Fensterinhalt und Dialoginhalt scrollen, wenn sie nicht passen; `grow` füllt weiter den freien Platz, wenn alles passt. Web scrollt schon.
- ✅ R3.29 `tooltip` (Text, `@key`, `{pfad}`) an `button`, `input`, `select`, `checkbox`, `switch`, `stat`, `text`. Web als `title`; nativ (egui) an `button`, `checkbox`, `switch`, an den übrigen noch ignoriert.
- ✅ R3.30 `error` an `input` und `select`: nicht leer → rot unter dem Feld, Feld ungültig markiert. Die eigene Prüfung des Felds (`required`, `pattern`, …) hat Vorrang. Blockiert `validate: true` nicht; die Anwendung leert es selbst. Web und nativ.
- ✅ R3.31 Dialog-Tasten: Esc schließt wie ✕ (sendet `close`). `default: true` an einem Button: Enter in einem einzeiligen Feld desselben Fensters oder Dialogs löst ihn aus (mit `validate`); `on_submit` am Feld hat Vorrang. Web und nativ.
- ✅ R3.32 `shortcut` (z. B. `"Ctrl+S"`) an `button` und Menüeintrag: löst denselben Klick aus (mit `validate`), nur wenn sichtbar und aktiv; bei offenem Dialog nur dessen Shortcuts. Erlaubt: `Ctrl`/`Alt`/`Shift` + Buchstabe, Ziffer, `F1`–`F12`, `Delete`, `Enter`; ohne Modifier nur `F1`–`F12` und `Delete`; `Ctrl` = ⌘ auf macOS. Der Check meldet doppelte Shortcuts. Das Menü zeigt den Shortcut. Web und nativ.
  R3.28–R3.32 geprüft 2026-12-19: `cargo test` (13 grün), Python- und Node-Tests grün, Katalog nativ und im Browser vom Nutzer durchgesehen. Nur unter Linux; macOS (⌘) ungeprüft.
  ✅ egui (Grill-Runde Tastenkürzel 2026-12-20): Kürzel werden beim Zeichnen geprüft, also nur für gezeigte Buttons (offener Tab, sichtbare Eltern); `enabled` zählt auch von den Eltern. Menüeinträge jeden Frame, auch bei zugeklapptem Menü, Kürzel rechts im Eintrag. Offener Dialog: nur seine Kürzel. Modifier exakt, sonst Tastenposition wie im Web; Delete bleibt im fokussierten Textfeld. Geprüft 2026-12-20 (X11): `cargo test` 15/15, Sichtprüfung im Katalog ok (F1, Ctrl+Q, Ctrl+S, Delete, Menüanzeige); F5 per Diagnose-Ausgabe belegt (Toolbar-Button löst bei jedem Druck aus) und „reloaded …“ in der Statusleiste gesehen.
- ✅ R3.33 `live: true` am `input`: Änderung und `on_change` schon beim Tippen, gedrosselt auf etwa 150 ms. Web und nativ.
- ✅ R3.34 Tabelle scrollt zur ausgewählten Zeile, wenn die Anwendung `selected` ändert. Immer an, keine neue Eigenschaft. Web und nativ (nativ nicht bei `paged`).
- ✅ R3.35 Neues Element `progress`: `value` 0–100, leer/`null` = unbestimmt (läuft), optional `label`. Nur lesend (wird nicht vom Renderer beschrieben). Web und nativ.
- ✅ R3.36 Geheimfeld: `secret: true` am `input` (Pflicht `id`, kein `value`). Inhalt nie im Zustand; geht nur mit Events desselben Fensters/Dialogs als `data.secrets.<id>` mit; danach und beim Schließen des Dialogs geleert. Aus TaxMe G7. Web und nativ.
- ✅ R3.37 `on_focus` an `input` und `select`: Event ohne Daten, wenn das Feld den Fokus bekommt. Aus TaxMe G5. Web und nativ.
- ✅ R3.38 `title` an `column` und `grid`: Karte mit Rahmen und Überschrift; ohne `title` unverändert. Aus TaxMe G12. Web und nativ.
- ✅ R3.39 `context_menu` an `table` (Einträge wie im Menü): Rechtsklick wählt die Zeile und öffnet das Menü; `on_click` bekommt `{row_key}`. Aus Clipboard G6. Web und nativ.
  ✅ egui (Grill-Runde Kontextmenü 2026-12-20): wie im Web (Trennlinie, `enabled`, Untermenü, keine Kürzel), dazu `visible` wie im Hauptmenü (im Web seit R3.41). Rechtsklick wählt die Zeile, nur auf Zeilen; gilt auch für seitenweise geladene Tabellen. Geprüft 2026-12-20 (X11): `cargo test` 16/16, Sichtprüfung im Katalog ok (Menü erscheint, Zeile gewählt, „Öffnen“ in der Statusleiste, „Ping“ grau ohne `form.active`, das im Katalog anfangs `true` ist).
- ✅ R3.40 Neues Element `image`: `src` Data-URL (PNG/JPEG, meist `{pfad}`), optional `width`, `height`, `fit` (`contain`/`cover`). Keine Bilder in Tabellenzellen. Aus Clipboard G4, Screenshot G2. Web und nativ.
  ✅ egui (Grill-Runde Bilder 2026-12-20): Dekodieren wie in native/ (`image` png/jpeg, `data-encoding`), nur bei neuer Quelle, als Textur gemerkt. Größe und `fit` wie `object-fit` im Web (eine Seite gegeben: Seitenverhältnis). Falsche Quelle: leere Box, Hinweis auf stderr. `alt` an accesskit, ungeprüft. Geprüft 2026-12-20 (X11): „licenses ok“, `cargo test` 17/17, Screenshot des Über-Dialogs zeigt das Logo 48×48 neben dem Text; `cover` und falsche Quelle nur per Unit-Test.
- ✅ R3.41 `visible` an Menüeinträgen (Hauptmenü und Kontextmenü der Tabelle), z. B. `{"path": "me.role", "eq": "admin"}`; ein verborgener Eintrag löst auch sein Kürzel nicht aus. Aus MyTasks G9. Web neu, nativ war schon da. Paket E1 (Grill-Runde 2026-12-20). R3.41–R3.44 im Browser geprüft 2026-12-20 („Im Browser passt alles“).
- ✅ R3.42 Eingabearten `time` (`HH:MM`) und `datetime` (`YYYY-MM-DDTHH:MM`, Ortszeit) als Text im Zustand. Web: Browser-Auswahl; nativ: Textfeld mit dem Format als Hinweis (wie `date`). `color` später. Aus MyTasks G6.
- ✅ R3.43 `grid` folgt der Fensterbreite: höchstens `columns` Spalten, weniger, sobald eine Spalte schmaler als 10rem würde (Telefon: eine). Nur Web sichtbar, nativ unverändert. Aus MyTasks G4, Dashboard G8.
- ✅ R3.44 `variant` an `stat`: `neutral` (Standard), `primary`, `success`, `warning`, `danger` oder `{pfad}`, damit die Anwendung entscheidet (z. B. rot nur bei Anzahl > 0); Unbekanntes wie `neutral`. Rand und Zahl in der Farbe; eine aktive Kachel bekommt einen hellen Hintergrund ihrer Farbe statt des festen primary-Rands. Aus NetWatcher G17. Web und nativ. Nativ geprüft 2026-12-20: `cargo test` 18/18, Sichtprüfung im Katalog ok (Kachel „Geräte“ grün, Klick tönt). Web geprüft 2026-12-20.
- ✅ R3.45 Liste `keys` an `window` und `dialog`: `{"key": "Alt+1", "on_key": "pick", "data": {...}, "enabled": bedingung}` für Kürzel ohne Knopf. Tasten wie bei `shortcut` (R3.32), dazu `Escape`, Pfeile, `PageUp`/`PageDown` und `Tab` mit Modifier. Ist ein Dialog offen, gelten nur seine `keys`. Die Prüfung meldet doppelte Kürzel, auch gegen Knopf-Kürzel, und warnt bei `Ctrl+N`/`Ctrl+T`/`Ctrl+W`/`Ctrl+Tab` („kommt im Web nicht an“). Web und nativ. Paket D, aus Clipboard. Geprüft 2026-12-20: Tests (Python, node, cargo), Katalog nativ unter X11 (Alt+1/Alt+2).
- ✅ R3.46 `navigates: "<tabellen-id>"` an `input`: Hoch/Runter und PageUp/PageDown im Feld bewegen die Auswahl der Tabelle, der Fokus bleibt im Feld; Enter bleibt `on_submit`. Web und nativ. Paket D, aus Clipboard. Geprüft 2026-12-20: cargo-Test, Katalog nativ (Suchfeld im Geräte-Tab). Grenze: in `paged`-Tabellen nur geladene Zeilen, ohne Scrollen.
- 🔧 R3.47 `window` bekommt `on_blur` (Fenster verliert den Fokus), `on_close` und `hidden`. Mit `on_close` beendet ✕ das Programm nicht mehr, sondern schickt das Ereignis mit `data.geometry`; die App entscheidet (z. B. verstecken). Ohne `on_close` bleibt alles wie bisher. `hidden: true` startet das native Fenster unsichtbar bis `app.window(visible=True)`. Web: nur `on_blur`, `on_close` und `hidden` werden ignoriert. Paket D, aus Clipboard. Stand 2026-12-20: `on_blur` nativ im Katalog geprüft; `on_close` und `hidden` gebaut, aber noch in keinem Fenster ausprobiert (der Katalog nutzt beide nicht).
- ✅ R3.48 Element `tray` (nur nativ unter Linux, über `ksni`): `icon` (PNG-Data-URL oder `{pfad}`), `tooltip`, `on_click`, `items` wie Menüeinträge. Neu `checked` (Bedingung) an Menüeinträgen, im Tray und im Hauptmenü. Keine Tray-Nachrichten, kein Tray unter macOS/Windows (R5.13). Web ignoriert `tray`. PowerShell bekommt die Template-Teile, nicht `app.window`. Paket D, aus Clipboard. Geprüft 2026-12-20: Katalog-Tray unter X11 (Icon, Tooltip, Fenster zeigen, Haken bei Hell/dunkel im Tray und Hauptmenü, Beenden). ksni mit async-io statt tokio.
- ✅ R3.49 Element `repeat`: `{"type": "repeat", "items": "{liste}", "children": [genau ein Kind]}`, `gap`/`padding` wie `column`. Das Kind wird je Listeneintrag gezeichnet, untereinander. `{.feld}` und `{.}` binden relativ zum Eintrag; `change` kommt mit vollem Pfad (`liste.2.feld`). Ereignisse aus einem Eintrag bekommen `data.index`. Die App ändert die Liste per `app.set`; neu aufgebaut wird nur bei geänderter Länge (Zuordnung über die Position, ein Fokus darin geht dabei verloren). Im Eintrag erlaubt: `row`, `column`, `grid`, `text`, `input` (ohne `secret`), `select`, `checkbox`, `switch`, `button`, `stat`, `progress`, `image`; kein `repeat` im `repeat`. Die Prüfung meldet `{.x}` außerhalb, `items` ohne Bindung und verbotene Elemente; mit `--state` Warnung, wenn `items` keine Liste ist. Designer: die Vorschau zeigt die Einträge aus den Testdaten, keine Änderung nötig. Protokoll bleibt v1. Web und nativ. Paket E2 (Grill-Runden 2026-12-20), aus TaxMe G4. Web, Prüfung, Bibliothek und nativ umgesetzt. Geprüft 2026-12-20: Tests (Python 99, node 14, cargo 24), Kontakte-Karte im Katalog web und nativ vom Nutzer angesehen.
- ✅ R3.50 `align` (`start`, `center`, `end`) an `input` und `text` richtet den Text aus, z. B. Beträge rechtsbündig. Spalten-`align` in Tabellen gibt es web und nativ schon. Kein Zahlenformat (von TaxMe nicht mehr verlangt). Web und nativ. Paket E2, aus TaxMe G14. Web, Prüfung, Bibliothek und nativ umgesetzt. Geprüft 2026-12-20: cargo-Test, Beträge der Kontakte-Karte web und nativ vom Nutzer angesehen.
- ✅ R3.51 `width` an `dialog` (ganze Pixel, mindestens 200, höchstens Fensterbreite; ohne Angabe wie bisher) und `rows` an `input` (1–30, nur bei `kind: "multiline"`, sonst Fehler in der Prüfung; ohne Angabe wie bisher, kein Mitwachsen). Protokoll und Template bleiben v1. Web und nativ. Paket E3 (Grill-Runde 2026-12-20), aus Tasky G15. Web, Prüfung (Test grün) und nativ umgesetzt; Katalog: Info-Dialog 560 px, Notizfeld 6 Zeilen. `cargo test` 25/25 grün (2026-12-20). Release-Build ok; Katalog web und nativ vom Nutzer angesehen 2026-12-20.
- 🔧 R3.52 (Web 🔧, nativ 🔧) `repeat` im `repeat`: `{.x}` gilt immer für den innersten Eintrag, der innere holt seine Liste mit `items: "{.liste}"`. Ereignisse aus einem Eintrag bekommen neben `data.index` (innerster Index) `data.indexes` mit allen Ebenen, außen zuerst. Tabelle, Tabs und Dialog bleiben im Eintrag verboten. Neuaufbau bei geänderter Länge bleibt; README sagt genauer: getippter Text wird vor einem Klick übernommen, Fokus und Text gehen nur bei einer Längenänderung von außen während der Eingabe verloren. Web und nativ. Paket E4 (Grill-Runden 2026-12-20), aus TaxMe G4 (Objekt in Anlage V mit § 82b-Einträgen).
- 🔧 R3.53 (Web 🔧, nativ 🔧) Baumtabelle: `tree: true` an `table`; Zeilen dürfen `children` haben, die erste Spalte wird eingerückt und hat ein Auf-/Zuklapp-Symbol. Anfangs alles zugeklappt; offene Knoten merkt sich der Renderer (auch über neue Zeilen hinweg, solange ihr `row_key` bleibt), nicht der Zustand. `row_key` über alle Ebenen eindeutig; `selected`, `on_select`, `on_activate`, `context_menu` wie bisher. Sortieren macht wie immer die App (`on_sort`), auch die `children`. Nicht mit `paged` (Prüfung meldet es). Das Element `tree` bleibt unverändert. Web (Tabulator `dataTree`) und nativ. Paket E4, aus TaxMe G13 (Belegansicht mit 4 Spalten).
- 🔧 R3.54 `richtext` nativ: dieselbe Markdown-Teilmenge wie im Web (`#`–`###`, Absätze, `-`-Listen, fett, kursiv, Code, Links im Standardbrowser), eigener Parser in Rust mit Test wie im JS. Paket E4, aus TaxMe G15.
- 🔧 R3.55 Datumsauswahl nativ: `kind: "date"` bekommt einen Kalender-Button neben dem Textfeld (egui_extras `datepicker`, neue Abhängigkeit `jiff` statt des vereinbarten `chrono`, weil egui_extras 0.38 darauf baut); Tippen bleibt möglich. Leer oder ungültig: Kalender öffnet beim heutigen Tag; gesetzt wird erst mit „Save“ nach dem Klick auf einen Tag (egui_extras kennt kein Setzen beim Tagesklick, Beschriftung englisch), ISO `YYYY-MM-DD`, gleiches Event wie beim Tippen. Woche beginnt Montag. `time`/`datetime` ohne Auswahl. Paket E4, aus TaxMe G16.

## 4 Darstellungen
- ✅ R4.1 Web-Darstellung läuft im Browser (kein eigenes Webview-Fenster). Katalog vom Nutzer im Browser angesehen 2026-12-19.
- ✅ R4.2 Web-Bausteine: Web Awesome (kostenloser Kern) plus freie Tabellen-Bibliothek, keine Bezahlversion. Web Awesome 3.16.0, Tabulator 6.7.1, Chart.js 4.6.3, alle MIT. Angesehen 2026-12-19.
- 🔧 R4.3 Web-Darstellung läuft ohne CDN, alle Dateien lokal ausgeliefert. Bibliotheken liegen unter `web/vendor/`; im Browser (Netzwerk-Ansicht) noch nicht gegengeprüft.
- ✅ R4.4 Natives Anzeigeprogramm als eigenständiger Prozess; Technik Slint (durch R9.1 bestätigt). Katalog nativ gelaufen 2026-12-19 (verbunden, Exit-Code 0), Reiter "Eingaben" per Screenshot gesehen. Rust + Slint (Entscheidung 2026-12-19), `native/`. Erster Build durch den Nutzer 2026-12-19 (cargo 1.100.1) ohne Änderung am Quelltext durchgelaufen; `uikit-native --help` läuft. `cargo test` 2026-12-19: 10 Tests bestanden. Technik abgelöst durch R12 (2026-12-20): `native/` ist jetzt das egui-Programm `uikit-native`, das Slint-Programm ist gelöscht.
- ✅ R4.5 Natives Programm verweigert den Start bei "nur Web"-Elementen und listet sie auf. Python-Seite (`tests/test_native.py`) und Rust-Seite (`cargo test`, `lists_what_it_cannot_show`) getestet 2026-12-19; der Rust-Test ging mit dem Slint-Programm, im egui-Programm gibt es keinen eigenen. Der Programmabbruch mit Exit-Code 2 selbst wurde nicht ausgelöst, weil die Bibliothek solche Templates schon vorher ablehnt.
- ✅ R4.6 Natives Programm zuerst nur für Linux; Windows/macOS per automatischem Build bei Bedarf. Unter Linux gebaut und gelaufen 2026-12-19; kein automatischer Build eingerichtet (noch kein Bedarf).
- ⬜ R4.7 Web oder nativ wird je Projekt bei der Entwicklung fest verdrahtet (kein Anwender-Schalter).

## 5 Protokoll und Sprachbibliotheken
- ✅ R5.1 Ein JSON-Protokoll über WebSocket für beide Darstellungen: Zustand hin, Ereignisse zurück. Web und nativ laufen gegen dieselbe Python-Bibliothek (Katalog in beiden Darstellungen bedient 2026-12-19).
- ✅ R5.2 Nach dem Erstzustand werden nur Änderungen übertragen. Nachricht `patch`; `tests/test_app.py` und `tests/test_core.mjs` gelaufen 2026-12-19.
- ✅ R5.3 Protokoll trägt eine Versionsnummer und ist dokumentiert (sprachneutral). `docs/protocol.md`, Version 1; falsche Version wird abgelehnt (Test gelaufen 2026-12-19).
- ✅ R5.4 Lokal: Bindung an localhost plus Zugriffstoken. Zusätzlich Origin-Prüfung; Token steht nie im Log. `tests/test_app.py` gelaufen 2026-12-19.
- ✅ R5.5 Bibliothek für Python. `python/uikit/app.py`, nur Standardbibliothek; `tests/test_app.py` (15 Tests) und `tests/test_catalog.py` (3 Tests) gelaufen 2026-12-19.
- 🔧 R5.6 Bibliothek für PowerShell 7. `powershell/uikit/uikit.psm1`, nur .NET-Bordmittel (HttpListener); `tests/Test-UikitPowerShell.ps1` (65 Prüfungen) und `tests/test_powershell.py` (3 Tests, Katalog über PowerShell mit dem Python-Testclient) gelaufen 2026-12-19 auf Linux. Offen: Windows, macOS, Sichtprüfung im Browser und mit dem nativen Programm.
- ⬜ R5.7 Go und Rust zurückgestellt, bis ein Projekt sie braucht.
- ✅ R5.8 `app.download(daten, name, mime)` aus einem Handler: Browser speichert die Datei. Einmal-URL, kurzlebig (60 s), an die Sitzung gebunden. Nur Web; beim nativen Programm Warnung im Log, nichts passiert. Aus G7. Nur Python.
- ✅ R5.9 `@app.route(pfad, methods, public)`: eigene HTTP-Routen neben der Oberfläche, nur feste Pfade. Feste Pfade des Frameworks haben Vorrang (Anmeldung wirft Fehler). `public=True`: keine Prüfung durch die Bibliothek (Handler prüft z. B. selbst ein Bearer-Token); sonst Login-Cookie (mit Login-Option) bzw. App-Token als `Authorization: Bearer`. Aus G14. Nur Python.
- ✅ R5.10 `app.focus(id)`: setzt den Fokus auf ein Element. Web alle Elemente; nativ nur Eingabefelder. Nur Python.
- ✅ R5.11 `app.choose_file(event, mode, filters, name)`: Dateiauswahl des Betriebssystems (`open`, `save`, `folder`) im nativen Programm (Rust `rfd`); Ergebnis als Event `{path}` bzw. `{path: null}` bei Abbruch. Im Web nur Warnung im Log. Aus TaxMe G1. Nur Python.
  ✅ egui (Grill-Runde Dateidialog 2026-12-20): rfd 0.15 über das XDG-Portal wie im Slint-Programm, blockiert das Fenster; ohne Portal kommt `{path: null}`. `cargo deny` „licenses ok“, `cargo test` 14/14 grün, vom Nutzer im Katalog geprüft 2026-12-20 („Dateidialog ok“, X11: Dialog, Filter, Pfad kommt an, Abbrechen). `save` und `folder` bleiben ungeprüft (Katalog nutzt sie nicht).
- ✅ R5.12 Reserviertes Event `uikit.disconnect` mit `{renderer}`, wenn eine Verbindung endet; `app.user` ist gesetzt (Login-Option). Aus TaxMe G8. Nur Python. Seit R5.16 auch mit `user`.
- ⬜ R5.13 Später: aus Paket D mehrere Fenster, Tray-Nachrichten, Tray unter macOS/Windows, Mausposition außerhalb X11; und der Rest von Paket E (Deep Links G3, bearbeitbare Zellen G5, freie Farben G7 und Eingabeart `color`, Enter im mehrzeiligen Feld G10, PWA G11, Pfad-Parameter G12, schmale Fenster bei `split` und `table` G4, Kürzel ohne Modifier G14 aus MyTasks/Tasky; Wiederholung G8 ist R3.49; Mehrfachbearbeitung; aus TaxMe: Datei öffnen im Web G1 (dort ginge nur Hochladen des Inhalts, kein Pfad), Tabelle/Tabs/Dialog in einem `repeat`-Eintrag G4, Zeilenumbruch in Tabellenzellen G15 (web und nativ abgeschnitten), Tooltips nativ an input/select/text/stat G9; Gruppen G4 sind R3.49/R3.52, Baumtabelle G13 R3.53, formatierter Text nativ G15 R3.54, Datum G16 R3.55; das Zahlenformat aus G14 fällt weg, TaxMe hat G14 mit R3.50 geschlossen). Nie: frei gezeichnete Flächen und Overlays (R1.2).
- ✅ R5.14 Zustand je Nutzer: Mit Login-Option oder `user_header` gehört der Pfad `me.` (z. B. `me.filter`, `me.role`) jedem Nutzer selbst (je Nutzer, nicht je Tab); `state["me"]` sind die Startwerte. Renderer sehen ihn eingemischt, Templates nutzen `{me.…}` auch in `visible`/`enabled`. `app.get/set/update/remove` auf `me.…` treffen im Handler den auslösenden Nutzer, außerhalb nur mit `user="name"` (sonst ValueError). Ohne Nutzer ist `me` ein normaler Pfad. Aus MyTasks G1. Nur Python; nativ hat einen Nutzer.
- ✅ R5.15 Verhaltensänderung: `notify`, `set_lang` und `refresh_rows` gehen im Handler nur an den auslösenden Nutzer (ohne Login: an alle wie bisher), außerhalb an alle. `set_lang` merkt die Sprache je Nutzer.
- ✅ R5.16 Reserviertes Event `uikit.connect` mit `{renderer, user}`, sobald ein Fenster verbunden ist und sein erstes Bild hat; Gegenstück zu `uikit.disconnect`, das jetzt auch `user` bekommt. Typisch: `app.set("me.role", …)`. Renderer dürfen beide nicht senden. R5.14–R5.16 und R11.13–R11.14 geprüft 2026-12-20 mit `tests/test_users.py` und `tests/test_app.py` (94 Tests grün).
- 🔧 R5.17 `app.window(visible=, focus=, position=(x, y) | "pointer", size=(w, h), on_top=)` steuert das native Fenster, ohne die Sitzung zu beenden; das Fenster bleibt ganz auf dem Bildschirm. `uikit.connect` bringt `geometry` `{x, y, width, height}` mit. Wayland: Position, „pointer“ und `focus` wirken nicht (einmal Hinweis im Log). Web ignoriert den Aufruf. Nur Python. Paket D (Grill-Runden 2026-12-20), aus Clipboard G1. Kein globales Tastenkürzel: die Desktop-Umgebung ruft eine eigene Route der App auf (README-Beispiel). Stand 2026-12-20: unter X11 geprüft (Alt+1 zur Maus, Alt+2 verstecken/zeigen mit Fokus); offen: das native Programm schickt `geometry` beim Verbinden noch nicht (beim `hello` gibt es noch kein Fenster), Wayland ungeprüft.
  Prototyp zuerst: verstecken und wieder zeigen unter X11; klappt es nicht, wird `visible=False` zu „minimieren“. Geprüft 2026-12-20 mit `native/examples/hide.rs` unter X11: verstecken und zeigen klappt (nach 3,1 s zurück, `logic()` läuft auch versteckt), ✕ mit `CancelClose` versteckt statt zu beenden (4 Runden). Kein Rückfall nötig.
- ✅ R5.18 `app.logout(name)` beendet alle Sitzungen eines Benutzers (Login-Option mit Datei oder Prüffunktion) und gibt ihre Anzahl zurück; seine offenen Verbindungen bekommen sofort `error logged_out` und werden getrennt, andere bleiben. Ohne Login-Option ohne Wirkung. Für Löschen, Sperren und Passwort-Reset in der App. Die Benutzerdatei wird nicht überwacht (Änderung greift wie bisher beim nächsten Zugriff). Nur Python. Paket E3 (Grill-Runde 2026-12-20), aus Tasky G13. Geprüft 2026-12-20: `tests/test_users.py` (zwei Fenster von anna bekommen `logged_out`, ben bleibt verbunden; 101 Python-Tests grün).

## 6 Designer
- ✅ R6.1 Designer als Web-Anwendung (läuft unter Linux und macOS). `python3 designer/app.py <template>`; Server getestet (`tests/test_designer.py`, 10 Tests), Sichtprüfung im Browser unter Linux durch den Nutzer bestanden 2026-12-19. macOS nicht geprüft.
- ✅ R6.2 Stufe 1: Texteditor mit Schema-Hilfe, eingebettete Web-Live-Vorschau, Testdaten. Editor: Monaco 0.58.0 lokal (Entscheidung 2026-12-19 statt einfachem Textfeld). Entwurf wird ohne Speichern geprüft und angezeigt; Sichtprüfung durch den Nutzer bestanden 2026-12-19.
- 🔧 R6.3 Stufe 1: native Vorschau als zweites Fenster. Knopf "Native preview" und `POST /api/native`; Server-Teil getestet (`tests/test_native.py`, 2026-12-19); im Designer am Katalog geprüft (Ablehnung wegen Nur-Web-Elementen). Ein Vorschaufenster aus dem Designer mit einem Template ohne Nur-Web-Elemente ist noch nicht gesehen.
- ✅ R6.4 Designer warnt beim Einfügen von "nur Web"-Elementen. Als Hinweis in der Problemliste und im Text; Server-Teil getestet, Sichtprüfung am Katalog durch den Nutzer bestanden 2026-12-19.
- ⬜ R6.5 Stufe 2: Drag-and-drop mit Eigenschaften-Panel, erst nach zwei laufenden Projekten.

## 7 Test und Auslieferung
- ✅ R7.1 Katalog-Anwendung zeigt jedes Element einmal, in beiden Darstellungen. Web: `python3 catalog/app.py`, Abläufe über `tests/test_catalog.py` geprüft, im Browser angesehen 2026-12-19. Nativ: `python3 catalog/app.py --native` (ohne den Nur-Web-Reiter), Sichtprüfung durch den Nutzer bestanden 2026-12-19 (Eingaben, Tabellen, Trenner, Dialog, Sprache, Hell/Dunkel).
- ✅ R7.2 Prüfbefehl: Template gegen Schema und "nur Web"-Markierung prüfen. `tools/uikit_check.py`, Selbsttest `tests/test_check.py` (21 Tests) gelaufen 2026-12-19.
- ⬜ R7.3 Ein Git-Repository mit gemeinsamer Versionsnummer für alle Teile.
- ⬜ R7.4 Projekte binden eine feste Framework-Version ein.
- 🔧 R7.5 README (Englisch) je Teil: Zweck, Aufruf, Parameter, Voraussetzungen. Bisher eine gemeinsame `README.md` für Format, Prüfbefehl, Python-Bibliothek und Web-Darstellung.
- ✅ R7.7 Rauchtest der Web-Darstellung: Katalog im unsichtbaren Firefox laden, jeder Konsolenfehler lässt den Test scheitern (`tests/test_browser.py`, ohne Firefox übersprungen). Gelaufen 2026-12-19; Gegenprobe mit dem Fehler aus Paket A schlägt wie erwartet fehl.
- ⬜ R7.6 Später, bei Bedarf: automatische Klick-Tests, Barrierefreiheit, Druck/PDF.

## 8 Gap-Datei
- ⬜ R8.1 Projekte führen `FRAMEWORK-GAPS.md`: Datum, Darstellung, gewünschte Funktion, Anlass, Zwischenlösung.
- ⬜ R8.2 Status je Lücke: ⬜ offen, 🔧 im Framework umgesetzt, ✅ im Projekt übernommen.
- ⬜ R8.3 Regel für die Projekt-`CLAUDE.md`: Lücke eintragen und Zwischenlösung bauen, Framework nicht aus dem Projekt heraus ändern.
- 🔧 R8.4 Sammelskript `tools/collect_gaps.py` (Grill-Runde 2026-12-20): geht alle Ordner neben dem Framework durch (oder unter `--root`), außer dem Framework und Ordnern mit `.`, und kopiert `<projekt>/FRAMEWORK-GAPS.md` als `FRAMEWORK-GAPS-<ordnername klein>.md` in den Framework-Hauptordner; eine vorhandene Kopie wird ersetzt. Kopien ohne GAP-Datei im Projekt bleiben liegen und werden als verwaist gemeldet. Eine Zeile je Projekt plus Summe; Fehler je Projekt gemeldet, Lauf geht weiter, Exit-Code 1. Die Kopien stehen in `.gitignore`. Ersetzt die frühere Liste von Projektpfaden.

## 9 Vorab-Prüfungen (vor dem Bau)
- ✅ R9.1 Messung Web gegen Slint: Liste mit 100.000 Einträgen, Startzeit, Speicher, Scrollen, Tastatur-Reaktion.
  Gemessen 2026-12-19, je 3 Läufe (`bench/results.json`, mit Slint am 2026-12-20 gelöscht, in der Git-Historie). Slint besteht, R9.5 entfällt. Abgelöst durch R12 (2026-12-20).
  Start: Web 0,90 bis 1,00 s, Slint 0,26 bis 0,27 s (inkl. Python-Start).
  Speicher: Web 432 bis 437 MB, Slint 96 MB.
  Scrollen/Auswahl: Web konstant 60 Bilder/s, Auswahl bis gezeichnet max. 21 ms; Slint längste
  Stockung 17 ms. Tastaturgefühl von Hand (`--manual`) noch nicht bestätigt.
- ✅ R9.2 Slint-Lizenz (Royalty-free, Pflichthinweis) auf der Herstellerseite prüfen.
  Befund 2026-12-19: Royalty-free 2.0 deckt proprietäre Desktop-Programme und `slint-interpreter` ab.
  Pflicht: `AboutSlint`-Widget im About-Dialog (oder Badge auf öffentlicher Webseite). Kein Embedded.
  Abgelöst durch R12 (2026-12-20): Slint ist entfernt, die offene Klausel entfällt.
- ✅ R9.3 Umfang des kostenlosen Web-Awesome-Kerns prüfen (Auswahlliste, Baum).
  Befund 2026-12-19 (Version 3.16.0, MIT): frei sind Select, Tree, Tabs, Split Panel, Dialog, Dropdown,
  Checkbox, Switch, Input, Toast, Tooltip. Nur Pro: Combobox, Datepicker, Data Grid, Charts, Rich Text.
  Folgen: Standard-Icons kommen vom CDN, müssen lokal gehostet werden (R4.3); Dunkel-Modus per eigener
  Umschaltung; Chart (R3.16) und formatierter Text (R3.17) brauchen eine andere freie Bibliothek.
- ✅ R9.4 Tabellen-Bibliothek auswählen (frei, virtuell, lokal auslieferbar).
  Befund 2026-12-19: Tabulator (MIT, 6.7.1), Nachladen beim Scrollen und Remote-Sortierung eingebaut.
  Theming über eigenes Stylesheet auf die Web-Awesome-Variablen.
- ✅ R9.6 Entscheiden: Slint hat kein Baum- und kein Splitter-Element (R3.4, R3.11).
  Entschieden 2026-12-19: Splitter nativ selbst bauen, Baum zunächst "nur Web". Gilt mit egui (R12) weiter.
- ✅ R9.5 Fällt Slint durch: Qt und egui mit eigener Messung vorlegen. Entfällt, Slint hat bestanden.

## 10 Reihenfolge und Piloten
- ✅ R10.1 Schritt 1: Vorab-Prüfungen (R9).
- ✅ R10.2 Schritt 2: Format-Schema, Protokoll, Theme-Datei, Katalog-Anwendung. Abgeschlossen 2026-12-19; Katalog besteht die Prüfung für Web, für nativ werden genau die vier Nur-Web-Elemente gemeldet.
- 🔧 R10.3 Schritt 3: Web-Darstellung und Python-Bibliothek, dann Netwatcher umstellen (Web-Pilot). Darstellung und Bibliothek gebaut 2026-12-19; Sichtprüfung im Browser bestanden 2026-12-19 (nach Fix des Web-Awesome-Basispfads); offen: die Umstellung von Netwatcher (eigene Session im Netwatcher-Ordner).
- 🔧 R10.4 Schritt 4: Designer Stufe 1. Gebaut und im Browser geprüft 2026-12-19; native Vorschau gebaut, Fenster aus dem Designer noch nicht gesehen (R6.3).
- 🔧 R10.5 Schritt 5: natives Anzeigeprogramm, dann ncmd umstellen (nativer Pilot, Python). Programm gebaut, getestet und am Katalog geprüft 2026-12-19; offen: Umstellung von ncmd (eigene Session im ncmd-Ordner).
- 🔧 R10.6 Schritt 6: PowerShell-Bibliothek, dann pwshui umstellen. Bibliothek gebaut und auf Linux getestet 2026-12-19; offen: Umstellung von pwshui (eigene Session im pwshui-Ordner).
- ⬜ R10.7 Schritt 7: Gap-Sammelskript, sobald das zweite Projekt läuft.
- ⬜ R10.8 Übrige Projekte (z. B. MyTasks) erst bei der nächsten größeren Überarbeitung.

## 11 Anmeldung als Option (aus NetWatcher-Lücke G1, Grill-Session 2026-12-19)
Für interne Systeme ohne Reverse-Proxy. Nur Web-Darstellung, nur Python-Bibliothek.
Gebaut 2026-12-19: `python/uikit/auth.py`, `tools/uikit_user.py`, Anpassungen in `python/uikit/app.py` und `web/uikit.js`, Test `tests/test_login.py` (16 Tests, mit selbst signiertem Zertifikat über `openssl`). ✅ heißt hier: durch diese Tests auf Linux geprüft; im echten Browser ist die Anmeldung noch nicht gesehen.
- ✅ R11.1 Option, Standard unverändert: ohne den Parameter `users` bleibt es bei localhost und Token. Eingeschaltet wird im Code der Anwendung, nicht im Template. Alle bisherigen Tests laufen unverändert.
- ✅ R11.2 Lokale Benutzerdatei (JSON: Name, `scrypt`-Hash, Salt, Parameter); unter Linux/macOS nur mit Rechten `0600` akzeptiert. Kein LDAP/Entra/OIDC.
- ✅ R11.3 Keine Rollen; die Anwendung erfährt den Benutzernamen des auslösenden Nutzers (`app.user`).
- ✅ R11.4 Sitzungs-Cookie (`HttpOnly`, `SameSite=Strict`, mit TLS `Secure`), Sitzungen nur im Speicher, Ende nach 8 Stunden ohne Aktivität (einstellbar). Mehrere Sitzungen je Nutzer erlaubt.
- ✅ R11.5 Bei aktiver Anmeldung gibt es kein Token für den Browser; Herkunftsprüfung für WebSocket und Anmeldeformular.
- ✅ R11.6 Sperre nach 5 Fehlversuchen je Name: 1 Minute, verdoppelt bis 15 Minuten. An-/Abmeldung und Fehlversuche stehen mit Name und Adresse im Log.
- ✅ R11.7 Feste Anmeldeseite des Frameworks (Theme-Farben, Deutsch/Englisch, Titel der Anwendung). Inhalt und Escaping getestet, Anmeldung im Browser geprüft (2026-12-19).
- ✅ R11.8 Reserviert im Template: Ereignis `uikit.logout` (beendet die eigene Sitzung) und Zustandspfad `{uikit.user}` (nur lesbar, je Browser). Server-Seite getestet; im Browser geprüft: Knopf "Abmelden", Name in der Statuszeile, Weiterleitung zur Anmeldeseite. Im nativen Katalog bleibt der Knopf unsichtbar (geprüft 2026-12-19).
- ✅ R11.9 Benutzerpflege über `tools/uikit_user.py` (`add`, `passwd`, `remove`, `list`), Mindestlänge 12 Zeichen. Geänderte oder gelöschte Nutzer verlieren ihre Sitzungen.
- ✅ R11.10 Optional HTTPS mit übergebenem Zertifikat und Schlüssel (`tls`); ohne TLS bei aktiver Anmeldung Warnung beim Start. Das Framework erzeugt keine Zertifikate.
- ✅ R11.11 Localhost bleibt Standard auch mit Anmeldung; die Adresse fürs LAN gibt die Anwendung ausdrücklich an. Geprüft im Start-Log des Katalogs mit `--users` (lauscht auf 127.0.0.1).
- ⬜ R11.12 Bewusst nicht dabei: Passwort selbst ändern, Verwaltungsseite, PowerShell-Bibliothek. Die baut die Anwendung selbst (mit R11.13 und R5.14). Zustand je Nutzer: R5.14.
- ✅ R11.13 `App(users=check)`: statt der Benutzerdatei eine Funktion `check(name, password) -> bool` gegen die eigene Datenbank der Anwendung; nur `True` lässt herein, eine Ausnahme zählt als Fehlversuch und steht im Log. Anmeldeseite, Sitzungen und Sperre bleiben beim Framework; Rollen setzt die Anwendung in `uikit.connect` als `me.role`. Ein gelöschter Nutzer behält die Sitzung bis zum Leerlauf-Ende oder Abmelden. Aus MyTasks G2.
- ✅ R11.14 `App(user_header="Remote-User")`: den Nutzer nennt der Reverse Proxy im Header; keine eigene Anmeldung, kein Token. Ohne Header 401. Start verweigert, wenn `host` nicht lokal ist (127.0.0.1/::1/localhost), außer mit `trust_proxy=True`. Schließt `users` aus. Aus MyTasks G1.

## 12 Slint ablösen (Grill-Session 2026-12-20)
Ziel: kein Code mit Lizenzauflagen mehr im nativen Programm. Entschieden: egui als Grundlage,
Fehlendes selbst bauen. Zuerst ein Prototyp, der über Weitermachen oder Abbruch entscheidet.
Stand 2026-12-20: vom Nutzer gebaut (egui/eframe 0.38, ohne Fehler), Katalog mit `UIKIT_NATIVE` gestartet und durchgesehen ("passt soweit"), nach Nachbesserung von Menü, modalem Dialog, Auswahlliste, Kachel, Fortschritt, Meldung und hellem Start. Block 1 (Tests, Lizenz, Messung, Texteingabe unter X11) bestanden; Entscheidung: Umbau auf egui geht weiter.
- ✅ R12.1 Zweites natives Anzeigeprogramm `native-egui/` (Rust, egui/eframe) neben `native/`; spricht dasselbe Protokoll, Auswahl über `UIKIT_NATIVE`. `native/` bleibt unverändert, bis der Katalog vollständig läuft. Erledigt durch R12.9: `native-egui/` ist jetzt `native/`.
- ✅ R12.2 Lizenzmaßstab: im ganzen Abhängigkeitsbaum von `native-egui/` und bei eingebetteten Schriften nur freizügige Lizenzen (MIT/Apache/BSD und gleichwertige wie ISC, Zlib, Unicode); kein GPL/LGPL, keine Webansicht. Automatisch geprüft (`cargo deny`). `native-egui/deny.toml` liegt vor, eguis Standardschriften sind abgeschaltet. Vorabprüfung (`.scratch/licenses.py`, x86-64) 2026-12-20: 285 Pakete, 0 Treffer. `cargo deny --manifest-path native-egui/Cargo.toml check licenses` 2026-12-20: `licenses ok` (x86-64 und ARM64); das eigene, nicht veröffentlichte Paket ist ausgenommen (`[licenses.private]`). `cargo test`: 10 von 10 grün.
- 🔧 R12.3 Prototyp zeigt aus dem Katalog: Tabelle mit Marken (`badges`) und seitenweisem Nachladen, Eingabefeld (Umlaute, Zwischenablage, Tab-Reihenfolge), Tabs mit `visible`/`enabled` je Tab. Nicht unterstützte Elemente erscheinen als Platzhalter mit Typnamen, kein Abbruch.
- ✅ R12.4 Messung Start und Speicher (PSS) gegen das heutige Rust-Programm (`native/`), gleiche Anwendung, je 3 Läufe. Gemessen 2026-12-20 mit `bench/native_compare.py` (X11-Sitzung, Katalog mit 100.000 Zeilen, Median): Speicher Anzeigeprogramm Slint 109,2 MB, egui 54,3 MB (−50 %); mit Python 122,7 gegen 67,8 MB. Bis zum sichtbaren Fenster Slint 0,714 s, egui 0,746 s (+4 %). Kriterien aus R12.5 erfüllt. Der frühere Slint-Wert (96 MB) stammt aus der Python-Anbindung und zählt nicht.
- 🔧 R12.5 Abbruchkriterien (Block 1 am 2026-12-20 ohne Stopp: Tests, Lizenz, Speicher bestanden; Texteingabe unter X11 alle sechs Punkte ok, vom Nutzer von Hand geprüft; Wayland noch offen, eigene Sitzung nötig, vor dem Löschen von Slint): Texteingabe hakt unter Wayland oder X11, oder Speicher liegt über dem Slint-Wert. Sonst: Ausbau bis zum vollen Katalog, dann `native/` und die Slint-Ausnahme unten löschen. Auf Wunsch des Nutzers vor der Wayland-Prüfung gelöscht (R12.9); fällt Wayland durch, kommt das Slint-Programm aus der Git-Historie zurück.
  Präzisiert in der Grill-Session „Block 1“ (2026-12-20); alle Prüfungen startet `bash .scratch/block1.sh`, Protokoll in `.scratch/block1.log`:
  - Lizenz: verbindlich ist `cargo deny` (Linux x86-64 und ARM64, ganzer Baum einschließlich Build-Abhängigkeiten); `.scratch/licenses.py` nur Vorabprüfung. Erlaubt: MIT, Apache-2.0, BSD-2/3-Clause, ISC, Zlib, BSL-1.0, 0BSD, CC0-1.0, Unicode-3.0, Unicode-DFS-2016. `A OR B`: eine erlaubte reicht; `A AND B`: alle müssen erlaubt sein. Copyleft (auch dateiweise, MPL) und Schriftlizenzen sind Treffer. Ein Treffer ist ein Arbeitspunkt (Feature abschalten, Paket ersetzen), keine Ausnahmeliste; Stopp nur, wenn er sich ohne Aufgabe von egui nicht entfernen lässt.
  - Speicher: Katalog mit 100.000 Tabellenzeilen, Median aus 3 Läufen, PSS nur des Anzeigeprogramms. Stopp ab mehr als 10 % über Slint; der Prozessbaum mit Python wird nur berichtet.
  - Startzeit: nur berichtet (unter Wayland bis zur Verbindung, ohne erstes Bild); mehr als das Doppelte von Slint löst ein Gespräch aus, keinen Stopp.
  - Texteingabe von Hand, ein- und mehrzeiliges Feld, einmal Wayland und einmal X11 über XWayland (`WAYLAND_DISPLAY` leeren): (1) ä ö ü ß €, (2) tote Tasten, (3) Kopieren/Einfügen/Ausschneiden auch zwischen Programmen, (4) Markieren mit Umschalt+Pfeil, Maus, Doppelklick, (5) Tab/Umschalt+Tab in sichtbarer Reihenfolge, (6) Pos1/Ende, Strg+Pfeil, Strg+A, Rückgängig. Stopp, wenn 1, 2, 3 oder 5 scheitern und sich nicht vertretbar beheben lassen; 4 und 6 sind Mängel. Eingabemethoden (IBus/Fcitx) nicht geprüft.
  - Rote Tests werden repariert, kein Stopp; ein Fehler in `rules.rs` wird auch in `native/` behoben.
  - Bei Stopp bleibt `native-egui/` mit Grund und Messwerten liegen; die nächste Runde wählt zwischen iced und Slint behalten. Gepusht wird erst nach der Auswertung.
- ✅ R12.6 Aussehen: erkennbar dieselbe Anwendung wie im Web (Farben, Abstände, Rundungen aus der Theme-Datei), nicht pixelgleich. Zählt erst nach dem Prototyp.
  egui (Grill-Runde Theme 2026-12-20): alle 15 Farben je Modus (Zuordnung wie im Web), `radius` für alles, `font.size` als Grundgröße (Überschrift 1,4×, Unterüberschrift 1,15×, klein 0,85×), `row_height` für Tabellenzeilen, `variant` primary/danger gefüllt. Schriftfamilie bleibt die Systemschrift. `cargo test` 13/13 grün, vom Nutzer im Katalog geprüft 2026-12-20 („Theme ok“, X11), dabei das zu schmale Feld neben einem wachsenden Kind in einer Zeile behoben. Slint-Programm hierzu nicht neu geprüft. Offen: Dateidialog (eigener Punkt).
- ⬜ R12.7 Plattform: Linux (Wayland und X11); Windows/macOS dürfen nicht verbaut werden. X11 geprüft (Block 1). Wayland-Prüfung (Grill-Runde 2026-12-20): in der Anmeldesitzung „Cinnamon (Wayland)“ mit `.scratch/wayland.sh`, die sechs Texteingabe-Punkte aus R12.5 je unter Wayland und XWayland (`WAYLAND_DISPLAY` geleert), nur unter Wayland zusätzlich Titelleiste, Größe ändern, Schließen, Dateidialog über das Portal. Startzeit und PSS nur berichten. Stopp nach R12.5 (Punkte 1, 2, 3, 5), aber erst, wenn der Fehler auch unter `weston` auftritt; 4 und 6 sind Mängel.
- ✅ R12.9 Slint entfernt (Grill-Runde 2026-12-20): Slint-Programm `native/` und `bench/` gelöscht (Messwerte stehen in R9.1/R12.4), `native-egui/` heißt jetzt `native/`, Programm `uikit-native` 0.2.0, `UIKIT_DUMP` gestrichen, Slint-Ausnahme bei den Lizenzen entfällt; Python und PowerShell finden das Programm unverändert. Geprüft 2026-12-20 (X11): nach `cargo clean` `cargo test` 17/17, `cargo deny` „licenses ok“, Release-Build ok, Katalog mit `python3 catalog/app.py --native` ohne `UIKIT_NATIVE` verbunden, Exit-Code 0; Python-Selbsttest 87/87. PowerShell (`Find-UikitNative`) nicht neu geprüft, Pfad unverändert.
- 🔧 R12.10 Lizenzen für Paket D: `Unlicense` kommt in die Erlaubt-Liste von `native/deny.toml`, nur wegen `ksni` (Tray). `position="pointer"` nutzt `x11rb` nur, wenn es über winit schon im Baum ist (`cargo tree -i x11rb`); sonst bleibt die Position unverändert mit Hinweis im Log. Geprüft 2026-12-20: `x11rb` 0.13.2 ist über winit und arboard schon da, also direkt nutzbar ohne neue Lizenz. `Unlicense` steht in `native/deny.toml`; `cargo deny … check licenses` ist danach noch nicht gelaufen.
- ✅ R12.8 Layout im egui-Programm nach Web-Maßstab (`web/uikit.css`): `grow` teilt den Rest auf, `gap`/`padding`/`align` mit Abständen s/m/l aus der Theme-Datei, Toolbar/Menü/Statuszeile fest, Fensterinhalt und Tab-Inhalt scrollen nur ohne wachsende Kinder, Tabelle 240 px oder mit `grow` füllend, Split im Verhältnis `ratio` (Trenner bleibt R3.4), Zeilen mit wachsenden Kindern brechen nicht um. Umgesetzt 2026-12-20, gebaut, `cargo test` 11/11 grün (mit Platzverteilung); Katalog nativ neben dem Web vom Nutzer geprüft 2026-12-20 („Layout ok“, X11). Fertig, wenn `cargo test` (Platzverteilung) grün ist und Web neben egui beim Vergrößern/Verkleinern verglichen ist.

## Bewusst akzeptiert
- Aufwand von Wochen bis Monaten und dauerhafte Pflege zweier Darstellungen.
- Name `uikit` ist ein Arbeitsname.
