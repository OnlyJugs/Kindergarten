"""Tests zu den Funden der zweiten Prüfung (Nachprüfung der Korrekturen).
Start:  python -m unittest -v"""
import csv
import http.client
import io
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import unittest
from datetime import date, datetime, timedelta
from unittest import mock
from urllib.parse import quote

from test_app import PW, TMP, Base, Client   # setzt KITA_DB auf eine Wegwerf-Datenbank

import app  # noqa: E402
import calc  # noqa: E402
import db  # noqa: E402
import jobs  # noqa: E402

H = 60
HERE = os.path.dirname(os.path.abspath(__file__))
WEEK = lambda s, e, n=5: {**{f"von{w}": s for w in range(n)}, **{f"bis{w}": e for w in range(n)}}
ZWEIG = dict(name="Zoe Zweig", username="zweig", password="", role="mitarbeiter", vacation="30", start_date="2026-10-01",
             start_balance="0:00", active="1", base="20:00", vz="2:30", **WEEK("08:00", "12:00"))
BLAU = dict(name="Ben Blau", username="blau", password="", role="mitarbeiter", vacation="30", start_date="2026-10-01",
            start_balance="+46:00", active="1", base="25:00", vz="3:30", **WEEK("08:00", "13:00"))
GRUEN = dict(name="Gabi Grün", username="gruen", password="", role="mitarbeiter", vacation="30", start_date="2026-10-01",
             start_balance="0:00", active="1", base="30:00", vz="4:00", **WEEK("07:30", "13:30"))


def again(loc):
    """Weiterleitungsziel so aufrufen, wie es ein Browser täte (ohne Sprungziel)."""
    return quote(loc.split("#")[0], safe="/?=&")


class Rechnen(unittest.TestCase):
    def test_zeiten_ausserhalb_der_erfassung_zaehlen_nicht(self):
        plan = calc.Plan(date(2026, 10, 1), 25 * H, 120, {i: (480, 780) for i in range(5)})
        p = calc.Person(plans=[plan], start_date=date(2026, 10, 7), end_date=date(2026, 10, 30))
        for d in (date(2026, 10, 5), date(2026, 11, 2)):
            day = calc.compute_day(p, d, [(480, 900, "kern")])
            self.assertEqual((day.ist, day.soll, day.diff, day.pause), (0, 0, 0, 0), d)
            self.assertEqual(len(day.blocks), 1)                         # bleibt sichtbar, zählt aber nicht
        inside = calc.compute_day(p, date(2026, 10, 7), [(480, 900, "kern")])
        self.assertEqual((inside.kern, inside.pause, inside.ist), (420, 30, 390))


