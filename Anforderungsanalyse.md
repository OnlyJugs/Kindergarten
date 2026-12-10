Anforderungsanalyse – Digitale Arbeitszeiterfassung Kita „Sonnenschein“
(Grundlage: Kundeninterview mit Frau Berends, Stand 30.11.2026)

Begriffe:
- Kernzeit = feste Arbeitszeit laut Dienstplan (am Kind bzw. im Büro), z. B. 8:00 bis 13:00 Uhr
- Verfügungszeit (VZ) = feste Stundenzahl pro Woche, frei einteilbar (Einkauf, Dienstbesprechung, Protokoll, Bastelangebot, Mappen)
- Wochensoll = Grundarbeitszeit + Verfügungszeit (z. B. Berends: 25 h + 2 h = 27 h)
- Tagessoll = Wochensoll / Anzahl Arbeitstage pro Woche (z. B. 27 h / 5 = 5:24)
- Saldo = Übertrag Vormonat + Ist-Stunden − Soll-Stunden (Plus oder Minus)

====================================================

Nummerierte, prüfbare Anforderungen (F = funktional, NF = nicht-funktional):

Benutzer und Rechte:
- F01: Die Leitung kann Mitarbeitende anlegen, bearbeiten und deaktivieren (Name, Rolle, Grundarbeitszeit, Verfügungszeit, Arbeitstage).
- F02: Jede Person meldet sich mit eigenem Benutzernamen und Passwort an.
- F03: Es gibt drei Rollen: Mitarbeitende (sehen nur eigene Daten), Leitung (sieht und verwaltet alle), Träger (sieht alle, nur lesend).
- F04: Mitarbeitende können die Daten anderer Mitarbeitender weder sehen noch aufrufen (auch nicht über direkte Links).

Dienstplan und Soll:
- F05: Die Leitung hinterlegt pro Person einen festen Wochendienstplan (Kernzeiten je Wochentag, z. B. Mo–Fr 8:00–13:00).
- F06: Die Leitung hinterlegt pro Person die Verfügungszeit pro Woche (z. B. 2:00, 2:30, 3:30 oder 4:00).
- F07: Das System berechnet das Tagessoll automatisch: (Grundarbeitszeit + Verfügungszeit) / Arbeitstage pro Woche.
- F08: Das System berechnet das Monatssoll automatisch: Tagessoll × Anzahl Arbeitstage im Monat.

Zeiterfassung:
- F09: Die Kernzeiten aus dem Dienstplan werden für jeden Arbeitstag automatisch vorbelegt und müssen nicht neu eingetippt werden.
- F10: Mitarbeitende können zusätzliche Zeitblöcke frei eintragen (Datum, Von, Bis, Art: Verfügungszeit oder Mehrarbeit/Vertretung, optional Bemerkung wie „Einkauf“).
- F11: Pro Tag sind mehrere Zeitblöcke möglich (z. B. 16:00–17:00 und 17:00–17:15).
- F12: Mitarbeitende können vorbelegte Kernzeiten anpassen, wenn sie abweichend gearbeitet haben.
- F13: Einträge sind auch rückwirkend möglich (auch in Vormonaten); Saldo und Übertrag werden dann automatisch neu berechnet.
- F14: Eingaben werden geprüft: Ende muss nach Beginn liegen, Zeitblöcke am selben Tag dürfen sich nicht überschneiden.

Pausenregel:
- F15: Beträgt die Arbeitszeit eines Tages mehr als 6:00 Stunden und ist keine Unterbrechung von mindestens 30 Minuten enthalten, werden automatisch 30 Minuten Pause abgezogen.
- F16: Bei genau 6:00 Stunden wird keine Pause abgezogen.
- F17: Liegt zwischen zwei Zeitblöcken bereits eine Lücke von mindestens 30 Minuten, wird nichts zusätzlich abgezogen.

Abwesenheiten:
- F18: Mitarbeitende können für einen Tag Urlaub, Krankheit oder Entlastungstag eintragen; der Tag wird automatisch mit dem Tagessoll gutgeschrieben (inkl. anteiliger Verfügungszeit).
- F19: Die Leitung pflegt Feiertage und Schließtage (z. B. Sommerferien); diese werden automatisch mit dem Tagessoll gutgeschrieben.
- F20: Bei Fortbildung werden die tatsächlich geleisteten Stunden frei eingetragen (keine automatische Gutschrift).

