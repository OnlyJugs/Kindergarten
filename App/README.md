# Kita Sonnenschein – Arbeitszeiterfassung

Web-App im Browser, läuft lokal auf einem PC der Kita. Braucht nur Python 3.10+ – keine weiteren Pakete, keine Cloud, keine Lizenzkosten.

## Starten

| Zweck | Befehl |
|---|---|
| Nur auf diesem PC ausprobieren | Doppelklick auf `start.bat` (oder `python app.py`), dann http://localhost:8080 |
| Für Tablets, Handys und andere PCs im Kita-Netz | Doppelklick auf `start-netz.bat` (oder `python app.py --host 0.0.0.0 --https`) |

Beim Start im Netz zeigt das Programm die Adressen an, unter denen die anderen Geräte die App erreichen, z. B. `https://10.6.20.22:8080`.
Die App darf nur einmal laufen: Ein zweiter Start auf demselben Port wird mit einem Hinweis abgelehnt
(auch `start.bat` und `start-netz.bat` nebeneinander).

Beim ersten Start wird `kita.db` mit erfundenen Beispieldaten angelegt:

| Benutzer | Rolle | Besonderheit |
|---|---|---|
| leitung | Leitung | 25:00 + 2:00, verwaltet alles |
| gruen | Mitarbeitende | 30:00 + 4:00 |
| zweig | Mitarbeitende | 20:00 + 2:30, ab 1.1.2027 3:30 Verfügungszeit (Beispiel für „Dienstplan ab Stichtag“) |
| kurz | Mitarbeitende | 4-Tage-Woche (Mo–Do), Tagessoll 6:45 |
| blau | Mitarbeitende | Saldo über +40:00 (Markierung) |
| traeger | Träger | nur lesend |

Passwort für alle Beispielkonten: `kita1234` (steht nur hier, nicht auf der Anmeldeseite).

### Vor dem echten Einsatz: mit einer leeren Datenbank beginnen

Die Beispielpersonen nicht mit echten Angaben überschreiben – ihre erfundenen Zeiten blieben sonst unter dem echten Namen stehen.
Stattdessen:

1. App beenden und `kita.db` umbenennen (z. B. in `kita-beispiel.db`) oder wegschieben.
2. Einmal mit `python app.py --leer` starten. Die App legt eine leere Datenbank an – ohne Beispieldaten, nur mit dem Konto
   `leitung` – und zeigt dessen Startpasswort **einmalig** im Fenster an.
3. Anmelden, unter *Einstellungen* das Passwort ändern, unter *Mitarbeitende* die eigenen Angaben (Name, Arbeitszeit, Dienstplan)
   eintragen und die echten Mitarbeitenden neu anlegen. Danach wie gewohnt mit `start-netz.bat` starten.

`--leer` überschreibt nie etwas: Stehen in `kita.db` schon Daten, bricht der Start mit einem Hinweis ab.
`kita.db` nur zu löschen hilft **nicht** – ein normaler Start legt dann die Beispielkonten mit dem bekannten Passwort neu an.

## Bedienhinweise

- **Uhrzeiten** werden immer mit 24 Stunden eingetippt, z. B. `8`, `08:00`, `7.30` oder `16:30` – kein AM/PM.
- **Fehler in einem Formular** (Person anlegen, Zeiten, Schließtage, E-Mail-Einstellungen):
  Die Eingaben bleiben stehen, das falsche Feld ist rot markiert, gespeichert wird erst nach der Korrektur.
- **Arbeitszeit ändert sich ab einem Tag:** unter *Mitarbeitende → Bearbeiten* bei „Arbeitszeit und Dienstplan gelten ab“
  den ersten Tag der neuen Regelung und darunter die neuen Zeiten eintragen. Alles davor rechnet weiter mit dem alten Plan;
  ein vorhandener Plan wird dabei nie verschoben.
