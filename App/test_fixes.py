"""Tests zu den Funden der Prüfung (je Fund mindestens ein Fall, der vorher falsch lief).
Start:  python -m unittest -v"""
import csv
import http.client
import io
import os
import shutil
import threading
import unittest
from datetime import date, datetime, timedelta
from unittest import mock
from urllib.parse import quote

from test_app import PW, TMP, Base, Client   # setzt KITA_DB auf eine Wegwerf-Datenbank

import app  # noqa: E402
import calc  # noqa: E402
import db  # noqa: E402
import holidays  # noqa: E402
import jobs  # noqa: E402

H = 60


def again(loc):
    """Weiterleitungsziel so aufrufen, wie es ein Browser täte (Client liefert es entschlüsselt)."""
    return quote(loc, safe="/?=&")


class Rechnen(unittest.TestCase):
    def test_tagessoll_mit_rest_ergibt_genau_das_wochensoll(self):
        sched = {i: (8 * H, 13 * H + 45) for i in range(4)}
        plan = calc.Plan(date(2026, 10, 1), 23 * H, 150, sched)          # 25:30 auf 4 Tage = 6:22,5
        p = calc.Person(plans=[plan], start_date=date(2026, 10, 1))
        self.assertFalse(plan.exact)
        self.assertEqual(plan.target_text(), "6:22–6:23")
        mon = date(2026, 11, 2)
        week = [calc.compute_day(p, mon + timedelta(days=i), []) for i in range(7)]
        self.assertEqual(calc.fmt(calc.total(week)["soll"]), "25:30")
        sick = [calc.compute_day(p, mon + timedelta(days=i), [], "krank") for i in range(7)]
        self.assertEqual(calc.total(sick)["diff"], 0)                    # kranke Woche = Wochensoll (wie T06)
        self.assertEqual([d.soll for d in week[:4]], [383, 383, 382, 382])
        self.assertTrue(calc.Plan(date(2026, 1, 1), 25 * H, 120, {i: (480, 780) for i in range(5)}).exact)

    def test_ende_der_erfassung(self):
        p = calc.Person(plans=[calc.Plan(date(2026, 10, 1), 25 * H, 120, {i: (480, 780) for i in range(5)})],
                        start_date=date(2026, 10, 1), end_date=date(2026, 11, 13))
        self.assertTrue(p.is_workday(date(2026, 11, 13)))
        self.assertFalse(p.is_workday(date(2026, 11, 16)))
        self.assertEqual(calc.compute_day(p, date(2026, 11, 16), []).soll, 0)
        self.assertFalse(calc.compute_day(p, date(2026, 11, 16), []).open)

    def test_vz_soll_bei_planwechsel_in_der_woche(self):
        five = {i: (480, 780) for i in range(5)}
        p = calc.Person(plans=[calc.Plan(date(2026, 10, 1), 25 * H, 120, five), calc.Plan(date(2026, 11, 4), 25 * H, 240, five)],
                        start_date=date(2026, 10, 1))
        week = list(calc.daterange(date(2026, 11, 2), date(2026, 11, 8)))
        self.assertEqual(p.vz_target(week), 2 * 24 + 3 * 48)             # 2 Tage alter, 3 Tage neuer Plan
        normal = list(calc.daterange(date(2026, 10, 5), date(2026, 10, 11)))
        self.assertEqual(p.vz_target(normal), 120)
        four = calc.Person(plans=[calc.Plan(date(2026, 1, 1), 23 * H, 150, {i: (480, 825) for i in range(4)})],
                           start_date=date(2026, 1, 1))
        self.assertEqual(four.vz_target(normal), 150)                    # keine Rundungsverluste (2:30 bleibt 2:30)

    def test_datum_nur_im_erlaubten_zeitraum(self):
        self.assertEqual(calc.parse_day("2026-12-10"), date(2026, 12, 10))
        for bad in ("9999-12-31", "0001-01-01", "1999-12-31", "2101-01-01", "", "morgen"):
            self.assertRaises(ValueError, calc.parse_day, bad)

    def test_einmalige_feiertage(self):
        names = lambda y, land: {n: (d, r) for d, n, r in holidays.holidays(y, land)}
        self.assertEqual(names(2025, "BE")["Tag der Befreiung (einmalig)"][0], date(2025, 5, 8))
        self.assertNotIn("Tag der Befreiung (einmalig)", names(2026, "BE"))
        self.assertIn("Reformationstag", names(2017, "BY"))
        self.assertNotIn("Reformationstag", names(2027, "BY"))
        self.assertTrue(names(2027, "BY")["Augsburger Friedensfest"][1])  # nur örtlich -> nicht vorausgewählt