class Dienstplan(Base):
    def plans(self, name):
        return self.sql("SELECT * FROM plans WHERE user_id=? ORDER BY valid_from", self.uid(name))

    def saldo(self, name):
        con = db.connect()
        try:
            u = con.execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
            return db.balance_today(con, u, date.today())
        finally:
            con.close()

    def test_neuer_stichtag_im_normalen_formular_verschiebt_nichts(self):
        lead, uid = self.client("leitung"), self.uid("zweig")
        first, second = self.plans("zweig")
        self.assertIn('name="plan" value=""', lead.get(f"/mitarbeitende/bearbeiten?id={uid}")[2])
        before = self.saldo("zweig")
        # „ab März wieder die alten Zeiten“: nur das Datum ändern, Werte wie angezeigt
        self.assertIn("Gespeichert", lead.post("/mitarbeitende/speichern", **dict(ZWEIG, id=uid, plan="", valid_from="2027-03-01"))[1])
        now = self.plans("zweig")
        self.assertEqual([(p["id"], p["valid_from"]) for p in now[:2]], [(first["id"], "2026-10-01"), (second["id"], "2027-01-01")])
        self.assertEqual((now[2]["valid_from"], now[2]["vz"]), ("2027-03-01", 150))
        self.assertEqual(self.saldo("zweig"), before)                    # Vergangenheit unverändert
        self.assertEqual(calc.fmt(self.day("zweig", date(2026, 10, 15)).soll), "4:30")
        self.assertEqual(calc.fmt(self.day("zweig", date(2027, 1, 15)).soll), "4:42")
        self.assertEqual(calc.fmt(self.day("zweig", date(2027, 3, 1)).soll), "4:30")
        # ein altes, noch offenes Formular mit Plan-Kennung darf den ersten Plan nicht über einen anderen hinweg schieben
        body = lead.post("/mitarbeitende/speichern", **dict(ZWEIG, id=uid, plan=first["id"], valid_from="2027-04-01"))[2]
        self.assertIn("kann nicht über den Plan vom 01.01.2027 hinweg verschoben werden", body)
        self.assertEqual([p["valid_from"] for p in self.plans("zweig")], ["2026-10-01", "2027-01-01", "2027-03-01"])
        self.assertEqual(self.saldo("zweig"), before)

    def test_plan_gezielt_bearbeiten(self):
        lead, uid = self.client("leitung"), self.uid("kurz")
        kurz = dict(name="Kim Kurz", username="kurz", password="", role="mitarbeiter", vacation="30", start_date="2026-10-01",
                    start_balance="0:00", active="1", base="23:00", vz="4:00",
                    von0="08:00", bis0="17:00", von1="14:00", bis1="17:00", von2="08:00", bis2="17:00", von3="14:00", bis3="17:00")
        self.assertIn("Gespeichert", lead.post("/mitarbeitende/speichern", **dict(kurz, id=uid, valid_from="2027-02-01", vz="3:00"))[1])
        old, new = self.plans("kurz")
        page = lead.get(f"/mitarbeitende/bearbeiten?id={uid}&plan={new['id']}")[2]
        self.assertIn(f'name="plan" value="{new["id"]}"', page)
        self.assertIn("Sie bearbeiten den Plan, der bisher ab <b>01.02.2027</b> gilt", page)
        self.assertIn('value="3:00"', page)
        # Datum und Zeiten zugleich ändern: derselbe Plan wird geändert, es entsteht kein zusätzlicher
        form = dict(kurz, id=uid, plan=new["id"], valid_from="2027-02-15", vz="2:00")
        self.assertIn("Gespeichert", lead.post("/mitarbeitende/speichern", **form)[1])
        self.assertEqual([(p["id"], p["valid_from"], p["vz"]) for p in self.plans("kurz")],
                         [(old["id"], "2026-10-01", 240), (new["id"], "2027-02-15", 120)])
        log = self.sql("SELECT action, old, new FROM audit WHERE user_id=? ORDER BY id DESC", uid)[0]
        self.assertEqual(log["action"], "Dienstplan berichtigt")
        self.assertIn("ab 01.02.2027", log["old"])
        self.assertIn("ab 15.02.2027", log["new"])
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM plan_days WHERE plan_id=?", new["id"])[0]["n"], 4)

    def test_nur_datum_ohne_wirkung_wird_gemeldet(self):
        lead, uid = self.client("leitung"), self.uid("gruen")
        status, _, body = lead.post("/mitarbeitende/speichern", **dict(GRUEN, id=uid, plan="", valid_from="2027-02-01"))
        self.assertEqual(status, 200)
        self.assertIn("gilt ohnehin schon genau dieser Plan", body)
        self.assertIn('class="bad"', body.split('name="valid_from"')[1][:200])
        self.assertEqual(len(self.plans("gruen")), 1)

    def test_grundarbeitszeit_null_wird_abgelehnt(self):
        lead = self.client("leitung")
        form = dict(name="Nora Null", username="null", password="geheim12", role="mitarbeiter", vacation="30",
                    start_date="2026-12-01", start_balance="0:00", active="1", base="0:00", vz="2:00", **WEEK("08:00", "12:00"))
        status, _, body = lead.post("/mitarbeitende/speichern", **form)
        self.assertEqual(status, 200)
        self.assertIn("Bitte die Grundarbeitszeit pro Woche eintragen", body)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM users WHERE username='null'")[0]["n"], 0)