Berechnung und Übersicht:
- F21: Das System zeigt für jede Woche: Kernzeit Ist, Verfügungszeit Ist/Soll, Wochen-Ist, Wochensoll und Differenz (Plus/Minus).
- F22: Das System zeigt für jeden Monat: Übertrag Vormonat, Ist, Soll, Monatsdifferenz und neuen Saldo.
- F23: Der Saldo wird ohne Zurücksetzen über Monats- und Jahresgrenzen übertragen (Dezember → Januar).
- F24: Alle Zeiten werden im Format Stunden:Minuten angezeigt (z. B. 5:24, −1:30), nicht als Dezimalzahl.
- F25: Plus wird deutlich als Plus, Minus deutlich als Minus gekennzeichnet (Vorzeichen und Farbe).

Leitung und Nachweis:
- F26: Die Leitung sieht eine Übersicht aller Mitarbeitenden mit aktuellem Saldo.
- F27: Ab einem Saldo von +40:00 Stunden wird die Person in der Leitungsübersicht markiert (Gesprächsbedarf).
- F28: Jede Änderung an einem Eintrag wird protokolliert (alter Wert, neuer Wert, wer, wann) und bleibt für Leitung und Träger sichtbar.
- F29: Einträge werden nicht endgültig gelöscht, sondern als „storniert“ markiert (bleiben in der Historie).
- F30: Der Monatsbogen einer Person kann gedruckt bzw. als PDF erzeugt werden (Ablage im Büro, Nachweis bei Prüfung).

Zusatzfunktionen:
- F31: Urlaubsübersicht: Urlaubsanspruch pro Jahr, genommene und verbleibende Urlaubstage.
- F32: Wochenansicht „Das habe ich gearbeitet – das muss ich noch machen“ (verbleibende Stunden bis Wochensoll).
- F33: Optional Ein-/Ausstempeln per Button (aus unserem App-Plan).
- F34: Optional Erinnerung, wenn für einen vergangenen Arbeitstag nichts eingetragen wurde.
- F35: Export aller Daten als CSV für den Träger.

Nicht-funktionale Anforderungen:
- NF01 (Bedienbarkeit): Ein normaler Tag (Kernzeit bestätigen + 1 Verfügungszeit-Block) ist in höchstens 1 Minute bzw. 5 Klicks/Taps eingetragen.
- NF02 (Bedienbarkeit): Die Oberfläche ist auf Deutsch, ohne Fachbegriffe aus Excel/IT, große Schaltflächen, angelehnt an den bisherigen Papierbogen.
- NF03 (Geräte): Die Anwendung läuft im Browser auf Smartphone, Tablet und PC (responsives Layout ab 360 px Breite).
- NF04 (Kosten): Für die Kita entstehen keine Lizenzkosten (nur kostenlose / Open-Source-Komponenten).
- NF05 (Betrieb): Die Anwendung läuft ohne fremden Cloud-Dienst, z. B. auf einem Büro-PC im Kita-Netz.
- NF06 (Datenschutz): Es werden nur nötige Daten gespeichert (Name, Rolle, Arbeitszeiten, Abwesenheitsart ohne Diagnose); Passwörter werden nur gehasht gespeichert.
- NF07 (Korrektheit): Alle Berechnungen erfolgen minutengenau in ganzen Minuten (keine Rundungsfehler durch Dezimalzahlen).
- NF08 (Leistung): Bei 16 Mitarbeitenden und 2 Jahren Daten lädt jede Ansicht in unter 2 Sekunden.
- NF09 (Nachvollziehbarkeit): Daten werden mindestens 2 Jahre aufbewahrt (Annahme, siehe A06).
- NF10 (Testdaten): Die abgegebene Version enthält ausschließlich erfundene Beispieldaten.
- NF11 (Einheitlichkeit): Alle Mitarbeitenden nutzen dasselbe System und dieselben Rechenregeln.

====================================================