class Ablauf(Base):
    def test_abwesenheit_und_arbeitszeit_schliessen_sich_aus(self):
        c, d = self.client("gruen"), "2027-03-08"
        self.assertIn("Urlaub eingetragen", c.post("/abwesenheit/setzen", d=d, kind="urlaub")[1])
        self.assertIn("Urlaub eingetragen. Bitte zuerst zurücknehmen",
                      c.post("/eintrag/neu", d=d, kind="kern", start="7:30", end="13:30")[1])
        self.assertIn("err=", c.post("/kern/bestaetigen", d=d)[1])
        day = self.day("gruen", date(2027, 3, 8))
        self.assertEqual((day.kern, day.diff), (0, 0))
        body = c.get(f"/tag?d={d}")[2]
        self.assertNotIn("/eintrag/neu", body)                            # kein Formular „Zeit eintragen“
        self.assertIn("Zurücknehmen", body)

    def test_stempel_und_abwesenheit(self):
        c, uid, today = self.client("zweig"), self.uid("zweig"), date.today()
        con = db.connect()
        workday = db.person(con, self.sql("SELECT * FROM users WHERE id=?", uid)[0]).is_workday(today)
        con.close()
        if not workday:
            self.skipTest("heute kein Arbeitstag")
        with mock.patch.object(app, "now_minutes", return_value=8 * H):
            self.assertIn("Eingestempelt", c.post("/stempel/ein", kind="kern")[1])
        # eingestempelt -> keine Abwesenheit für heute
        self.assertIn("eingestempelt", c.post("/abwesenheit/setzen", d=today, kind="krank")[1])
        # Abwesenheit steht schon (z. B. von der Leitung eingetragen) -> Ausstempeln erzeugt keinen Eintrag
        self.sql("INSERT INTO absences(user_id,day,kind) VALUES(?,?,'krank')", uid, today.isoformat())
        with mock.patch.object(app, "now_minutes", return_value=10 * H):
            self.assertIn("Krankheit eingetragen", c.post("/stempel/aus")[1])
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM entries WHERE user_id=? AND day=? AND cancelled=0",
                                  uid, today.isoformat())[0]["n"], 0)
        # Erinnerung: wer eingestempelt ist, dem fehlt heute nichts
        self.sql("DELETE FROM absences WHERE user_id=? AND day=?", uid, today.isoformat())
        con = db.connect()
        self.sql("UPDATE users SET email='zoe@kita.example' WHERE id=?", uid)
        with_stamp = [m for m in jobs.reminder_messages(con, today) if m[0] == "zoe@kita.example"]
        self.sql("DELETE FROM stamps WHERE user_id=?", uid)
        without = [m for m in jobs.reminder_messages(con, today) if m[0] == "zoe@kita.example"]
        con.close()
        mark = f"{today.day}.{today.month}.{today.year}"
        self.assertTrue(without and mark in without[0][2])
        self.assertFalse(with_stamp and mark in with_stamp[0][2])

    def test_vor_beginn_und_nach_ende_der_erfassung(self):
        c = self.client("gruen")                                          # Erfassung ab 1.10.2026
        loc = c.post("/eintrag/neu", d="2026-09-30", kind="mehr", start="15:00", end="17:00")[1]
        self.assertIn("Die Erfassung beginnt erst am 01.10.2026", loc)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM entries WHERE day='2026-09-30'")[0]["n"], 0)
        body = c.get("/tag?d=2026-09-30")[2]
        self.assertIn("Die Erfassung beginnt erst", body)
        self.assertNotIn("/eintrag/neu", body)
        self.assertIn("beginnt erst", c.post("/abwesenheit/setzen", d="2026-09-30", kind="urlaub")[1])
        # Leitung kann den Beginn nicht hinter vorhandene Einträge schieben
        lead, uid = self.client("leitung"), self.uid("blau")
        form = dict(id=uid, name="Ben Blau", username="blau", password="", role="mitarbeiter", vacation="30",
                    start_date="2026-11-01", start_balance="+46:00", active="1", base="25:00", vz="3:30",
                    **{f"von{w}": "08:00" for w in range(5)}, **{f"bis{w}": "13:00" for w in range(5)})
        status, _, body = lead.post("/mitarbeitende/speichern", **form)
        self.assertEqual(status, 200)
        self.assertIn("Vor dem neuen Beginn sind schon Zeiten eingetragen", body)
        self.assertEqual(self.sql("SELECT start_date FROM users WHERE id=?", uid)[0]["start_date"], "2026-10-01")

    def test_austritt_kein_soll_mehr(self):
        lead, uid = self.client("leitung"), self.uid("kurz")
        form = dict(id=uid, name="Kim Kurz", username="kurz", password="", role="mitarbeiter", vacation="30",
                    start_date="2026-10-01", start_balance="0:00", base="23:00", vz="4:00",
                    von0="08:00", bis0="17:00", von1="14:00", bis1="17:00", von2="08:00", bis2="17:00", von3="14:00", bis3="17:00")
        self.assertIn("Gespeichert", lead.post("/mitarbeitende/speichern", **form)[1])        # ohne „Aktiv“ = Austritt
        today = date.today()
        self.assertEqual(self.sql("SELECT end_date FROM users WHERE id=?", uid)[0]["end_date"], today.isoformat())
        con = db.connect()
        u = con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        end_balance = db.balance_before(con, u, today + timedelta(days=1))
        self.assertEqual(db.balance_before(con, u, today + timedelta(days=400)), end_balance)  # Saldo bleibt stehen
        con.close()
        with mock.patch.object(app, "date") as fake:                      # ein halbes Jahr später exportieren
            fake.today.return_value = today + timedelta(days=180)
            fake.fromisoformat = date.fromisoformat
            fake.side_effect = date
            rows = [r for r in lead.get("/export/salden.csv")[2].splitlines() if r.startswith("Kim Kurz;")]
        self.assertEqual(rows[-1].split(";")[1], f"{today.year}-{today.month:02d}")            # letzte Zeile = Austrittsmonat
        # wieder aktivieren, ohne das Ende anzupassen -> Rückfrage statt stiller Fehlrechnung
        self.sql("UPDATE users SET end_date=? WHERE id=?", (today - timedelta(days=5)).isoformat(), uid)
        back = dict(form, active="1", end_date=(today - timedelta(days=5)).isoformat())
        self.assertIn("wieder aktiv", lead.post("/mitarbeitende/speichern", **back)[2])
        self.assertIn("Gespeichert", lead.post("/mitarbeitende/speichern", **dict(back, end_date=""))[1])
        self.assertEqual(self.sql("SELECT end_date, active FROM users WHERE id=?", uid)[0]["end_date"], "")

    def test_formular_behaelt_eingaben_und_markiert_fehler(self):
        lead = self.client("leitung")
        form = dict(name="Paula Probe", username="probe", password="geheim12", role="mitarbeiter", vacation="27",
                    start_date="2026-12-01", start_balance="+2:15", active="1", base="19:30", vz="2:30", email="paula@kita.example",
                    von0="08:00", bis0="12:00", von1="08:15", bis1="12:15", von2="13:00", bis2="9:00")
        status, loc, body = lead.post("/mitarbeitende/speichern", **form)
        self.assertEqual((status, loc), (200, ""))
        self.assertIn("Mittwoch: Ende liegt vor Beginn", body)
        self.assertIn("noch nichts gespeichert", body)
        for kept in ('value="Paula Probe"', 'value="probe"', 'value="27"', 'value="+2:15"', 'value="19:30"',
                     'value="paula@kita.example"', 'value="08:15"', 'value="13:00"'):
            self.assertIn(kept, body)
        self.assertEqual(body.count('class="bad"'), 1)
        self.assertIn('name="bis2" value="9:00"', body)
        self.assertIn('class="bad" autofocus', body.split('name="bis2"')[1][:300])
        self.assertNotIn("geheim12", body)                                # Passwort wird nie zurückgeschickt
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM users WHERE username='probe'")[0]["n"], 0)
        for field, value, text in (("base", "abc", "Stunden:Minuten"), ("email", "keine-adresse", "E-Mail"),
                                   ("start_date", "", "gültiges Datum"), ("start_balance", "viel", "Startsaldo"),
                                   ("name", "", "Namen"), ("von1", "25:00", "Dienstag")):
            body = lead.post("/mitarbeitende/speichern", **dict(form, bis2="15:00", **{field: value}))[2]
            self.assertIn(text, body, field)
            self.assertIn('class="bad"', body.split(f'name="{field}"')[1][:300], field)
        self.assertIn("Gespeichert", lead.post("/mitarbeitende/speichern", **dict(form, bis2="15:00"))[1])

    def test_uhrzeit_ohne_am_pm(self):
        lead = self.client("leitung")
        for path in ("/tag", "/mitarbeitende/bearbeiten", f"/mitarbeitende/bearbeiten?id={self.uid('gruen')}", "/einstellungen"):
            body = lead.get(path)[2]
            self.assertNotIn('type="time"', body, path)
            self.assertIn("24 Stunden", body, path)
        c = self.client("gruen")
        self.assertIn("Gespeichert", c.post("/eintrag/neu", d="2027-03-10", kind="vz", start="16.15", end="17")[1])
        self.assertEqual(self.day("gruen", date(2027, 3, 10)).vz, 45)
        self.assertIn("err=", c.post("/eintrag/neu", d="2027-03-10", kind="vz", start="4 PM", end="5 PM")[1])

    def test_stichtag_verschieben(self):
        lead, uid = self.client("leitung"), self.uid("zweig")
        plans = self.sql("SELECT * FROM plans WHERE user_id=? ORDER BY valid_from", uid)
        self.assertEqual([p["valid_from"] for p in plans], ["2026-10-01", "2027-01-01"])
        form = dict(id=uid, plan=plans[1]["id"], name="Zoe Zweig", username="zweig", password="", role="mitarbeiter",
                    vacation="30", start_date="2026-10-01", start_balance="0:00", active="1", base="20:00", vz="3:30",
                    **{f"von{w}": "08:00" for w in range(5)}, **{f"bis{w}": "12:00" for w in range(5)})
        self.assertIn("Gespeichert", lead.post("/mitarbeitende/speichern", **dict(form, valid_from="2027-02-01"))[1])
        after = self.sql("SELECT * FROM plans WHERE user_id=? ORDER BY valid_from", uid)
        self.assertEqual([(p["id"], p["valid_from"]) for p in after], [(plans[0]["id"], "2026-10-01"), (plans[1]["id"], "2027-02-01")])
        self.assertEqual(calc.fmt(self.day("zweig", date(2027, 1, 15)).soll), "4:30")          # Januar jetzt alter Plan
        self.assertEqual(calc.fmt(self.day("zweig", date(2027, 2, 1)).soll), "4:42")
        self.assertEqual(self.sql("SELECT action FROM audit WHERE user_id=? ORDER BY id DESC", uid)[0]["action"],
                         "Dienstplan: Stichtag verschoben")
        # auf den Stichtag eines anderen Plans schieben geht nicht
        body = lead.post("/mitarbeitende/speichern", **dict(form, valid_from="2026-10-01"))[2]
        self.assertIn("gibt es schon einen anderen Plan", body)
        self.assertEqual(len(self.sql("SELECT id FROM plans WHERE user_id=?", uid)), 2)

    def test_monatsbogen_bei_start_mitten_im_monat(self):
        lead = self.client("leitung")
        form = dict(name="Mitte Monat", username="mitte", password="geheim12", role="mitarbeiter", vacation="30",
                    start_date="2026-11-16", start_balance="0:00", active="1", base="23:00", vz="2:30",
                    **{f"von{w}": "08:00" for w in range(4)}, **{f"bis{w}": "13:45" for w in range(4)})
        self.assertIn("Gespeichert", lead.post("/mitarbeitende/speichern", **form)[1])
        body = lead.get(f"/monat?u={self.uid('mitte')}&y=2026&m=11")[2]
        self.assertNotIn("bis dahin", body)                               # kein angeblicher Planwechsel
        self.assertIn("Tagessoll 6:22–6:23", body)
        self.assertIn("Monatssoll bei 9 Arbeitstagen: 57:23", body)       # 2 Wochen × 25:30 + Montag, 30.11. (6:23)
        self.assertIn("6:22–6:23", lead.get("/leitung")[2])

    def test_feiertag_auf_tag_mit_eintraegen_warnt(self):
        lead = self.client("leitung")
        loc = lead.post("/feiertage/neu", **{"from": "2026-11-16", "kind": "schliesstag", "name": "Teamtag"})[1]
        self.assertIn("Achtung", loc)
        self.assertIn("16.11.", loc)
        self.assertIn("Gabi Grün", loc)
        self.sql("DELETE FROM closures WHERE day='2026-11-16'")
        body = lead.get("/feiertage?jahr=2026&land=NW")[2]                # Allerheiligen = Sonntag, 3.10. = Samstag: keine Einträge
        self.assertIn("Vorschlag ohne Gewähr", body)
        self.sql("INSERT INTO entries(user_id,day,start,end,kind) VALUES(?,?,480,780,'kern')", self.uid("gruen"), "2026-11-01")
        item = lead.get("/feiertage?jahr=2026&land=NW")[2].split("t2026-11-01")[1][:400]
        self.assertNotIn(" checked", item.split(">")[0])
        self.assertIn("schon 1 Person(en) Zeiten eingetragen", item)
        self.sql("DELETE FROM entries WHERE day='2026-11-01'")

    def test_meldungen_und_texte(self):
        c = self.client("blau")
        self.assertIn("kein Arbeitstag", c.post("/abwesenheit/setzen", d="2027-03-13", to="2027-03-14", kind="urlaub")[1])
        status, loc, _ = c.post("/passwort", old=PW, new="blau-neu-12", new2="blau-neu-12")
        self.assertTrue(loc.startswith("/passwort?msg="))
        self.assertIn("Das Passwort wurde geändert", c.get(again(loc))[2])           # Meldung wird wirklich gezeigt
        self.assertNotIn("kita1234", Client(self.port).get("/login")[2])                         # Beispiel-Hinweis ist aus
        lead = self.client("leitung")
        body = lead.get(f"/tag?u={self.uid('gruen')}")[2]
        self.assertNotIn("Mein Saldo", body)
        self.assertNotIn("Das muss ich noch machen", body)
        self.assertIn("Mein Saldo", lead.get("/tag")[2])
        lead.post("/einstellungen/hinweis", demo="1")
        self.assertIn("kita1234", Client(self.port).get("/login")[2])
        lead.post("/einstellungen/hinweis")
        self.assertNotIn("kita1234", Client(self.port).get("/login")[2])

    def test_pausentext_bei_45_minuten_regel(self):
        lead, c = self.client("leitung"), self.client("gruen")
        lead.post("/einstellungen/pause", **{"on": "1", "from": "2027-04-01"})
        c.post("/eintrag/neu", d="2027-04-05", kind="kern", start="8:00", end="12:30")
        c.post("/eintrag/neu", d="2027-04-05", kind="kern", start="13:00", end="18:30")
        body = c.get("/tag?d=2027-04-05")[2]
        self.assertIn("Pause 0:15", body)
        self.assertIn("über 9 Stunden: 45 Minuten Pause nötig", body)
        self.assertNotIn("über 6 Stunden", body)
        lead.post("/einstellungen/pause")


