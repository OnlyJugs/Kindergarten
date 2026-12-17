# Featureliste – Digitale Arbeitszeiterfassung Kita „Sonnenschein“

Grundlage: Anforderungsanalyse (Stand 30.11.2026). `[x]` = in der App (`App/`, Stand 0.2 vom 10.12.2026) umgesetzt, `[ ]` = offen.
Priorität in Klammern: **M** = Muss, **S** = Soll, **K** = Kann.

## Benutzer und Rechte
- [x] F01 (M) Leitung legt Mitarbeitende an, bearbeitet sie und deaktiviert sie (Name, Rolle, Grundarbeitszeit, Verfügungszeit, Arbeitstage)
- [x] F02 (M) Anmeldung mit eigenem Benutzernamen und Passwort
- [x] F02a Passwort selbst ändern (mind. 8 Zeichen; andere Geräte werden abgemeldet); Leitung kann Passwort neu setzen
- [x] F03 (M) Drei Rollen: Mitarbeitende (nur eigene Daten), Leitung (alles verwalten), Träger (alles sehen, nur lesend)
- [x] F04 (M) Kein Zugriff auf fremde Daten, auch nicht über direkte Links („Kein Zugriff“)

## Dienstplan und Soll
- [x] F05 (M) Fester Wochendienstplan pro Person (Kernzeit je Wochentag)
- [x] F06 (M) Verfügungszeit pro Woche pro Person
- [x] F07 (M) Tagessoll automatisch = (Grundarbeitszeit + Verfügungszeit) / Arbeitstage
- [x] F08 (M) Monatssoll automatisch = Tagessoll × Arbeitstage im Monat
- [x] Hinweis, wenn die Summe des Dienstplans nicht zur Grundarbeitszeit passt
- [x] Dienstplanänderung ab Stichtag („gelten ab“; frühere Tage rechnen weiter mit dem alten Plan)
- [x] Vorhandenen Plan gezielt berichtigen oder seinen Stichtag verschieben („Bisherige Pläne → Bearbeiten“)
- [x] Tagessoll mit Rest (z. B. 25:30 auf 4 Tage): Restminuten werden verteilt, die Woche ergibt genau das Wochensoll
- [x] Ende der Erfassung („Erfassung bis“ / Austritt): danach kein Soll mehr, Saldo bleibt stehen; Zeiten außerhalb zählen nicht

## Zeiterfassung
- [ ] F09 (M) Kernzeit aus dem Dienstplan vorbelegt – entfernt (17.12.2026): erfasst wird nur noch Beginn, Ende und Pausen
- [x] F10 (M) Arbeitszeit eintragen: Beginn, Ende und beliebig viele Pausen dazwischen (geändert 17.12.2026: keine Art, keine Bemerkung mehr)
- [x] F11 (M) Ein Eintrag pro Tag: Beginn, Ende und Pausen (geändert 17.12.2026: Lücken zwischen früheren Blöcken zählen als Pause)
- [x] F12 (M) Eintrag ändern direkt in den Feldern – speichert automatisch 0,5 s nach der letzten gültigen Eingabe
- [x] F13 (M) Rückwirkende Einträge, Saldo und Übertrag werden automatisch neu berechnet
- [x] F14 (M) Eingabeprüfung: Ende nach Beginn, Pausen innerhalb der Arbeitszeit, ungültige Felder rot

## Pausenregel
- [x] F15 (M) Mehr als 6:00 ohne Unterbrechung ≥ 30 Min → automatisch 0:30 Abzug
- [x] F16 (M) Genau 6:00 → kein Abzug
- [x] F17 (M) Lücke ≥ 30 Min zwischen Blöcken → kein zusätzlicher Abzug
- [x] 45-Minuten-Regel über 9 Stunden – als Einstellung ab Stichtag, ausgeschaltet bis Rückfrage R04 geklärt ist

## Abwesenheiten
- [x] F18 (M) Krankheit und Urlaub per Kästchen am Tag → Gutschrift Tagessoll (inkl. anteiliger VZ); das Kästchen löscht die Zeiten des Tages
- [x] F19 (S) Leitung pflegt Feiertage und Schließtage → automatische Gutschrift
- [x] F20 (S) Fortbildung: als normale Arbeitszeit eintragen (keine automatische Gutschrift)
- [x] Abwesenheit und Arbeitszeit am selben Tag schließen sich aus
- [x] Feiertage eines Jahres automatisch vorschlagen (16 Bundesländer; Warnung, wenn an dem Tag schon Zeiten stehen)