Priorisierung (Muss, Soll, Kann):
- Muss: F01–F18, F21–F25, F28, NF01, NF03, NF04, NF06, NF07, NF10, NF11
  (Begründung: Kernwunsch von Frau Berends – feste Zeiten hinterlegt, freie Zeiten eintragen, alles wird automatisch gerechnet, Plus/Minus sichtbar; größte Fehlerquelle Urlaub/Krankheit; Änderungen sollen sichtbar bleiben)
- Soll: F19, F20, F26, F27, F29, F30, NF02, NF05, NF08, NF09
  (Begründung: wichtig für Leitung, Nachweis und Sonderfälle, aber die App ist auch ohne sie nutzbar)
- Kann: F31, F32, F33, F34, F35
  (Begründung: „wäre schön“-Wünsche bzw. eigene Ideen aus dem App-Plan, nicht vom Kunden gefordert)

Abgrenzung – das leistet unsere Lösung ausdrücklich NICHT:
- keine Lohn- oder Gehaltsabrechnung
- keine Erstellung oder Planung von Dienstplänen (nur Hinterlegen fester Sollzeiten)
- keine Urlaubsanträge mit Genehmigungsablauf
- keine Anbindung an Stay Informed oder andere Systeme
- keine Nutzung über Tastenhandy (Alternative: Gruppen-Tablet oder Mitarbeiter-PC)
- keine Speicherung von Krankheitsdiagnosen oder Krankmeldungen (AU)
- keine rechtliche Prüfung nach Arbeitszeitgesetz über die Pausenregel hinaus
- keine native App aus App-Store/Play-Store (Web-App im Browser)
- keine automatische Kontrolle oder Freigabe des Monatsabschlusses (gibt es heute auch nicht)

====================================================

Offene Fragen, Widersprüche und Annahmen:

Unwichtig für die Anforderungen:
- Zahnarztbesuch in Gruppe 2, Telefonat mit dem Bäcker, Stay Informed (nur Hinweis auf Technikerfahrung)

Widersprüche (mit begründeter Annahme):
- W01: „Nach 6 Stunden muss jeder eine halbe Stunde Pause eintragen“ vs. „Pause wird nicht in der Arbeitszeit mitgeschrieben“.
  -> Annahme A01: Die App zieht die Pause automatisch ab (F15–F17). Begründung: Niemand muss rechnen, Fehler beim Eintragen fallen weg.
- W02: „Feste Arbeitszeit am Kind“ vs. „Die feste Zeit ist bei uns die Zeit im Büro“.
  -> Annahme A02: Für die App egal – „Kernzeit“ = feste Zeit laut Dienstplan, egal ob am Kind oder im Büro.
- W03: Dienstbesprechung „jeden Mittwochabend“ vs. „eine Stunde alle 2 Wochen“.
  -> Annahme A03: Die Dienstbesprechung wird nicht fest eingeplant, sondern als normale Verfügungszeit frei eingetragen. Begründung: funktioniert in beiden Fällen.
- W04: „Ich glaube, alle arbeiten 5 Tage“ vs. Kollegin arbeitet nur Mo–Do.
  -> Annahme A04: Arbeitstage pro Woche werden pro Person hinterlegt; Tagessoll = Wochensoll / eigene Arbeitstage (gemittelt, wie Frau Berends sagt: „es wird gemittelt“).
- W05: Vertretung „statt 8–13 Uhr eine Woche nachmittags 14–17 Uhr“ ergibt weniger Stunden (3 statt 5), soll aber „Plusstunden“ sein.
  -> Annahme A05: Es zählt immer nur, was tatsächlich gearbeitet wurde. Wer statt der Kernzeit anders arbeitet, ändert die Kernzeit (F12); nur zusätzliche Zeit ist Plus.
- W06: „Nichts darf wegfallen, was Träger/Gesetz verlangt – Nein“ vs. „Bei einer Prüfung muss man nachweisen können, wann gearbeitet wurde“.
  -> Annahme A06: Nachweisfunktion ist nötig (F28–F30); Aufbewahrung mindestens 2 Jahre (angelehnt an § 16 Abs. 2 ArbZG) bis der Träger etwas anderes sagt.
- W07: „Keine Cloud“ vs. „gerne zu Hause auf dem privaten Handy eintragen“ (braucht Zugriff von außen).
  -> Annahme A07: Betrieb auf einem Rechner der Kita; Zugriff von zu Hause erst nach Klärung mit dem Träger (sonst Eintragen im Kita-WLAN).