class Schutz(Base):
    def test_extreme_daten_geben_404_statt_500(self):
        c = self.client("gruen")
        for path in ("/monat?y=9999&m=12", "/monat?y=1&m=1", "/monat?y=2026&m=13", "/monat?y=99999999999999999999&m=1",
                     "/tag?d=9999-12-31", "/tag?d=0001-01-01", "/woche?d=9999-12-31", "/tag?d=2026-02-30"):
            self.assertEqual(c.get(path)[0], 404, path)
        self.assertEqual(c.post("/eintrag/neu", d="9999-12-31", kind="vz", start="15:00", end="16:00")[0], 404)
        self.assertIn("err=", c.post("/abwesenheit/setzen", d="2027-03-01", to="9999-12-31", kind="urlaub")[1])
        self.assertEqual(c.get("/tag?u=abc")[0], 403)                     # fremde Konten: gar nicht erst auswerten
        lead = self.client("leitung")
        for path in ("/tag?u=abc", "/tag?u=999999", "/monat?u=1e5", "/woche?u=-1"):
            self.assertEqual(lead.get(path)[0], 404, path)
        status, _, body = lead.post("/feiertage/neu", **{"from": "9999-12-31", "kind": "feiertag", "name": "x"})
        self.assertEqual(status, 200)
        self.assertIn("Bitte das Datum „Von“ eintragen", body)
        self.assertEqual(lead.post("/mitarbeitende/speichern", id="abc", name="x")[0], 404)
        self.assertEqual(lead.get("/protokoll?seite=abc")[0], 200)
        self.assertEqual(lead.get("/protokoll?seite=-5&u=1")[0], 200)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "fehler.log")))

    def test_seltsame_cookies(self):
        for cookie in ("a,b=1", "x@y=1; sid=", "(k)=v", "foo[bar]=1"):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            conn.request("GET", "/login", headers={"Cookie": cookie})
            self.assertEqual(conn.getresponse().status, 200, cookie)
            conn.close()
        c = self.client("gruen")
        c.cookie = "foo[bar]=1; (k)=v; " + c.cookie                       # sid hinter kaputten Cookies wird trotzdem gefunden
        self.assertEqual(c.get("/tag")[0], 200)

    def test_meldung_nur_mit_signatur(self):
        c = Client(self.port)
        self.assertNotIn("Bitte hier anmelden", c.get("/login?err=Bitte+hier+anmelden:+boese.example")[2])
        self.assertNotIn("Bitte hier anmelden", c.get("/login?err=Bitte+hier+anmelden&sig=abc")[2])
        self.assertNotIn("Bitte hier anmelden", c.get("/login?err=Bitte+hier+anmelden&sig=%C3%A4%C3%B6")[2])
        status, loc, _ = c.login("gruen", "falsch")
        self.assertIn("&sig=", loc)
        self.assertIn("Benutzername oder Passwort ist falsch", c.get(again(loc))[2])
        self.sql("DELETE FROM login_fails")

    def test_sitzung_nur_als_hash_gespeichert(self):
        c = self.client("gruen")
        raw = c.cookie.split("=", 1)[1]
        tokens = [r["token"] for r in self.sql("SELECT token FROM sessions")]
        self.assertNotIn(raw, tokens)
        self.assertIn(db.token_hash(raw), tokens)
        thief = Client(self.port)
        thief.cookie = "sid=" + db.token_hash(raw)                        # Wert aus einer Sicherung reicht nicht zum Anmelden
        self.assertEqual(thief.get("/tag")[:2], (303, "/login"))

    def test_sperre_haelt_bei_gleichzeitigen_anfragen(self):
        self.sql("DELETE FROM login_fails")
        results = []

        def attempt(pw):
            results.append(Client(self.port).login("kurz", pw)[1])

        threads = [threading.Thread(target=attempt, args=("geraten",)) for _ in range(30)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM login_fails WHERE key='u:kurz'")[0]["n"], db.LOCK_USER)
        self.assertEqual(len([r for r in results if "falsch" in r]), db.LOCK_USER)       # genau 5 Versuche, nicht mehr
        self.assertEqual(len([r for r in results if "Zu viele" in r]), 30 - db.LOCK_USER)
        self.assertIn("Zu viele", Client(self.port).login("kurz", PW)[1])                # auch das richtige Passwort wartet
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM audit WHERE action='Anmeldung gesperrt' AND user_id=?",
                                  self.uid("kurz"))[0]["n"], 1)
        # Leitung setzt ein neues Passwort -> Sperre ist aufgehoben
        lead, uid = self.client("leitung"), self.uid("kurz")
        form = dict(id=uid, name="Kim Kurz", username="kurz", password="ganz-neu-99", role="mitarbeiter", vacation="30",
                    start_date="2026-10-01", start_balance="0:00", active="1", base="23:00", vz="4:00",
                    von0="08:00", bis0="17:00", von1="14:00", bis1="17:00", von2="08:00", bis2="17:00", von3="14:00", bis3="17:00")
        self.assertIn("Gespeichert", lead.post("/mitarbeitende/speichern", **form)[1])
        self.assertEqual(Client(self.port).login("kurz", "ganz-neu-99")[1], "/")
        self.sql("DELETE FROM login_fails")

    def test_keine_doppelten_eintraege_bei_gleichzeitigen_anfragen(self):
        clients = [self.client("blau") for _ in range(3)]
        results = []

        def send(c, path, form):
            results.append(c.post(path, **form)[1])

        jobs_ = [(c, "/eintrag/neu", dict(d="2027-05-03", kind="mehr", start="15:00", end="17:00")) for c in clients for _ in range(5)]
        jobs_ += [(c, "/abwesenheit/setzen", dict(d="2027-05-04", kind="urlaub")) for c in clients for _ in range(5)]
        threads = [threading.Thread(target=send, args=j) for j in jobs_]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        uid = self.uid("blau")
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM entries WHERE user_id=? AND day='2027-05-03' AND cancelled=0", uid)[0]["n"], 1)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM absences WHERE user_id=? AND day='2027-05-04' AND cancelled=0", uid)[0]["n"], 1)
        self.assertEqual(len([r for r in results if "Gespeichert" in r or "Urlaub eingetragen" in r]), 2)
        self.assertEqual(len(results), 30)

    def test_protokoll_blaettern(self):
        lead, uid = self.client("leitung"), self.uid("gruen")
        con = db.connect()
        for i in range(450):
            db.log(con, uid, uid, "2027-01-04", "Eintrag neu", "", f"Zeile {i}")
        con.commit()
        con.close()
        first = lead.get(f"/protokoll?u={uid}")[2]
        self.assertIn("Zeile 449", first)
        self.assertNotIn("Zeile 100<", first)
        self.assertIn("Ältere", first)
        self.assertNotIn("Neuere", first)
        self.assertIn(f"/protokoll?u={uid}&amp;seite=1" if "&amp;" in first else f"/protokoll?u={uid}&seite=1", first)
        last = lead.get(f"/protokoll?u={uid}&seite=2")[2]
        self.assertIn("Zeile 0<", last)
        self.assertIn("Neuere", last)
        self.assertNotIn("Ältere", last)
        self.assertIn("Keine Einträge", lead.get(f"/protokoll?u={uid}&seite=99")[2])

    def test_csv_export(self):
        c, lead = self.client("gruen"), self.client("leitung")
        c.post("/eintrag/neu", d="2027-06-01", kind="vz", start="15:00", end="16:00", note="=HYPERLINK(\"http://boese\")")
        c.post("/eintrag/neu", d="2027-06-01", kind="kern", start="7:00", end="13:00")
        c.post("/eintrag/neu", d="2027-06-01", kind="vz", start="10:00", end="10:00")           # ungültig, wird nicht gespeichert
        c.post("/eintrag/neu", d="2027-06-01", kind="mehr", start="18:00", end="19:00", note="+49 Anruf")
        text = lead.get("/export/zeiten.csv")[2]
        rows = [r for r in csv.reader(io.StringIO(text), delimiter=";") if len(r) > 2 and r[1] == "2027-06-01"]
        self.assertEqual([r[3] for r in rows], ["7:00", "15:00", "18:00"])                       # nach Uhrzeit, nicht als Text
        self.assertTrue(rows[1][6].startswith("'="))
        self.assertTrue(rows[2][6].startswith("'+"))
        salden = lead.get("/export/salden.csv")[2]
        self.assertIn(";+46:00;", salden)                                                        # Zahlen bleiben unverändert

    def test_sicherung_faellt_auf_standardordner_zurueck(self):
        lead = self.client("leitung")
        blocker = os.path.join(self.dir, "kein-ordner")
        open(blocker, "w").close()
        bad = os.path.join(blocker, "sicherung")                          # liegt „in“ einer Datei: nicht anlegbar
        self.sql("INSERT INTO settings VALUES('backup_dir',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", bad)
        with mock.patch("builtins.print"):
            jobs.tick()
            jobs.tick()
        fallback = os.path.join(self.dir, "backups", f"kita-{date.today().isoformat()}.db")
        self.assertTrue(os.path.exists(fallback))                         # Ersatz-Sicherung im Standardordner
        self.assertTrue(self.sql("SELECT value FROM settings WHERE key='backup_last_error'")[0]["value"])
        self.assertIn("Datensicherung in den eingestellten Ordner klappt nicht", lead.get("/leitung")[2])
        self.assertNotIn("Datensicherung in den eingestellten Ordner klappt nicht", self.client("gruen").get("/tag")[2])
        self.sql("UPDATE settings SET value='' WHERE key='backup_dir'")
        os.remove(fallback)
        jobs.tick()                                                       # Ordner wieder erreichbar -> Fehler verschwindet
        self.assertEqual(self.sql("SELECT value FROM settings WHERE key='backup_last_error'")[0]["value"], "")
        self.assertNotIn("klappt nicht", lead.get("/leitung")[2])

    def test_http_auf_https_port_wird_umgeleitet(self):
        cert, key = os.path.join(self.dir, "cert.pem"), os.path.join(self.dir, "key.pem")
        try:
            with mock.patch("builtins.print"):
                app.make_cert(cert, key)
        except SystemExit:
            self.skipTest("kein OpenSSL")
        srv = app.make_server("127.0.0.1", 0, cert, key)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            for _ in range(5):
                plain = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                plain.request("GET", "/woche")
                r = plain.getresponse()
                self.assertEqual((r.status, r.getheader("Location")), (301, f"https://127.0.0.1:{port}/woche"))
                plain.close()
            c = Client(port, tls=True)
            self.assertEqual(c.login("gruen")[1], "/")
            self.assertEqual(c.get("/tag")[0], 200)
        finally:
            srv.shutdown()
            srv.server_close()
            app.SECURE = False

    def test_zweiter_start_auf_gleichem_port(self):
        if os.name != "nt":
            self.skipTest("betrifft nur Windows")
        self.assertRaises(OSError, app.make_server, "127.0.0.1", self.port)

    def test_altes_format_bekommt_austrittsfeld(self):
        saved = db.DB_PATH
        db.DB_PATH = os.path.join(self.dir, "v02.db")
        try:
            con = db.connect()
            con.executescript(db.SCHEMA.replace(",\n  end_date TEXT NOT NULL DEFAULT ''", ""))
            self.assertNotIn("end_date", {r[1] for r in con.execute("PRAGMA table_info(users)")})
            con.execute("INSERT INTO users(username,pw,name,role,start_date) VALUES('a','x','A','mitarbeiter','2026-10-01')")
            con.execute("INSERT INTO sessions VALUES('klartext-token',1,?)", (datetime.now().isoformat(),))
            con.commit()
            con.close()
            db.init()
            con = db.connect()
            self.assertEqual(con.execute("SELECT end_date FROM users").fetchone()[0], "")
            self.assertEqual(con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)       # Klartext-Sitzungen entfernt
            self.assertEqual(db.get_setting(con, "demo"), "")                                     # kein Beispiel-Hinweis auf echten Daten
            con.close()
        finally:
            db.DB_PATH = saved


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
