# OP-Liste

Stand 2026-12-22. Offene Punkte, die gerade niemand umsetzt. Den Stand entschiedener Anforderungen führt nur
`REQUIREMENTS.md`; hier steht dann nur der Verweis. Wird ein Punkt umgesetzt, bekommt er dort eine Nummer und fällt hier weg.

Zwei Regeln gelten für alle Punkte: Neue Elemente kommen erst, wenn ein Projekt sie braucht (R3.20). Frei gezeichnete
Flächen und Überlagerungen kommen nie (R1.2).

## 1 Entschieden, noch nicht gebaut

| Nr. | Thema | Herkunft | Nächster Schritt | Wartet auf |
|---|---|---|---|---|
| OP37 | Brücke zwischen Browser-Erweiterung und Seite | Dashboard G6 | Grill-Runde: welche Nachrichten gehen in welche Richtung. Ohne sie kann Dashboard nicht auf die Go-Bibliothek umsteigen | – |
| OP2 | Drucken aus dem Browser | R14.5 | Paket P4, nur Druck-CSS | – |
| OP3 | Mehrere Fenster | R14.6, Screenshot G5 | Paket P5, README-Abschnitt und Test | – |
| OP4 | Bibliothek für Rust | R14.8 | keiner, zurückgestellt | ein Rust-Projekt, das sie meldet |

## 2 Vorschläge mit dem größten Nutzen

| Nr. | Thema | Beschreibung | Nächster Schritt | Wartet auf |
|---|---|---|---|---|
| OP5 | Startmaske aus einem PowerShell-Skript | Formular aus dem `param()`-Block erzeugen: `[switch]` wird Schalter, `ValidateSet` Auswahlliste, `Mandatory` Pflichtfeld | Grill-Runde, dann Generator. Meine Empfehlung als erster Punkt | ein zweites echtes Skript (Abschnitt 13) |
| OP6 | Tabellenfilter und „Als CSV speichern“ | Ein Suchfeld über alle Spalten; CSV mit Semikolon und UTF-8 mit BOM. Bei seitenweise geladenen Tabellen filtert die Anwendung | Format festlegen | Entscheidung |
| OP7 | Hilfe für lange Läufe | Fortschritt, Protokoll, Abbrechen und Endstand als fertiger Baustein in Python und PowerShell | aus `Start-DemoReportUi.ps1` herausziehen | Entscheidung |

## 3 Wünsche aus den Projekten

| Nr. | Thema | Herkunft | Nächster Schritt | Wartet auf |
|---|---|---|---|---|
| OP8 | Datei-Upload im Web | TaxMe G1 | Größengrenze und Ablage klären | Umstellung von TaxMe |
| OP9 | Zeilenumbruch in Tabellenzellen | TaxMe G15 | Web und nativ mit variabler Zeilenhöhe erproben | Umstellung von TaxMe |
| OP10 | Direktlinks und Parameter im Pfad | MyTasks/Tasky G3, G12 | Verhältnis zu `route` klären | Projekt |
| OP11 | Schmale Fenster für `split` und `table` | G4 | Verhalten unter etwa 600 px festlegen | Projekt |
| OP12 | Dialog in einem `repeat` | G4 | keiner, der gemeinsame Dialog reicht bisher (R3.56) | Projekt |
| OP13 | Freie Farben und Eingabeart `color` | G7 | – | Projekt |
| OP14 | Tooltips nativ an Eingabe, Auswahl, Text, Kachel | G9 | klein, beim nächsten nativen Umbau | – |
| OP15 | Enter im mehrzeiligen Feld als Ereignis | G10 | – | Projekt |
| OP16 | Als App installierbar (PWA) | G11 | – | Projekt |
| OP17 | Kürzel ohne Zusatztaste | G14 | klären, was in Eingabefeldern gilt | Projekt |
| OP18 | Tray-Meldungen; Tray unter macOS/Windows | R5.13 | – | Projekt und Testrechner |
| OP19 | Mausposition außerhalb von X11 | R5.13 | unter Wayland voraussichtlich nicht möglich | Projekt |

## 4 Aus Klick-Tests und Tabellenzellen

| Nr. | Thema | Beschreibung | Nächster Schritt | Wartet auf |
|---|---|---|---|---|
| OP20 | Verlorener Klick durch die Anwendung | Blendet die Anwendung zwischen Drücken und Loslassen der Maustaste etwas ein oder aus (z. B. `visible` nach einem `on_change`), kann der Button wegrutschen. Feldmeldungen und Tabellen warten schon, andere Änderungen nicht | alle Änderungen bis zum Loslassen zurückhalten, mit Klick-Test | Entscheidung |
| OP21 | Tabelle mit `grow` im Dialog ohne `height` | Sie fällt auf die Höhe null zusammen. Umweg: `height` am Dialog | Prüfung meldet es oder Mindesthöhe | – |
| OP22 | Sperre je Zelle | `edit` gilt für die ganze Spalte, einzelne Zeilen lehnt die Anwendung ab | z. B. Zeilenfeld, das die Zelle sperrt | Projekt |
| OP23 | Mehrere Zeilen zugleich bearbeiten, Einfügen aus Excel, Auswahlliste/Zahl/Datum in der Zelle | bewusst nicht in R14.3 | – | Projekt |

## 5 Eigene Ideen

| Nr. | Thema | Nächster Schritt | Wartet auf |
|---|---|---|---|
| OP24 | Ansicht merken: Spaltenbreiten, Sortierung, Trenner je Nutzer | Speicherort klären | Entscheidung |
| OP25 | „Rückgängig“ in der Meldung | Knopf mit Ereignis in `notify` | Entscheidung |
| OP26 | PowerShell auf den Stand von Python: zuerst Download und Dateidialog, dann `route`, Fokus, Fenster, Verbinden/Trennen, Zustand je Nutzer, Login | Download und Dateidialog | Skript, das es braucht |
| OP27 | Designer Stufe 2: Ziehen und Ablegen | Grill-Runde (R6.5) | zwei laufende Projekte |
| OP28 | Barrierefreiheit prüfen | R7.6; mit einem Bildschirmleser durchgehen | Entscheidung |

## 6 Prüfungen, die nur der Nutzer machen kann

| Nr. | Was | Anforderung |
|---|---|---|
| OP29 | Ergebnis zu TaxMe G18/G19 zurückmelden | R3.58 |
| OP30 | Texteingabe und Fenster unter Wayland | R12.5, R12.7 |
| OP31 | Native Vorschau im Designer | R6.3 |
| OP32 | PowerShell-Bibliothek unter Windows und macOS | R5.6 |
| OP33 | Pilot-Umstellungen der Projekte | R10.3, R10.5, R10.6 |
| OP34 | `geometry` beim Verbinden | R5.17 |
| OP35 | Fenster mit `on_close` und `hidden` | R3.47 |
| OP36 | Notbremse nach 10 s beim Abbrechen eines Skripts | R13.5 |