- W08: Digitale Lösung vs. „Uns sollen sie es ausdrucken“.
  -> Annahme A08: Druck/PDF des Monatsbogens wird angeboten (F30), Papier bleibt vorerst Nachweis.
- W09: Bisher dürfen alle alle Zettel sehen (gemeinsame Mappe) vs. Wunsch „jeder sieht nur seine eigenen“.
  -> Annahme A09: Wir setzen den Wunsch um (F03/F04), auch aus Datenschutzgründen.
- W10: Unsere eigene Mindmap nennt „Verwaltung zuständig“ und „Cloud“ – laut Interview gibt es weder Verwaltung noch Cloud.
  -> Annahme A10: Zuständig ist die Leitung; keine Cloud (siehe A07).
- W11: Unser App-Plan sieht Ein-/Ausstempeln vor, die Kita trägt aber „am Ende des Tages“ ein.
  -> Annahme A11: Haupteingabe ist das nachträgliche Eintragen; Stempeln nur als Kann (F33).

Lücken (keine Antwort, mit Annahme):
- L01: Wie werden die 2 Wochen Sommerferien gezählt? -> Annahme A12: Als Schließtage mit Tagessoll gutgeschrieben (wie Feiertag), von der Leitung pro Jahr gepflegt. Ob sie vom Urlaub abgezogen werden, muss die Kita klären.
- L02: Aufbewahrungsdauer und Form für den Träger unbekannt. -> siehe A06, Export als PDF/CSV.
- L03: Gibt es auch Pausen über 9 Stunden (45 Minuten laut ArbZG)? -> Annahme A13: Nur die 30-Minuten-Regel aus dem Interview wird umgesetzt, 45-Minuten-Regel wird nachgefragt.
- L04: Wie viele Urlaubstage hat wer? -> Annahme A14: Leitung hinterlegt den Jahresanspruch pro Person (nur für F31).
- L05: Halbe Urlaubs- oder Krankheitstage? -> Annahme A15: Nur ganze Tage.
- L06: Wer korrigiert, wenn Mitarbeitende einen Fehler nicht selbst beheben? -> Annahme A16: Auch die Leitung darf Einträge ändern, Änderung wird protokolliert.

Rückfragen an die Kita (gebündelt, nach Absprache mit Lehrkraft):
- R01: Zählen die Sommer-Schließtage als Urlaub oder werden sie gutgeschrieben?
- R02: Wie lange und in welcher Form will der Träger die Zeiten aufbewahrt haben?
- R03: Darf von zu Hause (über Internet) auf die App zugegriffen werden, oder nur im Kita-WLAN?
- R04: Gilt bei über 9 Stunden eine Pause von 45 Minuten?
- R05: Arbeiten wirklich alle 5 Tage, oder gibt es weitere 4-Tage-Modelle wie bei der Kollegin?
- R06: Ist die Dienstbesprechung wöchentlich oder alle 2 Wochen, und zählt sie immer zur Verfügungszeit?
- R07: Wie soll der Kollege mit Tastenhandy eintragen (Gruppen-Tablet, Mitarbeiter-PC oder Papier)?
- R08: Wird zu Beginn ein Startsaldo (Übertrag aus Papierzeiten) eingetragen, und wer macht das?

====================================================

Wichtigste Anforderungen mit Testbeispielen (Ausgangswerte -> erwartetes Ergebnis):

- T01 Tagessoll (F07):
  - Berends: 25:00 Grundarbeitszeit + 2:00 VZ, 5 Tage -> 27:00 / 5 = 5:24 pro Tag
  - Gruppenleitung: 30:00 + 4:00 VZ, 5 Tage -> 34:00 / 5 = 6:48 pro Tag
  - Zweitkraft: 20:00 + 2:30 VZ, 5 Tage -> 22:30 / 5 = 4:30 pro Tag

- T02 Pausenregel (F15–F17):
  - 8:00–14:00 -> 6:00 (genau 6 Stunden, kein Abzug)
  - 8:00–15:00 -> 7:00 − 0:30 = 6:30
  - 8:00–13:00 und 14:00–17:00 -> 5:00 + 3:00 = 8:00 (1 Stunde Pause liegt schon dazwischen, kein Abzug)
  - 8:00–17:00 -> 9:00 − 0:30 = 8:30