class Austritt(Base):
    def row(self, name="blau"):
        return self.sql("SELECT active, end_date FROM users WHERE username=?", name)[0]

    def test_deaktivieren_und_wieder_aktivieren(self):
        lead, c, uid, today = self.client("leitung"), self.client("blau"), self.uid("blau"), date.today()
        later = today + timedelta(days=7 - today.weekday())             # nächster Montag
        self.assertIn("Gespeichert", c.post("/eintrag/neu", d=later, kind="mehr", start="15:00", end="16:00")[1])
        form = dict(BLAU, id=uid)
        # Haken „Aktiv“ entfernt, obwohl später noch Zeiten stehen: gleiche Prüfung wie bei einem eingetragenen Enddatum
        status, _, body = lead.post("/mitarbeitende/speichern", **dict(form, active=""))
        self.assertEqual(status, 200)
        self.assertIn(f"Nach heute sind schon Zeiten eingetragen (letzter Tag: {later.strftime('%d.%m.%Y')})", body)
        self.assertEqual(tuple(self.row()), (1, ""))
        self.sql("UPDATE entries SET cancelled=1 WHERE user_id=? AND day=?", uid, later.isoformat())
        self.assertIn("Gespeichert", lead.post("/mitarbeitende/speichern", **dict(form, active=""))[1])
        self.assertEqual(tuple(self.row()), (0, today.isoformat()))
        self.assertEqual(Client(self.port).login("blau")[0:2][1].startswith("/login"), True)   # kann sich nicht mehr anmelden
        # am selben Tag wieder aktivieren, „Erfassung bis“ steht noch auf heute: Rückfrage statt stiller Sperre ab morgen
        status, _, body = lead.post("/mitarbeitende/speichern", **dict(form, end_date=today.isoformat()))
        self.assertEqual(status, 200)
        self.assertIn(f"wieder aktiv, aber die Erfassung endet am {today.strftime('%d.%m.%Y')}", body)
        self.assertEqual(tuple(self.row()), (0, today.isoformat()))
        # deaktiviert ohne Enddatum gibt es nicht mehr
        body = lead.post("/mitarbeitende/speichern", **dict(form, active="", end_date=""))[2]
        self.assertIn("Deaktivierte Personen brauchen ein Datum", body)
        self.assertIn("Gespeichert", lead.post("/mitarbeitende/speichern", **dict(form, end_date=""))[1])
        self.assertEqual(tuple(self.row()), (1, ""))

    def test_stempel_und_ende_der_erfassung(self):
        lead, c, uid, today = self.client("leitung"), self.client("zweig"), self.uid("zweig"), date.today()
        yesterday = (today - timedelta(days=1)).isoformat()
        with mock.patch.object(app, "now_minutes", return_value=14 * H):
            self.assertIn("Eingestempelt", c.post("/stempel/ein", kind="vz")[1])
        # Ende vor dem Tag des offenen Stempels: wird abgelehnt
        body = lead.post("/mitarbeitende/speichern", **dict(ZWEIG, id=uid, end_date=yesterday))[2]
        self.assertIn("es ist eingestempelt", body)
        self.assertEqual(self.row("zweig")["end_date"], "")
        # steht das Ende trotzdem schon (älterer Stand), entsteht beim Ausstempeln kein Eintrag außerhalb der Erfassung
        self.sql("UPDATE users SET end_date=? WHERE id=?", yesterday, uid)
        with mock.patch.object(app, "now_minutes", return_value=15 * H):
            loc = c.post("/stempel/aus")[1]
        self.assertIn("bitte den Stempel verwerfen", loc)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM entries WHERE user_id=? AND day=? AND start=?",
                                  uid, today.isoformat(), 14 * H)[0]["n"], 0)
        self.sql("UPDATE users SET end_date='' WHERE id=?", uid)

    def test_leitung_verwirft_fremden_stempel(self):
        lead, c, uid, today = self.client("leitung"), self.client("gruen"), self.uid("gruen"), date.today()
        workday = self.day("gruen", today).workday
        self.sql("DELETE FROM entries WHERE user_id=? AND day=?", uid, today.isoformat())
        with mock.patch.object(app, "now_minutes", return_value=7 * H + 30):
            self.assertIn("Eingestempelt", c.post("/stempel/ein", kind="kern")[1])
        page = lead.get(f"/tag?u={uid}")[2]
        self.assertIn("eingestempelt und noch nicht ausgestempelt", page)
        self.assertIn("Stempel verwerfen", page)
        if workday:
            self.assertIn("eingestempelt", lead.post("/abwesenheit/setzen", u=uid, d=today, kind="krank")[1])
        self.assertEqual(self.client("zweig").post("/stempel/verwerfen", u=uid)[0], 403)        # andere Mitarbeitende nicht
        self.assertEqual(len(self.sql("SELECT 1 FROM stamps WHERE user_id=?", uid)), 1)
        self.assertIn("Stempel verworfen", lead.post("/stempel/verwerfen", u=uid, d=today)[1])
        self.assertEqual(len(self.sql("SELECT 1 FROM stamps WHERE user_id=?", uid)), 0)
        log = self.sql("SELECT * FROM audit WHERE user_id=? ORDER BY id DESC", uid)[0]
        self.assertEqual((log["action"], log["by_id"], log["old"]), ("Stempel verworfen", self.uid("leitung"), "eingestempelt um 7:30"))
        if workday:
            self.assertIn("Krankheit eingetragen", lead.post("/abwesenheit/setzen", u=uid, d=today, kind="krank")[1])
        self.assertNotIn("noch nicht ausgestempelt", lead.get(f"/tag?u={uid}")[2])

    def test_abwesenheit_und_zeit_aus_altem_stand_wird_gemeldet(self):
        uid = self.uid("kurz")
        self.sql("INSERT INTO absences(user_id,day,kind) VALUES(?,'2026-11-02','urlaub')", uid)   # dort steht schon Kernzeit
        page = self.client("leitung").get("/leitung")[2]
        self.assertIn("Abwesenheit <b>und</b> Arbeitszeit zugleich", page)
        self.assertIn(f"/tag?u={uid}&d=2026-11-02", page.replace("&amp;", "&"))
        self.assertIn("Kim Kurz, 02.11.2026", page)
        self.assertNotIn("Arbeitszeit zugleich", self.client("traeger").get("/leitung")[2])
        day = self.client("leitung").get(f"/tag?u={uid}&d=2026-11-02")[2]
        self.assertIn("Zurücknehmen", day)                                # beides lässt sich auflösen
        self.assertIn("Stornieren", day)
        self.sql("UPDATE absences SET cancelled=1 WHERE user_id=? AND day='2026-11-02'", uid)
        self.assertNotIn("Arbeitszeit zugleich", self.client("leitung").get("/leitung")[2])


