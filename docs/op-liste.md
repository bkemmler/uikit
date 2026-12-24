# OP-Liste

Stand 2026-12-24. Offene Punkte, die gerade niemand umsetzt. Den Stand entschiedener Anforderungen führt nur
`REQUIREMENTS.md`; hier steht dann nur der Verweis. Wird ein Punkt umgesetzt, bekommt er dort eine Nummer und fällt hier weg.

Zwei Regeln gelten für alle Punkte: Neue Elemente kommen erst, wenn ein Projekt sie braucht (R3.20). Frei gezeichnete
Flächen und Überlagerungen kommen nie (R1.2).

## 1 Entschieden, noch nicht gebaut

| Nr. | Thema | Herkunft | Nächster Schritt | Wartet auf |
|---|---|---|---|---|
| OP4 | Bibliothek für Rust | R14.8 | keiner, zurückgestellt | ein Rust-Projekt, das sie meldet |

## 2 Vorschläge mit dem größten Nutzen

| Nr. | Thema | Beschreibung | Nächster Schritt | Wartet auf |
|---|---|---|---|---|
| OP5 | Startmaske aus einem PowerShell-Skript | Formular aus dem `param()`-Block erzeugen: `[switch]` wird Schalter, `ValidateSet` Auswahlliste, `Mandatory` Pflichtfeld | Grill-Runde, dann Generator. Meine Empfehlung als erster Punkt | ein zweites echtes Skript (Abschnitt 13) |

## 3 Wünsche aus den Projekten

| Nr. | Thema | Herkunft | Nächster Schritt | Wartet auf |
|---|---|---|---|---|
| OP8 | Datei-Upload im Web | TaxMe G1 | Größengrenze und Ablage klären | ein Projekt, das Dateien im Web braucht (TaxMe läuft nativ) |
| OP10 | Parameter im Pfad von `route` | MyTasks/Tasky G12 | – (Direktlinks sind R14.28) | Projekt |
| OP18 | Tray und Systemmeldungen unter macOS/Windows | R5.13 | – (Systemmeldungen unter Linux sind R14.35) | Projekt und Testrechner |
| OP19 | Mausposition außerhalb von X11 | R5.13 | unter Wayland voraussichtlich nicht möglich | Projekt |

## 4 Aus Klick-Tests und Tabellenzellen

| Nr. | Thema | Beschreibung | Nächster Schritt | Wartet auf |
|---|---|---|---|---|
| OP22 | Sperre je Zelle | `edit` gilt für die ganze Spalte, einzelne Zeilen lehnt die Anwendung ab | z. B. Zeilenfeld, das die Zelle sperrt | Projekt |
| OP23 | Mehrere Zeilen zugleich bearbeiten, Einfügen aus Excel, Auswahlliste/Zahl/Datum in der Zelle | bewusst nicht in R14.3 | – | Projekt |

## 5 Eigene Ideen

| Nr. | Thema | Nächster Schritt | Wartet auf |
|---|---|---|---|
| OP25 | „Rückgängig“ in der Meldung | Knopf mit Ereignis in `notify` | Entscheidung |
| OP26 | PowerShell auf den Stand von Python: zuerst Download und Dateidialog, dann `route`, Fokus, Fenster, Verbinden/Trennen, Zustand je Nutzer, Login | Download und Dateidialog | Skript, das es braucht |

## 6 Prüfungen, die nur der Nutzer machen kann

| Nr. | Was | Anforderung |
|---|---|---|
| OP29 | Ergebnis zu TaxMe G18/G19 zurückmelden | R3.58 |
| OP30 | Texteingabe und Fenster unter Wayland | R12.5, R12.7 |
| OP27 | Designer ansehen; danach baut ein Kollege ohne Formatkenntnis ein kleines Formular und startet es; `designer.cmd` unter Windows | R6.5 bis R6.8 |
| OP31 | Native Vorschau im Designer | R6.3 |
| OP32 | PowerShell-Bibliothek unter Windows und macOS ansehen (Selbsttests unter Windows sind grün, R7.10) | R5.6 |
| OP33 | Pilot-Umstellungen der Projekte | R10.3, R10.5, R10.6 |
| OP34 | `geometry` beim Verbinden | R5.17 |
| OP35 | Fenster mit `on_close` und `hidden` | R3.47 |
| OP38 | Drucken, Tabellenfilter und „Als CSV speichern“ in Chrome oder Edge | R14.5, R14.12, R14.13 |
| OP39 | Zwei native Fenster gleichzeitig, Tray nur im Hauptfenster | R14.6 |
| OP40 | Brücke mit der echten Dashboard-Erweiterung | R14.9 |
| OP41 | Durchgang mit Orca am Katalog in Firefox und nativ | R14.22 bis R14.24, R14.26 |