- T03 Freie Zeitblöcke addieren (F10/F11):
  - 6:15–6:30 + 16:00–17:00 + 17:00–17:15 -> 0:15 + 1:00 + 0:15 = 1:30

- T04 Woche ohne Abwesenheit (F21):
  - Berends Mo–Fr 8:00–13:00 = 25:00; VZ: Einkauf 15:00–16:00 (1:00), Dienstbesprechung Mi 18:00–19:00 (1:00), Protokoll 16:15–17:00 (0:45) = 2:45
  - Ist 27:45, Soll 27:00 -> Wochensaldo +0:45 (VZ: 2:45 von 2:00 -> +0:45)

- T05 Urlaubstag (F18):
  - Berends, Montag Urlaub, Di–Fr 8:00–13:00 = 20:00, VZ 1:36 eingetragen
  - Urlaub Mo = 5:24 -> Ist 5:24 + 20:00 + 1:36 = 27:00, Soll 27:00 -> Wochensaldo 0:00

- T06 Krankheit ganze Woche (F18):
  - Berends Mo–Fr krank, keine Einträge -> 5 × 5:24 = 27:00, Soll 27:00 -> Wochensaldo 0:00

- T07 Tagessoll bei 4-Tage-Woche (F07, Annahme A04):
  - Kollegin: Mo 8–17 (8:30), Di 14–17 (3:00), Mi 8–17 (8:30), Do 14–17 (3:00) = 23:00 + 4:00 VZ = 27:00
  - 27:00 / 4 Tage -> Tagessoll 6:45; Urlaub am Dienstag -> Gutschrift 6:45 (nicht 3:00)

- T08 Monatssaldo mit Übertrag (F22):
  - Monat mit 20 Arbeitstagen, Tagessoll 5:24 -> Monatssoll 108:00
  - Ist 106:30, Übertrag Vormonat +3:15 -> 3:15 + 106:30 − 108:00 = +1:45

- T09 Minus-Übertrag (F22/F25):
  - Übertrag −2:00, Ist 110:00, Soll 108:00 -> neuer Saldo 0:00
  - Übertrag −2:00, Ist 104:30, Soll 108:00 -> neuer Saldo −5:30 (rot, mit Minus)

- T10 Jahreswechsel (F23):
  - Saldo Ende Dezember +12:20 -> Übertrag im Januar +12:20 (nicht 0:00)

- T11 Rückwirkender Nachtrag (F13):
  - Saldo Ende Oktober +1:45, Monatsdifferenz November −1:15 -> Saldo Ende November +0:30
  - Nachtrag am 15.10.: Einkauf 15:00–16:00 (+1:00) -> Saldo Ende Oktober +2:45, Übertrag in den November +2:45, Saldo Ende November +1:30

- T12 Zeitformat (F24/NF07):
  - 0:45 + 0:30 -> 1:15 (nicht 1,25 oder 0:75)
  - 3 × 0:20 -> 1:00

- T13 Eingabeprüfung (F14):
  - Von 17:00 bis 16:00 -> Fehlermeldung „Ende liegt vor Beginn“, nichts gespeichert
  - 15:00–16:00 vorhanden, neu 15:30–16:30 -> Fehlermeldung „Überschneidung“

- T14 Rechte (F03/F04):
  - 15 Mitarbeitende angelegt; Mitarbeiterin A angemeldet -> sieht nur 1 Zeitkonto (ihr eigenes); Aufruf des Kontos von B -> „Kein Zugriff“
  - Leitung angemeldet -> Übersicht zeigt 15 Mitarbeitende mit Saldo

- T15 Änderungshistorie (F28):
  - Eintrag 15:00–16:00 wird auf 15:00–16:30 geändert -> Saldo steigt um +0:30; Historie zeigt alt 15:00–16:00, neu 15:00–16:30, Person und Zeitpunkt

- T16 Warnung Plusstunden (F27):
  - Saldo +39:59 -> keine Markierung; Saldo +40:00 -> Markierung in der Leitungsübersicht