class Formulare(Base):
    def test_zeitformular_behaelt_eingaben(self):
        c, d = self.client("gruen"), "2027-04-12"
        status, loc, _ = c.post("/eintrag/neu", d=d, kind="mehr", start="15:00", end="14:00", note="Elternabend <b>")
        self.assertEqual(status, 303)
        self.assertTrue(loc.endswith("#form"), loc)
        for part in ("r=1", "art=mehr", "von=15:00", "bis=14:00", "notiz=Elternabend <b>", "bad=end", "&sig="):
            self.assertIn(part, loc)
        page = c.get(again(loc))[2]
        self.assertIn("Ende liegt vor Beginn", page)
        form = page.split('<form id="form"')[1].split("</form>")[0]
        self.assertIn('name="start" value="15:00"', form)
        self.assertIn('name="end" value="14:00"', form)
        self.assertIn('value="Elternabend &lt;b&gt;"', form)
        self.assertIn('<option value="mehr" selected>', form)
        self.assertEqual(form.count('class="bad"'), 1)
        self.assertIn('class="bad"', form.split('name="end"')[1][:300])
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM entries WHERE day=?", d)[0]["n"], 0)
        # Überschneidung: beide Zeitfelder markiert
        self.assertIn("Gespeichert", c.post("/eintrag/neu", d=d, kind="mehr", start="15:00", end="16:00")[1])
        loc = c.post("/eintrag/neu", d=d, kind="vz", start="15:30", end="17:00")[1]
        self.assertIn("bad=start,end", loc)
        # Ändern: das Änderungsformular bleibt offen und zeigt die getippten Werte
        eid = self.sql("SELECT id FROM entries WHERE day=? AND cancelled=0", d)[0]["id"]
        loc = c.post("/eintrag/aendern", id=eid, kind="vz", start="abc", end="17:00", note="Mappen")[1]
        self.assertIn(f"edit={eid}", loc)
        self.assertIn("bad=start", loc)
        page = c.get(again(loc))[2]
        form = page.split('<form id="form"')[1].split("</form>")[0]
        self.assertIn("Eintrag ändern", form)
        self.assertIn('name="start" value="abc"', form)
        self.assertIn('name="end" value="17:00"', form)
        self.assertIn('value="Mappen"', form)
        self.assertEqual(self.sql("SELECT start, end, kind FROM entries WHERE id=?", eid)[0]["start"], 15 * H)
        # ohne Fehler: leeres Formular wie bisher
        self.assertIn('name="start" value=""', c.get(f"/tag?d={d}")[2])

    def test_email_einstellungen_behalten_eingaben(self):
        lead = self.client("leitung")
        form = {"on": "1", "leitung": "1", "time": "24:00", "host": "smtp.kita.example", "port": "587", "security": "ssl",
                "user": "kita", "from": "kita@kita.example", "url": "https://kita-pc:8080"}
        status, _, body = lead.post("/einstellungen/mail", **form)
        self.assertEqual(status, 200)
        self.assertIn("Bitte eine Uhrzeit von 00:00 bis 23:59 eintragen", body)
        mail = body.split('id="mail"')[1].split("</form>")[0]
        for kept in ('value="smtp.kita.example"', 'value="kita@kita.example"', 'value="https://kita-pc:8080"', 'value="kita"',
                     'name="time" value="24:00"', '<option value="ssl" selected>', 'name="on" value="1" checked'):
            self.assertIn(kept, mail)
        self.assertIn('class="bad"', mail.split('name="time"')[1][:300])
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM settings WHERE key='mail_host'")[0]["n"], 0)      # nichts gespeichert
        for field, value, text in (("port", "99999", "Port prüfen"), ("port", "abc", "Port prüfen"), ("from", "kita", "Absender"),
                                   ("url", "kita-pc", "http://"), ("host", "", "Postausgangsserver")):
            body = lead.post("/einstellungen/mail", **dict(form, time="18:00", **{field: value}))[2]
            self.assertIn(text, body, field)
            self.assertIn('class="bad"', body.split('id="mail"')[1].split(f'name="{field}"')[1][:300], field)
        self.assertIn("Gespeichert", lead.post("/einstellungen/mail", **dict(form, time="23:59"))[1])
        self.assertEqual(self.sql("SELECT value FROM settings WHERE key='mail_time'")[0]["value"], "23:59")
        # ein schon gespeichertes „24:00“ (älterer Stand) führt nicht mehr dazu, dass nie etwas verschickt wird
        self.sql("UPDATE settings SET value='24:00' WHERE key='mail_time'")
        with mock.patch.object(jobs, "send_reminders", return_value=(0, [])) as send:
            self.assertFalse(jobs.reminders_if_due(datetime(2026, 12, 9, 23, 58)))
            self.assertTrue(jobs.reminders_if_due(datetime(2026, 12, 9, 23, 59)))
        self.assertEqual(send.call_count, 1)
        self.sql("UPDATE settings SET value='0' WHERE key='mail_on'")

    def test_schliesstage_ueberschreiben_nichts(self):
        lead = self.client("leitung")
        loc = lead.post("/feiertage/neu", **{"from": "2026-12-21", "to": "2026-12-27", "kind": "schliesstag", "name": "Winterpause"})[1]
        self.assertIn("5 Tage eingetragen", loc)
        self.assertIn("schon eingetragen und unverändert: 25.12., 26.12.", loc)
        rows = {r["day"]: (r["kind"], r["name"]) for r in self.sql("SELECT * FROM closures WHERE day BETWEEN '2026-12-21' AND '2026-12-27'")}
        self.assertEqual(rows["2026-12-25"], ("feiertag", "1. Weihnachtstag"))
        self.assertEqual(rows["2026-12-24"], ("schliesstag", "Winterpause"))
        self.assertEqual(len(rows), 7)
        status, _, body = lead.post("/feiertage/neu", **{"from": "2026-12-25", "kind": "schliesstag", "name": "Heiligabend-Ersatz"})
        self.assertEqual(status, 200)
        self.assertIn("Am 25.12.2026 ist schon „1. Weihnachtstag“ eingetragen", body)
        self.assertIn('value="Heiligabend-Ersatz"', body)
        self.assertIn('name="from" value="2026-12-25" required class="bad"', body)
        self.assertIn('<option value="schliesstag" selected>', body)
        body = lead.post("/feiertage/neu", **{"from": "2027-05-14", "to": "2027-05-13", "kind": "schliesstag", "name": "Brückentag"})[2]
        self.assertIn("„Bis“ muss nach „Von“ liegen", body)
        self.assertIn('value="Brückentag"', body)
        body = lead.post("/feiertage/neu", **{"from": "2027-05-14", "kind": "schliesstag", "name": " "})[2]
        self.assertIn("Bitte eine Bezeichnung eintragen", body)
        self.assertIn('name="from" value="2027-05-14"', body)
        self.assertEqual(len(self.sql("SELECT 1 FROM closures WHERE day LIKE '2027-05-%'")), 0)
        self.assertIn("Gespeichert", lead.post("/feiertage/neu", **{"from": "2027-05-14", "kind": "schliesstag", "name": "Brückentag"})[1])

    def test_salden_export_laufender_monat(self):
        lead, today = self.client("leitung"), date.today()
        text = lead.get("/export/salden.csv")[2].lstrip("﻿")
        rows = list(csv.reader(io.StringIO(text), delimiter=";"))
        self.assertEqual(rows[0], ["Name", "Monat", "Übertrag", "Ist", "Soll", "Differenz", "Saldo", "Stand"])
        con = db.connect()
        try:
            for u in con.execute("SELECT * FROM users WHERE role!='traeger'").fetchall():
                mine = [r for r in rows if r[0] == u["name"]]
                self.assertEqual(mine[-1][1], f"{today.year}-{today.month:02d}")
                self.assertEqual(mine[-1][7], f"laufend, Stand {today.strftime('%d.%m.%Y')}")
                self.assertEqual(mine[-1][6], calc.fmt(db.balance_today(con, u, today), True), u["name"])   # wie in der Übersicht
                self.assertTrue(all(r[7] == "abgeschlossen" for r in mine[:-1]))
                for a, b in zip(mine, mine[1:]):
                    self.assertEqual(a[6], b[2])                         # Saldo = Übertrag des Folgemonats
        finally:
            con.close()