## Berechnung und Übersicht
- [x] F21 (M) Wochenübersicht: Wochen-Ist, Wochensoll, Differenz, Pausen (geändert 17.12.2026: ohne Kernzeit/VZ-Aufteilung)
- [x] F22 (M) Monatsübersicht: Übertrag Vormonat, Ist, Soll, Differenz, neuer Saldo
- [x] F23 (M) Saldo läuft ohne Zurücksetzen über Monats- und Jahresgrenzen
- [x] F24 (M) Alle Zeiten im Format Stunden:Minuten
- [x] F25 (M) Plus/Minus mit Vorzeichen und Farbe
- [x] Startsaldo (Übertrag aus Papierzeiten) pro Person hinterlegbar (Rückfrage R08)

## Leitung und Nachweis
- [x] F26 (S) Leitungsübersicht aller Mitarbeitenden mit aktuellem Saldo
- [x] F27 (S) Markierung ab +40:00 (Gesprächsbedarf)
- [x] F28 (M) Änderungsprotokoll (alt, neu, wer, wann) für Leitung und Träger sichtbar
- [x] F29 (S) Kein endgültiges Löschen – Einträge werden „storniert“
- [x] Protokoll blättern (200 Zeilen je Seite) und nach Person filtern
- [x] F30 (S) Monatsbogen drucken / als PDF speichern (über Druckansicht des Browsers)

## Zusatzfunktionen
- [x] F31 (K) Urlaubsübersicht: Anspruch, genommen, verbleibend
- [x] F32 (K) Wochenansicht „Das habe ich gearbeitet – das muss ich noch machen“
- [ ] F33 (K) Ein-/Ausstempeln per Button – entfernt (17.12.2026): Zeiten werden nur noch über „Zeit eintragen“ (Von/Bis) erfasst
- [x] F34 (K) Hinweis auf vergangene Arbeitstage ohne Eintrag (in der App, keine Push-Nachricht)
- [x] F34a Erinnerung per E-Mail an Mitarbeitende und Übersicht an die Leitung (SMTP-Postfach in den Einstellungen)
- [ ] F34b Push-Nachricht aufs Handy – bewusst nicht umgesetzt: läuft technisch immer über Google/Apple und widerspricht NF05 („keine Cloud“)
- [x] F35 (K) CSV-Export aller Daten für den Träger (Monatssalden: laufender Monat mit Stand von heute)

## Nicht-funktionale Anforderungen
- [x] NF01 (M) Normaler Tag in ≤ 5 Klicks (Beginn, Ende, Pause eintragen auf der Startseite)
- [x] NF02 (S) Deutsche, einfache Oberfläche, große Schaltflächen, Monatsbogen wie der Papierbogen
- [x] NF03 (M) Responsives Layout ab 360 px (Smartphone, Tablet, PC)
- [x] NF04 (M) Keine Lizenzkosten – nur Python-Standardbibliothek und SQLite
- [x] NF05 (S) Läuft lokal auf einem Büro-PC, keine Cloud
- [x] NF06 (M) Datensparsamkeit; Passwörter nur gehasht (PBKDF2)
- [x] NF07 (M) Rechnen in ganzen Minuten
- [x] NF08 (S) Ladezeit < 2 s bei 16 Personen und 2 Jahren Daten – gemessen mit `perf_test.py`: langsamste Ansicht ca. 0,1 s
- [x] NF09 (S) Aufbewahrung ≥ 2 Jahre – nichts wird gelöscht; tägliche Sicherung, 30 Tage + monatlich für 3 Jahre (siehe `App/README.md`)
- [x] NF10 (M) Nur erfundene Beispieldaten
- [x] NF11 (M) Gleiche Rechenregeln für alle

## Technik / Betrieb
- [x] HTTPS im Kita-Netz (`start-netz.bat`, eigenes Zertifikat; `http://` wird auf `https://` umgeleitet)
- [ ] Zugriff von zu Hause – keine Programmfunktion, sondern Entscheidung des Trägers (Rückfrage R03); Weg über VPN steht in `App/README.md`
- [x] Automatische tägliche Datensicherung (Ordner einstellbar, Ersatzordner und Warnhinweis bei Fehlern, Sicherung vor Updates)
- [x] Schutz gegen Passwort-Raten (5 Fehlversuche je Benutzer / 30 je Gerät → 15 Minuten Sperre, steht im Protokoll)
- [x] Formulare behalten bei Fehlern die Eingaben und markieren das falsche Feld (Person, Zeiteintrag, Schließtage, E-Mail-Einstellungen)
- [x] Leerer Anfang für den echten Einsatz: `python app.py --leer` (keine Beispieldaten, ein Leitungskonto mit Zufallspasswort)
- [x] Schließtage überschreiben vorhandene Feiertage nicht
- [x] Uhrzeiten immer im 24-Stunden-Format (kein AM/PM)
- [x] Neutrale Fehlerseite, Einzelheiten in `fehler.log`
- [x] Automatische Tests: Rechenregeln (T01–T16), ganze App über HTTP, Fälle aus zwei Code-Prüfungen (109 Tests)