- **Einen vorhandenen Plan berichtigen oder seinen Stichtag verschieben:** auf derselben Seite unten bei „Bisherige Pläne“
  auf „Bearbeiten“. Das wirkt rückwirkend ab dem Stichtag dieses Plans (steht im Protokoll).
- **Jemand hört auf:** Haken „Aktiv“ entfernen bzw. „Erfassung bis“ eintragen. Ab dem Folgetag entsteht kein Soll mehr,
  der Saldo bleibt stehen, die Daten bleiben für Protokoll und Export erhalten. Stehen danach noch Zeiten, fragt die App nach.
  (Wer schon vor dem Update deaktiviert war, bekommt beim Update automatisch ein „Erfassung bis“ – siehe Protokoll, bitte prüfen.)
- **Monatssalden (CSV):** Der laufende Monat zählt nur bis heute (Spalte „Stand“), wie der Saldo in der Übersicht.
- **45-Minuten-Pause über 9 Stunden:** ausgeschaltet, bis die Rückfrage R04 geklärt ist; einschaltbar unter
  *Einstellungen → Pausenregel* ab einem Stichtag (frühere Tage werden nicht umgerechnet).
- **Zeiten eintragen:** Beginn, Ende und Pausen in die Felder tippen – gespeichert wird automatisch, sobald alle Felder gültig sind
  und eine halbe Sekunde nichts getippt wurde. Alle Felder leeren storniert die Zeiten des Tages (steht im Protokoll).
- **Krankheit oder Urlaub:** Kästchen am Tag anhaken. Die Zeiten dieses Tages werden dabei storniert; Haken entfernen nimmt die Abwesenheit zurück.
- **Hell oder dunkel:** oben rechts auf das Symbol (Halbkreis, Sonne oder Mond) tippen und „Automatisch“ (wie am Gerät eingestellt), „Hell“ oder „Dunkel“ wählen. Die Wahl gilt für dieses Gerät und diesen Browser, auch auf der Anmeldeseite. Ausdrucke und PDFs sind immer hell.

## Verschlüsselung (HTTPS)

`--https` erzeugt beim ersten Mal ein eigenes Zertifikat (`cert.pem`, `key.pem`) für diesen PC. Dafür wird das kostenlose
Programm OpenSSL gebraucht (ist z. B. bei „Git für Windows“ dabei). Weil das Zertifikat selbst ausgestellt ist, zeigt der Browser
beim ersten Aufruf eine Warnung – einmal „Erweitert → trotzdem fortfahren“ wählen. Ein eigenes Zertifikat lässt sich mit
`--cert datei.pem --key datei.pem` angeben.

Wer die Adresse versehentlich mit `http://` aufruft, wird automatisch auf `https://` umgeleitet.

Ohne `--https` werden Passwörter im Netz unverschlüsselt übertragen – nur zum Ausprobieren verwenden.

### Zugriff von zu Hause (Rückfrage R03)

Das ist keine Einstellung in der App, sondern eine Entscheidung des Trägers. Wenn er zustimmt: **nicht** den Port im Router
freigeben, sondern eine VPN-Verbindung ins Kita-Netz einrichten (viele Router, z. B. die Fritzbox, bringen WireGuard mit).
Über das VPN ist die App dann unter derselben Adresse erreichbar wie in der Kita. Bis dahin: Eintragen im Kita-WLAN.

## Datensicherung und Aufbewahrung (NF09)