class Betrieb(Base):
    def raw(self, request):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        try:
            s.sendall(request)
            return s.recv(200).decode("latin-1")
        finally:
            s.close()

    def test_kaputte_adressen_geben_eine_antwort(self):
        self.assertIn(" 400 ", self.raw(b"GET http://[::1/tag HTTP/1.1\r\nHost: x\r\n\r\n").split("\r\n")[0])
        c = self.client("gruen")
        status = c.request("POST", "/eintrag/neu", dict(d="2027-02-02", kind="vz", start="15:00", end="16:00"), {"Origin": "http://["})[0]
        self.assertEqual(status, 403)
        self.assertEqual(c.get("/tag")[0], 200)                           # Server läuft weiter
        self.assertFalse(os.path.exists(os.path.join(self.dir, "fehler.log")))

    def test_speicherfehler_gibt_fehlerseite_und_logeintrag(self):
        c = self.client("gruen")

        def impatient(path=None):
            con = sqlite3.connect(path or db.DB_PATH, timeout=0.4)
            con.row_factory = sqlite3.Row
            return con

        reader = sqlite3.connect(db.DB_PATH)
        cur = reader.execute("SELECT * FROM entries")
        cur.fetchone()                                                   # hält eine Lesesperre: Speichern kann nicht abschließen
        try:
            with mock.patch.object(db, "connect", impatient), mock.patch.object(sys, "stderr", io.StringIO()):
                status, loc, body = c.post("/eintrag/neu", d="2027-06-07", kind="vz", start="15:00", end="16:00")
        finally:
            cur.close()
            reader.close()
        self.assertEqual((status, loc), (500, ""))
        self.assertIn("Da ist etwas schiefgegangen", body)
        with open(os.path.join(self.dir, "fehler.log"), encoding="utf-8") as fh:
            self.assertIn("database is locked", fh.read())
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM entries WHERE day='2027-06-07'")[0]["n"], 0)
        self.assertIn("Gespeichert", c.post("/eintrag/neu", d="2027-06-07", kind="vz", start="15:00", end="16:00")[1])
        os.remove(os.path.join(self.dir, "fehler.log"))

    def test_zweiter_start_auch_mit_anderer_adresse(self):
        if os.name != "nt":
            self.skipTest("betrifft nur Windows")
        self.assertRaises(OSError, app.make_server, "0.0.0.0", self.port)     # wie start.bat + start-netz.bat
        srv = app.make_server("127.0.0.1", 0)
        port = srv.server_address[1]
        srv.server_close()
        app.make_server("127.0.0.1", port).server_close()                 # Neustart direkt danach geht

    def start(self, *args, database=None):
        env = dict(os.environ, KITA_DB=database or os.path.join(self.dir, "start.db"), PYTHONIOENCODING="utf-8")
        return subprocess.run([sys.executable, os.path.join(HERE, "app.py"), "--no-jobs", *args], cwd=self.dir, env=env,
                              capture_output=True, text=True, encoding="utf-8", timeout=60)

    def test_startmeldungen(self):
        run = self.start("--port", str(self.port))
        self.assertNotEqual(run.returncode, 0)
        self.assertIn(f"Port {self.port} ist belegt", run.stderr)
        run = self.start("--port", "0", "--cert", os.path.join(self.dir, "fehlt.pem"), "--key", os.path.join(self.dir, "fehlt.pem"))
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("Die App konnte nicht gestartet werden", run.stderr)
        self.assertNotIn("ist belegt", run.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "start.db")))  # bei einem Startfehler entsteht keine Datenbank
        run = self.start("--port", "0", "--leer", database=db.DB_PATH)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("stehen aber schon Daten", run.stderr)

    def test_leerer_anfang_ohne_beispieldaten(self):
        saved = db.DB_PATH
        db.DB_PATH = os.path.join(self.dir, "leer.db")
        try:
            self.assertFalse(db.has_users())
            pw = db.init(demo=False)
            self.assertTrue(db.has_users())
            self.assertIsNone(db.init(demo=False))                       # zweiter Aufruf legt nichts mehr an
            self.assertEqual([tuple(r) for r in self.sql("SELECT username, role, active FROM users")], [("leitung", "leitung", 1)])
            for table in ("entries", "absences", "closures", "plans"):
                self.assertEqual(self.sql(f"SELECT COUNT(*) n FROM {table}")[0]["n"], 0, table)
            c = Client(self.port)
            self.assertEqual(c.login("leitung", PW)[1].startswith("/login"), True)          # kein bekanntes Passwort
            self.assertEqual(c.login("leitung", pw)[1], "/")
            self.assertNotIn("kita1234", Client(self.port).get("/login")[2])
            for path in ("/tag", "/woche", "/monat", "/leitung", "/mitarbeitende", "/protokoll", "/feiertage", "/einstellungen",
                         "/export/salden.csv", "/export/zeiten.csv", f"/mitarbeitende/bearbeiten?id={self.uid('leitung')}"):
                self.assertEqual(c.get(path)[0], 200, path)
            form = dict(id=self.uid("leitung"), name="Lea Echt", username="lea", password="", role="leitung", vacation="30",
                        start_date="2026-12-01", start_balance="+3:15", active="1", base="30:00", vz="2:30", **WEEK("08:00", "14:30"))
            self.assertIn("Gespeichert", c.post("/mitarbeitende/speichern", **form)[1])
            self.assertEqual(calc.fmt(self.day("lea", date(2026, 12, 1)).soll), "6:30")
            self.assertEqual(c.get("/tag")[0], 200)
        finally:
            db.DB_PATH = saved

    def test_sicherungshinweis(self):
        lead, today = self.client("leitung"), date.today()
        blocker = os.path.join(self.dir, "kein-ordner")
        open(blocker, "w").close()
        self.sql("INSERT INTO settings VALUES('backup_dir',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 os.path.join(blocker, "sicherung"))
        error = lambda: self.sql("SELECT value FROM settings WHERE key='backup_last_error'")[0]["value"]
        with mock.patch("builtins.print"):
            jobs.tick()
            self.assertTrue(error().startswith(f"seit {today.strftime('%d.%m.%Y')}: "))
            self.sql("UPDATE settings SET value='seit 01.12.2026: alter Text' WHERE key='backup_last_error'")
            jobs.tick()
        self.assertTrue(error().startswith("seit 01.12.2026: "))         # Datum des ersten Fehlers bleibt
        self.assertNotIn("alter Text", error())
        self.assertIn("seit 01.12.2026", lead.get("/leitung")[2])
        # Laufwerk wieder da, die Sicherung von heute liegt schon dort: Hinweis verschwindet sofort
        good = os.path.join(self.dir, "ziel")
        os.makedirs(good)
        shutil.copy(db.DB_PATH, os.path.join(good, f"kita-{today.isoformat()}.db"))
        self.sql("UPDATE settings SET value=? WHERE key='backup_dir'", good)
        jobs.tick()
        self.assertEqual(error(), "")
        self.assertNotIn("klappt nicht", lead.get("/leitung")[2])
        self.sql("UPDATE settings SET value='' WHERE key='backup_dir'")


class Umstellung(Base):
    def test_update_traegt_austritt_nach_und_sichert_vorher(self):
        saved = db.DB_PATH
        folder = os.path.join(self.dir, "alt")
        os.makedirs(folder)
        db.DB_PATH = os.path.join(folder, "kita.db")
        try:
            con = db.connect()
            con.executescript(db.SCHEMA.replace(",\n  end_date TEXT NOT NULL DEFAULT ''", ""))
            self.assertNotIn("end_date", {r[1] for r in con.execute("PRAGMA table_info(users)")})
            add = lambda name, role, active: con.execute(
                "INSERT INTO users(username,pw,name,role,active,start_date) VALUES(?,?,?,?,?,'2026-10-01')",
                (name, "x", name.title(), role, active)).lastrowid
            boss, weg, nix, da = add("chefin", "leitung", 1), add("weg", "mitarbeiter", 0), add("nix", "mitarbeiter", 0), add("da", "mitarbeiter", 1)
            for uid in (weg, da):
                db.save_plan(con, uid, date(2026, 10, 1), 25 * H, 120, {i: (480, 780) for i in range(5)})
                con.execute("INSERT INTO entries(user_id,day,start,end,kind) VALUES(?,'2026-10-30',480,780,'kern')", (uid,))
            con.execute("INSERT INTO audit(at,by_id,user_id,action,old,new) VALUES('2026-11-05T10:00:00',?,?,'Stammdaten geändert',"
                        "'Weg, weg, Mitarbeitende, aktiv','Weg, weg, Mitarbeitende, deaktiviert')", (boss, weg))
            con.commit()
            con.close()
            db.init()
            copies = [n for n in os.listdir(os.path.join(folder, "backups")) if n.startswith("kita-vor-update-")]
            self.assertEqual(len(copies), 1)                             # Sicherung vor der Umstellung
            old = sqlite3.connect(os.path.join(folder, "backups", copies[0]))
            self.assertNotIn("end_date", {r[1] for r in old.execute("PRAGMA table_info(users)")})
            old.close()
            ends = {r["username"]: r["end_date"] for r in self.sql("SELECT username, end_date FROM users")}
            self.assertEqual(ends, {"chefin": "", "weg": "2026-11-05", "nix": "2026-10-01", "da": ""})
            notes = self.sql("SELECT * FROM audit WHERE action LIKE 'Erfassung bis nachgetragen%' ORDER BY user_id")
            self.assertEqual([(n["user_id"], n["by_id"]) for n in notes], [(weg, boss), (nix, boss)])
            con = db.connect()
            u = con.execute("SELECT * FROM users WHERE id=?", (weg,)).fetchone()
            frozen = db.balance_before(con, u, date(2026, 11, 6))
            self.assertEqual(db.balance_before(con, u, date(2027, 6, 1)), frozen)      # kein Soll mehr nach dem Austritt
            con.close()
            db.init()                                                    # zweiter Start: nichts doppelt
            self.assertEqual(len(self.sql("SELECT 1 FROM audit WHERE action LIKE 'Erfassung bis nachgetragen%'")), 2)
            self.assertEqual(len([n for n in os.listdir(os.path.join(folder, "backups")) if n.startswith("kita-vor-update-")]), 1)
        finally:
            db.DB_PATH = saved


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
