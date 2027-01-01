# OP-Liste

Stand 2027-01-01. Offene Punkte, die gerade niemand umsetzt. Den Stand entschiedener Anforderungen führt nur
`REQUIREMENTS.md`; hier steht dann nur der Verweis. Wird ein Punkt umgesetzt, bekommt er dort eine Nummer und fällt hier weg.

Zwei Regeln gelten für alle Punkte: Neue Elemente kommen erst, wenn ein Projekt sie braucht (R3.20). Frei gezeichnete
Flächen und Überlagerungen kommen nie (R1.2).

## 1 Entschieden, noch nicht gebaut

| Nr. | Thema | Herkunft | Nächster Schritt | Wartet auf |
|---|---|---|---|---|
| OP4 | Bibliothek für Rust | R14.8 | keiner, zurückgestellt | ein Rust-Projekt, das sie meldet |

## 2 Vorschläge mit dem größten Nutzen

Zurzeit keine.

## 3 Wünsche aus den Projekten

| Nr. | Thema | Herkunft | Nächster Schritt | Wartet auf |
|---|---|---|---|---|
| OP8 | Datei-Upload im Web | TaxMe G1 | Größengrenze und Ablage klären | ein Projekt, das Dateien im Web braucht (TaxMe läuft nativ) |
| OP18 | Tray und Systemmeldungen unter macOS/Windows | R5.13, Clipboard G5, Screenshot G4 | – (Systemmeldungen unter Linux sind R14.35) | Projekt und Testrechner |
| OP19 | Mausposition außerhalb von X11 | R5.13 | unter Wayland voraussichtlich nicht möglich | Projekt |
| OP43 | Symbole auf Knöpfen | Dashboard G14, Screenshot G7 | Herkunft der Symbole klären | Projekt |
| OP44 | Bilder, zwei Zeilen und Gestaltung in Tabellenzeilen | Clipboard G4/G7, Dashboard G11 | – | Projekt |
| OP45 | Kacheln: Größe, Farbe, Umordnen durch Ziehen | Dashboard G7, G9, G10 | – | Projekt |
| OP46 | Browser: Einstellungen je Browser ohne Login, Meldungen, Zeitzone | Dashboard G4, G5, G16 | – | Projekt |
| OP47 | Nativ: Fenster ohne Rahmen oder ohne Fokus, Bild in die Zwischenablage, Umschaltknöpfe und Farbfelder | Screenshot G5, G9, G10 | – | Projekt |
| OP48 | Python: `route` mit `public` nimmt Anfragen fremder Seiten (POST) an | Dashboard G3 (in Go gelöst, dort gehört der Server der Anwendung) | welche Herkunft erlaubt wird, legt die Anwendung fest | Projekt |

## 4 Aus Klick-Tests und Tabellenzellen

| Nr. | Thema | Beschreibung | Nächster Schritt | Wartet auf |
|---|---|---|---|---|
| OP23 | Mehrere Zeilen zugleich auswählen (NetWatcher G6) und bearbeiten, Einfügen aus Excel | bewusst nicht in R14.3 | – | Projekt |

## 5 Eigene Ideen

| Nr. | Thema | Nächster Schritt | Wartet auf |
|---|---|---|---|
| OP25 | „Rückgängig“ in der Meldung | Knopf mit Ereignis in `notify`; zurückgestellt in der Grill-Runde 2026-12-25 | Projekt, das es braucht |
| OP26 | PowerShell auf den Stand von Python: zuerst Download und Dateidialog, dann `route`, Fokus, Fenster, Verbinden/Trennen, Zustand je Nutzer, Login | Download und Dateidialog (der Dateidialog geht nur nativ); zurückgestellt in der Grill-Runde 2026-12-25 | Skript, das es braucht |
| OP52 | Nativ: egui durch Rune (github.com/anomalyco/rune, MIT) ersetzen? **Entscheidung des Nutzers, offen.** Vorlagen, Protokoll, Bibliotheken und Web-Anzeige blieben; `native/src/main.rs` würde weitgehend neu geschrieben. Dafür: sehr große Tabellen, native Diagramme, Bilder ohne Fenster. Dagegen (Stand 2027-01-01, nur aus der Doku, nichts ausprobiert): Vorabversion, erst seit 2026-10-22 auf GitHub, keine Pull Requests; bearbeitbare Zellen und Kalender nicht gefunden. Empfehlung: vorerst bei egui bleiben | Probe mit einem Formular und einer Tabelle; vorher Lizenzen nach R12.2 und Messung wie R12.4 | Entscheidung des Nutzers; empfohlen erst bei stabiler Version und einem Projekt, dem egui nicht reicht |

## 6 Prüfungen, die nur der Nutzer machen kann

| Nr. | Was | Anforderung |
|---|---|---|
| OP29 | Ergebnis zu TaxMe G18/G19 zurückmelden | R3.58 |
| OP30 | Texteingabe und Fenster unter Wayland | R12.5, R12.7 |
| OP27 | Ein Kollege baut ohne Formatkenntnis ein kleines Formular und startet es; `designer.cmd` unter Windows | R6.5 bis R6.8 |
| OP31 | Native Vorschau im Designer | R6.3 |
| OP32 | PowerShell-Bibliothek unter Windows und macOS ansehen (Selbsttests unter Windows sind grün, R7.10) | R5.6 |
| OP33 | Pilot-Umstellungen der Projekte | R10.3, R10.5, R10.6 |
| OP34 | `geometry` beim Verbinden | R5.17 |
| OP35 | Fenster mit `on_close` und `hidden` | R3.47 |
| OP38 | Drucken, Tabellenfilter und „Als CSV speichern“ in Chrome oder Edge | R14.5, R14.12, R14.13 |
| OP39 | Zwei native Fenster gleichzeitig, Tray nur im Hauptfenster | R14.6 |
| OP40 | Brücke mit der echten Dashboard-Erweiterung | R14.9 |
| OP41 | Durchgang mit Orca am Katalog in Firefox und nativ | R14.22 bis R14.24, R14.26 |