- Alle Daten liegen in einer Datei: `kita.db`.
- Die App sichert **jeden Tag automatisch** (beim Start und danach laufend) in den Ordner `backups\` – oder in einen anderen
  Ordner, den die Leitung unter *Einstellungen → Datensicherung* einträgt. Empfehlung: ein USB-Laufwerk oder Netzlaufwerk,
  damit die Sicherung nicht auf derselben Festplatte liegt.
- Ist der eingestellte Ordner nicht erreichbar (z. B. USB-Laufwerk abgezogen), sichert die App ersatzweise nach `backups\`
  und zeigt der Leitung so lange einen roten Hinweis, bis die Sicherung wieder klappt.
- Aufbewahrt werden die Sicherungen der letzten 30 Tage und danach eine pro Monat für 3 Jahre (Vorgabe: mindestens 2 Jahre).
- In der App wird nichts endgültig gelöscht: Einträge werden storniert, Personen deaktiviert, jede Änderung steht im Protokoll.
- **Wiederherstellen:** App beenden, gewünschte Datei aus `backups\` (z. B. `kita-2027-03-01.db`) nach `kita.db` kopieren, App starten.
- Ändert eine neue Programmversion den Aufbau der Datenbank, legt die App davor zusätzlich `kita-vor-update-….db` an.

## Erinnerung per E-Mail

Unter *Einstellungen → Erinnerung per E-Mail* trägt die Leitung den Postausgangsserver (SMTP) eines vorhandenen
E-Mail-Postfachs ein. Wer montags bis freitags bis zur eingestellten Uhrzeit für einen Arbeitstag nichts eingetragen hat,
bekommt eine E-Mail – wenn bei der Person eine Adresse hinterlegt ist (freiwillig). Die Leitung kann eine Übersicht bekommen.
Das Passwort des Postfachs wird in `kita.db` gespeichert (unverschlüsselt, weil die App es zum Versenden braucht) –
am besten ein eigenes Postfach nur für diesen Zweck verwenden.

Push-Nachrichten aufs Handy gibt es bewusst nicht: Sie laufen technisch immer über Dienste von Google bzw. Apple und
widersprechen damit „keine Cloud“ (NF05).

## Sicherheit

- Passwörter werden nur gehasht gespeichert (PBKDF2-SHA256), mindestens 8 Zeichen, jede Person kann ihr Passwort selbst ändern.
- Nach 5 falschen Passwörtern ist der Benutzername 15 Minuten gesperrt (steht im Protokoll); pro Gerät sind 30 Fehlversuche erlaubt.
- Mitarbeitende sehen nur ihr eigenes Konto, der Träger nur lesend – geprüft bei jedem Aufruf, auch über direkte Links.
- Anmeldungen verfallen nach 30 Tagen; wird ein Passwort geändert, werden die anderen Geräte abgemeldet.
- Anmeldungen stehen nur als Prüfsumme in der Datenbank – mit einer kopierten Sicherung kann sich niemand anmelden.
  (Nach dem Update auf diesen Stand müssen sich deshalb alle einmal neu anmelden.)
- Setzt die Leitung ein neues Passwort, ist eine bestehende Sperre sofort aufgehoben.
- Unerwartete Programmfehler zeigen eine neutrale Fehlerseite; die Einzelheiten stehen in `fehler.log` neben `kita.db`.

## Aufbau

- `calc.py` – Rechenregeln (Tagessoll, Pause, Gutschriften, Dienstplan ab Stichtag, Format), alles in ganzen Minuten
- `db.py` – SQLite-Datenbank, Passwort-Hash, Anmeldeschutz, Änderungsprotokoll, Beispieldaten, Umstellung älterer Stände
- `holidays.py` – gesetzliche Feiertage der 16 Bundesländer (Vorschlag für die Leitung)
- `jobs.py` – tägliche Datensicherung und E-Mail-Erinnerungen
- `app.py` – Webserver, Seiten und Rechteprüfung

## Prüfen

- `python -m unittest -v` – Rechenregeln (Testfälle T01–T16 der Anforderungsanalyse), die ganze App über HTTP
  und die Fälle aus den beiden Code-Prüfungen (`test_calc.py`, `test_app.py`, `test_fixes.py`, `test_nachpruefung.py`)
- `python perf_test.py` – Ladezeit mit 16 Personen und 2 Jahren Daten (NF08: jede Ansicht unter 2 Sekunden)

Beide arbeiten mit Wegwerf-Datenbanken; die echten Daten bleiben unberührt.

Stand der Funktionen: siehe `../Featureliste.md`.
