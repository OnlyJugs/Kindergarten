# Kita Sonnenschein – Arbeitszeiterfassung

Schulprojekt: Web-App zur Arbeitszeiterfassung für eine Kita. Läuft lokal mit Python 3.10+, ohne weitere Pakete und ohne Cloud.

## Schnellstart

```
cd App
python app.py
```

Dann im Browser http://localhost:8080 öffnen. Beim ersten Start entsteht `App/kita.db` mit Beispieldaten
(Konten und Passwort siehe [App/README.md](App/README.md)).

Tests: `cd App` und dann `python -m unittest -v`; Ladezeit: `python perf_test.py`.

## Inhalt

| Datei | Inhalt |
|---|---|
| [App/](App/) | Quellcode, Tests und Bedienungsanleitung ([App/README.md](App/README.md)) |
| [Featureliste.md](Featureliste.md) | Umgesetzte Funktionen (F01–F29, NF01–NF11) |
| [Anforderungsanalyse.md](Anforderungsanalyse.md) | Anforderungen und Testfälle T01–T16 |
| [Kundeninterview_Kita_Arbeitszeiterfassung.pdf](Kundeninterview_Kita_Arbeitszeiterfassung.pdf) | Kundeninterview |
| [SA_Projektauftrag_Kita_Zeiterfassung_AB.pdf](SA_Projektauftrag_Kita_Zeiterfassung_AB.pdf) | Projektauftrag |
| [App-Plan.txt](App-Plan.txt), [Notizen.md](Notizen.md), [Mindmap.png](Mindmap.png) | Planung und Notizen |
| [Issues.md](Issues.md) | Offene Punkte |

Erstellt von Keno Dieken und Wilko Frerichs.
