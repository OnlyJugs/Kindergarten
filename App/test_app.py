"""Die App als Ganzes: startet den Server mit einer Wegwerf-Datenbank und spielt die Abläufe über HTTP durch
(Rechte T14, Historie T15, Abwesenheit von–bis, Dienstplan ab Stichtag, Sicherung, E-Mail, HTTPS ...).
Start:  python -m unittest -v"""
import http.client
import os
import shutil
import sqlite3
import ssl
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta
from unittest import mock
from urllib.parse import quote, unquote_plus, urlencode

TMP = tempfile.mkdtemp(prefix="kita-test-")
os.environ["KITA_DB"] = os.path.join(TMP, "app.db")

import app  # noqa: E402
import calc  # noqa: E402
import db  # noqa: E402
import jobs  # noqa: E402

PW = "kita1234"
OLD_SCHEMA = """
CREATE TABLE users(
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, pw TEXT NOT NULL,
  name TEXT NOT NULL, role TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
  base INTEGER NOT NULL DEFAULT 0, vz INTEGER NOT NULL DEFAULT 0,
  vacation INTEGER NOT NULL DEFAULT 30, start_date TEXT NOT NULL,
  start_balance INTEGER NOT NULL DEFAULT 0);
CREATE TABLE schedule(
  user_id INTEGER NOT NULL, weekday INTEGER NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL,
  PRIMARY KEY(user_id, weekday));
CREATE TABLE entries(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, day TEXT NOT NULL,
  start INTEGER NOT NULL, end INTEGER NOT NULL, kind TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '', cancelled INTEGER NOT NULL DEFAULT 0);
CREATE TABLE absences(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, day TEXT NOT NULL, kind TEXT NOT NULL,
  cancelled INTEGER NOT NULL DEFAULT 0);
CREATE TABLE closures(day TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL);
CREATE TABLE audit(
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, by_id INTEGER NOT NULL, user_id INTEGER,
  day TEXT, action TEXT NOT NULL, old TEXT NOT NULL DEFAULT '', new TEXT NOT NULL DEFAULT '');
CREATE TABLE sessions(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created TEXT NOT NULL);
"""


class Client:
    def __init__(self, port, tls=False):
        self.port, self.tls, self.cookie, self.set_cookie = port, tls, None, ""

    def request(self, method, path, form=None, headers=None):
        if self.tls:
            conn = http.client.HTTPSConnection("127.0.0.1", self.port, timeout=20, context=ssl._create_unverified_context())
        else:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        headers = dict(headers or {})
        body = None
        if self.cookie:
            headers["Cookie"] = self.cookie
        if form is not None:
            body = urlencode(form)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        conn.request(method, path, body, headers)
        r = conn.getresponse()
        data = r.read().decode("utf-8", "replace")
        self.set_cookie = r.getheader("Set-Cookie") or ""
        if self.set_cookie:
            self.cookie = self.set_cookie.split(";")[0]
        loc = unquote_plus(r.getheader("Location") or "")
        conn.close()
        return r.status, loc, data

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, **form):
        return self.request("POST", path, form)

    def login(self, user, pw=PW):
        return self.post("/login", username=user, password=pw)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.makedirs(TMP, exist_ok=True)
        cls.dir = tempfile.mkdtemp(prefix="kita-", dir=TMP)
        db.DB_PATH = os.path.join(cls.dir, "app.db")
        db.init()
        cls.srv = app.make_server("127.0.0.1", 0)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def client(self, user=None):
        c = Client(self.port)
        if user:
            status, loc, _ = c.login(user)
            self.assertEqual((status, loc), (303, "/"), f"Anmeldung {user}")
        return c

    def sql(self, query, *args):
        con = db.connect()
        try:
            rows = con.execute(query, args).fetchall()
            con.commit()
            return rows
        finally:
            con.close()

    def uid(self, username):
        return self.sql("SELECT id FROM users WHERE username=?", username)[0]["id"]

    def day(self, username, d):
        con = db.connect()
        try:
            u = con.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
            return db.days(con, u, d, d)[0]
        finally:
            con.close()


class Rechte(Base):
    def test_anmeldung_noetig(self):
        c = self.client()
        for path in ("/", "/tag", "/leitung", "/export/zeiten.csv", "/einstellungen", "/passwort"):
            self.assertEqual(c.get(path)[:2], (303, "/login"), path)
        self.assertEqual(c.login("gruen", "falsch")[1].split("?")[0], "/login")

    def test_T14_mitarbeitende_sehen_nur_sich(self):
        c, other = self.client("gruen"), self.uid("zweig")
        self.assertEqual(c.get("/tag")[0], 200)
        for path in (f"/tag?u={other}", f"/woche?u={other}", f"/monat?u={other}", "/leitung", "/protokoll",
                     "/export/zeiten.csv", "/export/salden.csv", "/mitarbeitende", f"/mitarbeitende/bearbeiten?id={other}",
                     "/feiertage"):
            status, _, body = c.get(path)
            self.assertEqual(status, 403, path)
            self.assertIn("Kein Zugriff", body)
        status, _, body = c.get("/einstellungen")                        # nur das eigene Passwort
        self.assertEqual(status, 200)
        self.assertIn("Passwort ändern", body)
        self.assertNotIn("Pausenregel", body)
        for path, form in (("/eintrag/speichern", dict(u=other, d="2027-02-01", start="15:00", end="16:00")),
                           ("/abwesenheit/tag", dict(u=other, d="2027-02-01", urlaub="1")),
                           ("/mitarbeitende/speichern", dict(name="x")), ("/einstellungen/pause", dict(on="1")),
                           ("/feiertage/neu", dict(name="x")), ("/einstellungen/sichern", dict(dir=""))):
            self.assertEqual(c.post(path, **form)[0], 403, path)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM entries WHERE user_id=? AND day='2027-02-01'", other)[0]["n"], 0)

    def test_T14_leitung_sieht_alle(self):
        c = self.client("leitung")
        status, _, body = c.get("/leitung")
        self.assertEqual(status, 200)
        for name in ("Gabi Grün", "Zoe Zweig", "Kim Kurz", "Ben Blau", "Lena Leitung"):
            self.assertIn(name, body)
        self.assertIn("Gesprächsbedarf", body)          # Ben Blau liegt über +40:00
        self.assertEqual(c.get(f"/monat?u={self.uid('zweig')}")[0], 200)

    def test_menue_drucken_und_pdf_in_allen_uebersichten(self):
        """Drucken / als PDF speichern sitzt im Menü ⋯ der Kopfzeile – nicht mehr als großer Knopf im Monatsbogen."""
        c, zweig = self.client("leitung"), self.uid("zweig")
        for path, pdf in (("/tag?d=2027-02-01", "Tag 2027-02-01 "), ("/woche?d=2027-02-03", "Woche 2027-KW05 "),
                          ("/monat?y=2027&m=2", "Monatsbogen 2027-02 "), (f"/monat?y=2027&m=2&u={zweig}", "Monatsbogen 2027-02 Zoe Zweig"),
                          ("/leitung", "Übersicht "), (f"/protokoll?u={zweig}", "Änderungsprotokoll ")):
            status, _, body = c.get(path)
            self.assertEqual(status, 200, path)
            self.assertEqual(body.count('<details class="menu noprint">'), 1, path)
            self.assertIn('onclick="kitaPrint()">Drucken</button>', body)
            self.assertIn(f'data-file="{pdf}', body)
            self.assertNotIn("Drucken / als PDF speichern", body)
        self.assertIn("Zoe Zweig", c.get(f"/protokoll?u={zweig}")[2].split('data-file="')[1].split('"')[0])
        self.assertNotIn('<details class="menu', c.get("/mitarbeitende")[2])      # nur in den Übersichten

    def test_traeger_nur_lesend(self):
        c, other = self.client("traeger"), self.uid("gruen")
        self.assertEqual(c.get("/")[1], "/leitung")
        status, _, body = c.get(f"/tag?u={other}&d=2026-11-03")
        self.assertEqual(status, 200)
        self.assertNotIn("Stornieren", body)
        self.assertNotIn("/eintrag/speichern", body)
        self.assertEqual(c.get("/protokoll")[0], 200)
        self.assertEqual(c.get("/export/salden.csv")[0], 200)
        for path, form in (("/eintrag/speichern", dict(u=other, d="2027-02-01", start="15:00", end="16:00")),
                           ("/mitarbeitende/speichern", dict(name="x")),
                           ("/feiertage/entfernen", dict(day="2026-12-25"))):
            self.assertEqual(c.post(path, **form)[0], 403, path)
        self.assertEqual(c.get("/mitarbeitende")[0], 403)
        body = c.get("/einstellungen")[2]
        self.assertIn("Passwort ändern", body)
        self.assertNotIn("Pausenregel", body)

    def test_fremde_herkunft_wird_abgelehnt(self):
        c = self.client("gruen")
        status, _, _ = c.request("POST", "/eintrag/speichern", dict(d="2027-02-02", start="15:00", end="16:00"),
                                 {"Origin": "http://boese.example"})
        self.assertEqual(status, 403)

    def test_deaktiviert_kann_sich_nicht_anmelden(self):
        victim = self.client("kurz")
        self.sql("UPDATE users SET active=0 WHERE username='kurz'")
        try:
            self.assertEqual(victim.get("/tag")[:2], (303, "/login"))
            self.assertIn("err=", Client(self.port).login("kurz")[1])
        finally:
            self.sql("UPDATE users SET active=1 WHERE username='kurz'")


class Zeiterfassung(Base):
    def test_T13_T15_eingabe_aenderung_historie(self):
        c, uid, d = self.client("gruen"), self.uid("gruen"), date(2027, 2, 1)
        self.assertIn("Ende liegt vor Beginn", c.post("/eintrag/speichern", d=d, start="17:00", end="16:00")[1])
        self.assertEqual(self.day("gruen", d).work, 0)
        self.assertIn("Gespeichert", c.post("/eintrag/speichern", d=d, start="15:00", end="16:00")[1])
        self.assertEqual(self.day("gruen", d).work, 60)
        eid = self.sql("SELECT id FROM entries WHERE user_id=? AND day=?", uid, d.isoformat())[0]["id"]
        c.post("/eintrag/speichern", d=d, start="15:00", end="16:30")                # ändern = neu speichern
        self.assertEqual(self.day("gruen", d).work, 90)
        log = self.sql("SELECT * FROM audit WHERE user_id=? AND day=? ORDER BY id DESC", uid, d.isoformat())[0]
        self.assertEqual((log["action"], log["by_id"]), ("Eintrag geändert", uid))
        self.assertIn("15:00–16:00", log["old"])
        self.assertIn("15:00–16:30", log["new"])
        # alle Felder leer = stornieren statt löschen (F29)
        c.post("/eintrag/speichern", d=d, start="", end="")
        self.assertEqual(self.day("gruen", d).work, 0)
        self.assertEqual(self.sql("SELECT cancelled FROM entries WHERE id=?", eid)[0]["cancelled"], 1)
        # Leitung und Träger sehen die Änderung im Protokoll
        self.assertIn("15:00–16:30", self.client("traeger").get(f"/protokoll?u={uid}")[2])

    def test_arbeitszeit_mit_pausen(self):
        c, uid, d = self.client("gruen"), self.uid("gruen"), "2027-02-02"
        loc = c.post("/eintrag/speichern", d=d, start="7:30", end="16:30", pause1_start="12:00", pause1_end="12:30",
                     pause2_start="10:00", pause2_end="10:15")[1]
        self.assertIn("Gespeichert", loc)
        row = self.sql("SELECT * FROM entries WHERE user_id=? AND day=? AND cancelled=0", uid, d)[0]
        self.assertEqual((row["start"], row["end"], row["pauses"]), (450, 990, "600-615,720-750"))
        day = self.day("gruen", date(2027, 2, 2))
        self.assertEqual((calc.fmt(day.work), calc.fmt(day.breaks), day.pause, calc.fmt(day.ist)), ("8:15", "0:45", 0, "8:15"))
        body = c.get(f"/tag?d={d}")[2]
        form = body.split('<form id="form"')[1].split("</form>")[0]                # die Felder zeigen den Eintrag
        for v in ('name="start" value="07:30"', 'name="end" value="16:30"', 'name="pause1_start" value="10:00"',
                  'name="pause2_end" value="12:30"'):
            self.assertIn(v, form)
        self.assertNotIn("Zu wenig Pause", body)                            # genug Pause: keine Warnung
        self.assertIn("Pause 10:00–10:15", self.sql("SELECT new FROM audit WHERE user_id=? ORDER BY id DESC", uid)[0]["new"])
        # Pause beim Ändern entfernen: die gesetzliche Pause wird wieder abgezogen
        c.post("/eintrag/speichern", d=d, start="7:30", end="16:30")
        day = self.day("gruen", date(2027, 2, 2))
        self.assertEqual((calc.fmt(day.work), day.pause), ("9:00", 30))
        body = c.get(f"/tag?d={d}")[2]
        first = body.split('<div class="side-in">')[1].split("</div>")[0]   # ganz oben in der Seitenleiste
        self.assertIn('class="side-alert"><small>Stimmt nicht', first)
        self.assertIn("Zu wenig Pause", first)
        self.assertIn("0:30 werden abgezogen", first)
        self.assertNotIn("Gearbeitet", body)                                # keine Rechenzeile mehr
        self.assertIn("Pausen", c.get("/woche?d=2027-02-02")[2])

    def test_fremden_eintrag_nicht_aenderbar(self):
        owner, d = self.client("zweig"), "2027-02-03"
        owner.post("/eintrag/speichern", d=d, start="15:00", end="16:00")
        eid = self.sql("SELECT id FROM entries WHERE user_id=? AND day=?", self.uid("zweig"), d)[0]["id"]
        c = self.client("gruen")
        self.assertEqual(c.post("/eintrag/speichern", u=self.uid("zweig"), d=d, start="15:00", end="20:00")[0], 403)
        self.assertEqual(c.post("/eintrag/speichern", u=self.uid("zweig"), d=d, start="", end="")[0], 403)
        row = self.sql("SELECT * FROM entries WHERE id=?", eid)[0]
        self.assertEqual((row["end"], row["cancelled"]), (960, 0))

    def test_krankheit_urlaub_kaestchen(self):
        c, uid, d = self.client("gruen"), self.uid("gruen"), "2027-03-15"       # Montag
        body = c.get(f"/tag?d={d}")[2]
        self.assertNotIn("Ganzer Tag abwesend", body)
        self.assertNotIn("Mehrere Tage", body)
        form = body.split('class="absence noprint">')[1].split("</form>")[0]
        self.assertIn('name="krank"', form)
        self.assertIn('name="urlaub"', form)
        self.assertNotIn("entlastung", form)
        state = lambda: [r["kind"] for r in self.sql("SELECT kind FROM absences WHERE user_id=? AND day=? AND cancelled=0", uid, d)]
        self.assertIn("Krankheit eingetragen", c.post("/abwesenheit/tag", d=d, krank="1")[1])
        self.assertEqual(state(), ["krank"])
        self.assertIn('name="krank" value="1" onchange="kitaAbsence(this)" checked', c.get(f"/tag?d={d}")[2])
        self.assertIn("Urlaub eingetragen", c.post("/abwesenheit/tag", d=d, urlaub="1")[1])     # umschalten
        self.assertEqual(state(), ["urlaub"])
        self.assertIn("zurückgenommen", c.post("/abwesenheit/tag", d=d)[1])                     # Haken weg
        self.assertEqual(state(), [])
        self.assertIn("nur Krankheit oder Urlaub", c.post("/abwesenheit/tag", d=d, krank="1", urlaub="1")[1])
        # schon Zeiten eingetragen: ankreuzen leert sie
        c.post("/eintrag/speichern", d=d, start="8:00", end="12:00")
        self.assertNotIn("disabled", c.get(f"/tag?d={d}")[2].split('class="absence noprint">')[1].split("</form>")[0])
        self.assertIn("Krankheit eingetragen", c.post("/abwesenheit/tag", d=d, krank="1")[1])
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM entries WHERE user_id=? AND day=? AND cancelled=0", uid, d)[0]["n"], 0)
        self.assertEqual(state(), ["krank"])
        c.post("/abwesenheit/tag", d=d)
        self.assertIn("kein Arbeitstag", c.post("/abwesenheit/tag", d="2027-03-13", krank="1")[1])   # Samstag
        self.assertEqual(self.client("zweig").post("/abwesenheit/tag", u=uid, d=d, krank="1")[0], 403)
        log = self.sql("SELECT action FROM audit WHERE user_id=? AND day=? ORDER BY id", uid, d)
        self.assertEqual([r["action"] for r in log][:4], ["Abwesenheit neu", "Abwesenheit storniert", "Abwesenheit neu",
                                                         "Abwesenheit storniert"])

    def test_kein_dienstplan_vorschlag_mehr(self):
        c = self.client("blau")
        body = c.get("/tag?d=2027-02-08")[2]
        self.assertNotIn("Kernzeit laut Dienstplan", body)
        self.assertNotIn("So gearbeitet", body)
        for path in ("/kern/bestaetigen", "/woche/bestaetigen"):
            self.assertEqual(c.post(path, d="2027-02-08")[0], 404, path)
        body = c.get("/woche?d=2027-02-08")[2]
        self.assertIn("Das muss ich noch machen", body)
        self.assertNotIn("Verfügungszeit Ist", body)
        self.assertNotIn("Kernzeiten der offenen Tage", body)

    def test_abwesenheit_tagessoll_und_zuruecknehmen(self):
        c, uid = self.client("kurz"), self.uid("kurz")    # arbeitet Mo–Do, dienstags nur 14–17 Uhr
        self.assertIn("Urlaub eingetragen", c.post("/abwesenheit/tag", d="2027-02-02", urlaub="1")[1])
        self.assertEqual(calc.fmt(self.day("kurz", date(2027, 2, 2)).credit), "6:45")   # T07: Tagessoll, nicht 3:00
        self.assertIn("kein Arbeitstag", c.post("/abwesenheit/tag", d="2027-02-05", krank="1")[1])
        self.assertIn("Feiertag", c.post("/abwesenheit/tag", d="2026-12-28", urlaub="1")[1])
        self.assertIn("Urlaub 2027", c.get("/monat?y=2027&m=2")[2])
        c.post("/abwesenheit/tag", d="2027-02-02")                                    # Haken weg = zurücknehmen
        self.assertEqual(self.day("kurz", date(2027, 2, 2)).credit, 0)
        # Abwesenheiten ohne Kästchen (z. B. Entlastungstag aus älteren Daten): Knopf „Zurücknehmen“
        self.sql("INSERT INTO absences(user_id,day,kind) VALUES(?,'2027-02-11','entlastung')", uid)
        self.assertIn("Zurücknehmen", c.get("/tag?d=2027-02-11")[2])
        aid = self.sql("SELECT id FROM absences WHERE user_id=? AND day='2027-02-11'", uid)[0]["id"]
        c.post("/abwesenheit/storno", id=aid)
        self.assertEqual(self.day("kurz", date(2027, 2, 11)).credit, 0)

    def test_kein_stempeln_mehr(self):
        c = self.client("blau")
        body = c.get("/tag")[2]
        self.assertNotIn("einstempeln", body.lower())
        self.assertIn('action="/eintrag/speichern"', body)                # erfasst wird über Beginn/Ende/Pausen
        for path in ("/stempel/ein", "/stempel/aus", "/stempel/verwerfen"):
            self.assertEqual(c.post(path, kind="vz")[0], 404, path)

class Verwaltung(Base):
    def person_form(self, **over):
        form = dict(name="Nina Neu", username="neu", password="geheim12", role="mitarbeiter", base="20:00", vz="2:00",
                    vacation="28", start_date="2026-12-01", start_balance="+1:30", active="1", email="nina@kita.example",
                    von0="08:00", bis0="12:00", von1="08:00", bis1="12:00", von2="08:00", bis2="12:00",
                    von3="08:00", bis3="12:00", von4="08:00", bis4="12:00")
        form.update(over)
        return form

    def test_person_anlegen_und_dienstplan_ab_stichtag(self):
        c = self.client("leitung")
        # Eingabefehler: Formular kommt mit den Eingaben zurück (kein Redirect), nichts wird gespeichert
        self.assertIn("mindestens 8 Zeichen", c.post("/mitarbeitende/speichern", **self.person_form(password="kurz"))[2])
        self.assertIn("Arbeitstag", c.post("/mitarbeitende/speichern", **{k: v for k, v in self.person_form().items()
                                                                           if not k.startswith(("von", "bis"))})[2])
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM users WHERE username='neu'")[0]["n"], 0)
        self.assertIn("Gespeichert", c.post("/mitarbeitende/speichern", **self.person_form())[1])
        self.assertIn("gibt es schon", c.post("/mitarbeitende/speichern", **self.person_form())[2])
        uid = self.uid("neu")
        self.assertEqual(self.client().login("neu", "geheim12")[1], "/")
        self.assertEqual(calc.fmt(self.day("neu", date(2026, 12, 1)).soll), "4:24")
        # ab 1.2.2027: 4-Tage-Woche mit 24:00 + 4:00 -> Tagessoll 7:00; Januar bleibt bei 4:24
        change = self.person_form(id=uid, password="", valid_from="2027-02-01", base="24:00", vz="4:00",
                                  von0="08:00", bis0="14:00", von1="08:00", bis1="14:00", von2="08:00", bis2="14:00",
                                  von3="08:00", bis3="14:00", von4="", bis4="")
        self.assertIn("Gespeichert", c.post("/mitarbeitende/speichern", **change)[1])
        self.assertEqual(calc.fmt(self.day("neu", date(2027, 1, 29)).soll), "4:24")
        self.assertEqual(calc.fmt(self.day("neu", date(2027, 2, 1)).soll), "7:00")
        self.assertFalse(self.day("neu", date(2027, 2, 5)).workday)             # Freitag jetzt frei
        plans = self.sql("SELECT * FROM plans WHERE user_id=? ORDER BY valid_from", uid)
        self.assertEqual([p["valid_from"] for p in plans], ["2026-12-01", "2027-02-01"])
        self.assertEqual(self.sql("SELECT action FROM audit WHERE user_id=? ORDER BY id DESC", uid)[0]["action"], "Dienstplan geändert")
        # unverändert speichern legt keinen dritten Plan an
        c.post("/mitarbeitende/speichern", **change)
        self.assertEqual(len(self.sql("SELECT id FROM plans WHERE user_id=?", uid)), 2)
        # bestehenden Plan berichtigen (Datum bleibt): wirkt ab dessen Stichtag
        fix = dict(change, vz="3:00")
        c.post("/mitarbeitende/speichern", **fix)
        self.assertEqual(len(self.sql("SELECT id FROM plans WHERE user_id=?", uid)), 2)
        self.assertEqual(calc.fmt(self.day("neu", date(2027, 2, 1)).soll), "6:45")
        body = c.get(f"/mitarbeitende/bearbeiten?id={uid}")[2]
        self.assertIn("Bisherige Pläne", body)
        self.assertIn("01.02.2027", body)
        # Plan löschen: der alte gilt wieder
        self.assertIn("Plan gelöscht", c.post("/mitarbeitende/plan-loeschen", id=uid, plan=plans[1]["id"])[1])
        self.assertEqual(calc.fmt(self.day("neu", date(2027, 2, 1)).soll), "4:24")
        self.assertIn("einzige Plan", c.post("/mitarbeitende/plan-loeschen", id=uid, plan=plans[0]["id"])[1])
        # deaktivieren (F01)
        c.post("/mitarbeitende/speichern", **self.person_form(id=uid, password="", active=""))
        self.assertIn("err=", self.client().login("neu", "geheim12")[1])
        # eigenes Konto nicht herabstufen
        me = self.uid("leitung")
        self.assertIn("eigene Konto", c.post("/mitarbeitende/speichern", **self.person_form(
            id=me, name="Lena Leitung", username="leitung", password="", role="mitarbeiter"))[2])
        self.assertEqual(self.sql("SELECT role FROM users WHERE id=?", me)[0]["role"], "leitung")

    def test_feiertage_vorschlagen(self):
        c = self.client("leitung")
        self.assertIn("Bitte ein Bundesland", c.get("/feiertage?jahr=2027&land=")[2])
        body = c.get("/feiertage?jahr=2027&land=NI")[2]
        self.assertIn("Karfreitag", body)
        self.assertIn("schon eingetragen", body)              # Neujahr 2027 ist in den Beispieldaten
        loc = c.post("/feiertage/uebernehmen", **{"jahr": "2027", "land": "NI", "t2027-03-26": "1", "t2027-03-29": "1",
                                                  "t2027-01-01": "1", "t2027-07-07": "1"})[1]
        self.assertIn("2 Feiertag(e)", loc)
        self.assertEqual(self.sql("SELECT name FROM closures WHERE day='2027-03-26'")[0]["name"], "Karfreitag")
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM closures WHERE day='2027-07-07'")[0]["n"], 0)
        self.assertEqual(calc.fmt(self.day("gruen", date(2027, 3, 26)).credit), "6:48")
        self.assertIn("selected", c.get("/feiertage")[2].split('value="NI"')[1][:12])    # Bundesland gemerkt
        # Schließtage als Zeitraum (Sommerferien)
        c.post("/feiertage/neu", **{"from": "2027-07-19", "to": "2027-07-30", "kind": "schliesstag", "name": "Sommerferien"})
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM closures WHERE name='Sommerferien'")[0]["n"], 12)
        c.post("/feiertage/entfernen", day="2027-07-30")
        self.assertEqual(self.day("gruen", date(2027, 7, 30)).credit, 0)

    def test_pausenregel_45(self):
        c = self.client("leitung")
        g = self.client("gruen")
        g.post("/eintrag/speichern", d="2027-02-15", start="8:00", end="18:00")
        g.post("/eintrag/speichern", d="2027-02-16", start="8:00", end="18:00")
        self.assertEqual(self.day("gruen", date(2027, 2, 16)).pause, 30)
        self.assertIn("Gespeichert", c.post("/einstellungen/pause", **{"on": "1", "from": "2027-02-16"})[1])
        self.assertEqual(self.day("gruen", date(2027, 2, 15)).pause, 30)     # vor dem Stichtag unverändert
        self.assertEqual(self.day("gruen", date(2027, 2, 16)).pause, 45)
        self.assertIn("checked", c.get("/einstellungen")[2].split('name="on"')[1][:30])
        self.assertEqual(self.sql("SELECT action FROM audit ORDER BY id DESC")[0]["action"], "Pausenregel geändert")
        c.post("/einstellungen/pause")
        self.assertEqual(self.day("gruen", date(2027, 2, 16)).pause, 30)

    def test_datensicherung(self):
        c = self.client("leitung")
        folder = os.path.join(self.dir, "sicherung")
        self.assertIn("vollständigen Pfad", c.post("/einstellungen/sichern", dir="nur-ein-name")[1])
        self.assertIn("Gesichert nach", c.post("/einstellungen/sichern", dir=folder)[1])
        path = os.path.join(folder, f"kita-{date.today().isoformat()}.db")
        self.assertTrue(os.path.exists(path))
        copy = sqlite3.connect(path)
        self.assertEqual(copy.execute("SELECT COUNT(*) FROM users").fetchone()[0],
                         self.sql("SELECT COUNT(*) n FROM users")[0]["n"])
        self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        copy.close()
        self.assertIn(folder, c.get("/einstellungen")[2])
        self.assertFalse(jobs.backup_if_due())          # heute schon gesichert
        c.post("/einstellungen/sicherung", dir="")

    def test_aufbewahrung_der_sicherungen(self):
        today = date(2027, 6, 15)
        days_ = [today - timedelta(days=i) for i in range(0, 1500)]
        gone = set(jobs.to_delete(days_, today))
        kept = sorted(set(days_) - gone)
        self.assertTrue(all(today - timedelta(days=i) in kept for i in range(31)))      # 30 Tage täglich
        self.assertIn(date(2025, 6, 1), kept)                                           # 2 Jahre zurück: Monatssicherung
        self.assertNotIn(date(2025, 6, 2), kept)
        self.assertGreaterEqual((today - kept[0]).days, 365 * 2)                        # NF09
        self.assertLess((today - kept[0]).days, 365 * 3 + 40)
        self.assertEqual(jobs.to_delete([today], today), [])

    def test_email_erinnerung(self):
        c = self.client("leitung")
        self.sql("UPDATE users SET email='gabi@kita.example' WHERE username='gruen'")
        self.sql("UPDATE users SET email='leitung@kita.example' WHERE username='leitung'")
        status, _, body = c.post("/einstellungen/mail", on="1", time="18:00", port="587", security="starttls", user="kita-post")
        self.assertEqual(status, 200)                                   # Formular kommt mit den Eingaben zurück
        self.assertIn("Für den Versand wird der Postausgangsserver gebraucht", body)
        self.assertIn('value="kita-post"', body)
        form = {"on": "1", "leitung": "1", "time": "17:30", "host": "smtp.kita.example", "port": "587", "security": "starttls",
                "user": "kita", "password": "smtp-geheim", "from": "kita@kita.example", "url": "https://kita-pc:8080"}
        sent = []

        class FakeSMTP:
            def __init__(self, host, port, timeout=None):
                self.host, self.port = host, port

            def starttls(self, context=None):
                sent.append(("starttls",))

            def login(self, user, password):
                sent.append(("login", user, password))

            def send_message(self, msg):
                sent.append(("mail", msg["To"], msg["Subject"], msg.get_content()))

            def quit(self):
                pass

        with mock.patch.object(jobs.smtplib, "SMTP", FakeSMTP):
            loc = c.post("/einstellungen/mailjetzt", **form)[1]
            self.assertIn("verschickt", loc)
            mails = {m[1]: m for m in sent if m[0] == "mail"}
            self.assertIn(("login", "kita", "smtp-geheim"), sent)
            self.assertIn("gabi@kita.example", mails)
            self.assertIn("noch nichts eingetragen", mails["gabi@kita.example"][3])
            self.assertIn("https://kita-pc:8080", mails["gabi@kita.example"][3])
            self.assertIn("Gabi Grün", mails["leitung@kita.example"][3])        # Übersicht für die Leitung
            self.assertNotIn("zweig", " ".join(mails))                           # ohne Adresse keine E-Mail
            self.assertIn("Test-E-Mail an leitung@kita.example", c.post("/einstellungen/mailtest", **form)[1])
            # Zeitsteuerung: vor der Uhrzeit nichts, danach genau einmal am Tag, nie am Wochenende
            sent.clear()
            monday = datetime(2027, 3, 1, 17, 0)
            self.assertFalse(jobs.reminders_if_due(monday))
            self.assertTrue(jobs.reminders_if_due(monday.replace(hour=17, minute=31)))
            self.assertFalse(jobs.reminders_if_due(monday.replace(hour=19)))
            self.assertFalse(jobs.reminders_if_due(datetime(2027, 3, 6, 19, 0)))
            self.assertTrue(any(m[0] == "mail" for m in sent))
        body = c.get("/einstellungen")[2]
        self.assertNotIn("smtp-geheim", body)                   # Passwort wird nicht wieder angezeigt
        self.assertIn("Letzter Lauf", body)
        c.post("/einstellungen/mail", time="18:00", port="587", security="starttls")
        self.assertEqual(self.sql("SELECT value FROM settings WHERE key='mail_on'")[0]["value"], "0")


class Sicherheit(Base):
    def test_passwort_aendern(self):
        c = self.client("zweig")
        self.assertIn("stimmt nicht", c.post("/passwort", old="falsch", new="neues-pw-1", new2="neues-pw-1")[1])
        self.assertIn("mindestens 8", c.post("/passwort", old=PW, new="kurz", new2="kurz")[1])
        self.assertIn("nicht gleich", c.post("/passwort", old=PW, new="neues-pw-1", new2="neues-pw-2")[1])
        other = self.client("zweig")                                   # zweite Sitzung auf anderem Gerät
        self.assertIn("geändert", c.post("/passwort", old=PW, new="neues-pw-1", new2="neues-pw-1")[1])
        self.assertEqual(c.get("/tag")[0], 200)                        # eigene Sitzung bleibt
        self.assertEqual(other.get("/tag")[:2], (303, "/login"))       # andere wird abgemeldet
        self.assertIn("err=", Client(self.port).login("zweig", PW)[1])
        self.assertEqual(Client(self.port).login("zweig", "neues-pw-1")[1], "/")
        self.assertEqual(self.sql("SELECT action FROM audit WHERE user_id=? ORDER BY id DESC", self.uid("zweig"))[0]["action"],
                         "Passwort geändert")
        stored = self.sql("SELECT pw FROM users WHERE username='zweig'")[0]["pw"]
        self.assertNotIn("neues-pw-1", stored)                         # NF06: nur gehasht

    def test_traeger_darf_passwort_aendern(self):
        c = self.client("traeger")
        self.assertEqual(c.get("/passwort")[:2], (303, "/einstellungen"))   # alte Adresse leitet weiter
        self.assertIn('action="/passwort"', c.get("/einstellungen")[2])
        self.assertIn("geändert", c.post("/passwort", old=PW, new="traeger-neu-1", new2="traeger-neu-1")[1])

    def test_sperre_nach_fehlversuchen(self):
        self.sql("DELETE FROM login_fails")
        c = Client(self.port)
        for _ in range(db.LOCK_USER):
            self.assertIn("falsch", c.login("blau", "geraten")[1])
        self.assertIn("Zu viele Fehlversuche", c.login("blau", PW)[1])           # auch das richtige Passwort wartet
        self.assertEqual(self.sql("SELECT action FROM audit WHERE user_id=? ORDER BY id DESC", self.uid("blau"))[0]["action"],
                         "Anmeldung gesperrt")
        self.assertEqual(Client(self.port).login("gruen")[1], "/")               # andere sind nicht betroffen
        self.sql("UPDATE login_fails SET at=? WHERE key='u:blau'",
                 (datetime.now() - timedelta(minutes=db.LOCK_MINUTES + 1)).isoformat(timespec="seconds"))
        self.assertEqual(Client(self.port).login("blau")[1], "/")                # nach 15 Minuten wieder frei
        self.sql("DELETE FROM login_fails")

    def test_abmelden_und_sitzungsablauf(self):
        c = self.client("gruen")
        second = self.client("gruen")
        c.post("/logout")
        self.assertEqual(c.get("/tag")[:2], (303, "/login"))
        self.assertEqual(second.get("/tag")[0], 200)                    # Abmelden betrifft nur dieses Gerät
        self.sql("UPDATE sessions SET created=? WHERE token=?",
                 (datetime.now() - timedelta(days=db.SESSION_DAYS + 1)).isoformat(),
                 db.token_hash(second.cookie.split("=", 1)[1]))
        self.assertEqual(second.get("/tag")[:2], (303, "/login"))

    def test_eingaben_werden_maskiert(self):
        c = self.client("gruen")
        loc = c.post("/eintrag/speichern", d="2027-02-22", start="<script>alert(1)</script>", end="16:00")[1]
        body = c.get(quote(loc.split("#")[0], safe="/?=&"))[2]
        self.assertNotIn("<script>alert(1)", body)
        self.assertIn("&lt;script&gt;", body)
        self.assertNotIn("<b>x</b>", c.get("/tag?msg=%3Cb%3Ex%3C/b%3E")[2])

    def test_https(self):
        cert, key = os.path.join(self.dir, "cert.pem"), os.path.join(self.dir, "key.pem")
        try:
            app.make_cert(cert, key)
        except SystemExit as ex:
            self.skipTest(f"kein OpenSSL: {str(ex)[:60]}")
        srv = app.make_server("127.0.0.1", 0, cert, key)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            c = Client(srv.server_address[1], tls=True)
            self.assertEqual(c.get("/login")[0], 200)
            self.assertEqual(c.login("gruen")[1], "/")
            self.assertIn("Secure", c.set_cookie)
            self.assertEqual(c.get("/tag")[0], 200)
            # unverschlüsselte Anfrage an den HTTPS-Port legt den Server nicht lahm
            plain = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
            try:
                plain.request("GET", "/login")
                plain.getresponse()
            except Exception:
                pass
            self.assertEqual(c.get("/woche")[0], 200)
        finally:
            srv.shutdown()
            srv.server_close()
            app.SECURE = False


class Darstellung(Base):
    """Dunkler Modus: Auto (wie das Gerät), Hell oder Dunkel – pro Gerät im Cookie gemerkt."""

    def test_standard_folgt_dem_geraet(self):
        body = self.client().get("/login")[2]
        self.assertIn('data-theme="auto"', body)
        self.assertIn('<meta name="color-scheme" content="light dark">', body)
        self.assertIn('<summary title="Darstellung: Automatisch" aria-label="Darstellung: Automatisch">', body)
        self.assertIn('value="auto" aria-pressed="true"', body)

    def test_umschalten_merkt_sich_die_wahl(self):
        c = self.client("gruen")
        sid = c.cookie
        status, loc, _ = c.post("/darstellung", theme="dunkel", back="/woche?d=2027-02-22&msg=x&sig=y")
        self.assertEqual((status, loc), (303, "/woche?d=2027-02-22"))     # gleiche Seite, alte Meldung weg
        self.assertIn("theme=dunkel; Max-Age=31536000", c.set_cookie)
        c.cookie = f"{sid}; theme=dunkel"      # der Browser schickt beide Cookies
        body = c.get("/tag")[2]
        self.assertIn('data-theme="dunkel"', body)
        self.assertIn('<meta name="color-scheme" content="dark">', body)
        self.assertIn('<summary title="Darstellung: Dunkel" aria-label="Darstellung: Dunkel">', body)
        self.assertIn('value="dunkel" aria-pressed="true"', body)
        c.post("/darstellung", theme="auto", back="/tag")
        self.assertEqual(c.set_cookie, "theme=; Max-Age=0; Path=/")

    def test_ohne_anmeldung_und_als_traeger(self):
        self.assertEqual(self.client().post("/darstellung", theme="hell", back="/login")[:2], (303, "/login"))
        self.assertEqual(self.client("traeger").post("/darstellung", theme="hell", back="/leitung")[:2], (303, "/leitung"))

    def test_keine_fremden_ziele_oder_werte(self):
        c = self.client()
        for back in ("//example.com/tag", "https://example.com/", "/eintrag/speichern", "/gibtsnicht", "\\\\x"):
            self.assertEqual(c.post("/darstellung", theme="dunkel", back=back)[1], "/", back)
        c.post("/darstellung", theme="<b>", back="/login")
        self.assertEqual(c.set_cookie, "theme=; Max-Age=0; Path=/")
        c.cookie = 'theme=x"><b>'
        body = c.get("/login")[2]
        self.assertIn('data-theme="auto"', body)


class Umstellung(unittest.TestCase):
    """Eine Datenbank im Stand 0.1 wird beim Start umgestellt, ohne dass sich Salden ändern."""

    def test_migration(self):
        saved = db.DB_PATH
        folder = tempfile.mkdtemp(prefix="kita-alt-", dir=TMP)
        db.DB_PATH = os.path.join(folder, "kita.db")
        try:
            con = sqlite3.connect(db.DB_PATH)
            con.executescript(OLD_SCHEMA)
            con.execute("INSERT INTO users(id,username,pw,name,role,base,vz,start_date,start_balance) "
                        "VALUES(1,'a',?,'Anna Alt','mitarbeiter',1500,120,'2026-10-01',105)", (db.hash_pw(PW),))
            con.execute("INSERT INTO users(id,username,pw,name,role,start_date) VALUES(2,'t','x','Träger','traeger','2026-10-01')")
            for wd in range(5):
                con.execute("INSERT INTO schedule VALUES(1,?,480,780)", (wd,))
            for d in calc.daterange(date(2026, 10, 1), date(2026, 10, 31)):
                if d.weekday() < 5:
                    con.execute("INSERT INTO entries(user_id,day,start,end,kind) VALUES(1,?,480,810,'kern')", (d.isoformat(),))
            con.execute("INSERT INTO audit(at,by_id,user_id,day,action) VALUES('2026-10-02T08:00:00',1,1,'2026-10-01','Eintrag neu')")
            con.commit()
            con.close()

            db.init()
            db.init()   # zweiter Start: nichts mehr zu tun
            con = db.connect()
            u = con.execute("SELECT * FROM users WHERE id=1").fetchone()
            self.assertNotIn("base", u.keys())
            self.assertEqual(u["email"], "")
            p = db.person(con, u)
            self.assertEqual([(pl.valid_from, pl.base, pl.vz, len(pl.schedule)) for pl in p.plans],
                             [(date(2026, 10, 1), 1500, 120, 5)])
            # Oktober 2026: 22 Arbeitstage × (5:30 − 5:24) = +2:12, plus Startsaldo 1:45
            self.assertEqual(calc.fmt(db.balance_before(con, u, date(2026, 11, 1)), True), "+3:57")
            self.assertEqual(con.execute("SELECT COUNT(*) FROM audit").fetchone()[0], 1)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM plans WHERE user_id=2").fetchone()[0], 0)
            self.assertTrue(db.check_pw(PW, u["pw"]))
            self.assertEqual(con.execute("SELECT name FROM sqlite_master WHERE name='schedule'").fetchone(), None)
            con.close()
            saved_copies = [f for f in os.listdir(os.path.join(folder, "backups")) if f.startswith("kita-vor-update-")]
            self.assertEqual(len(saved_copies), 1)
            old = sqlite3.connect(os.path.join(folder, "backups", saved_copies[0]))
            self.assertEqual(old.execute("SELECT COUNT(*) FROM schedule").fetchone()[0], 5)
            old.close()
        finally:
            db.DB_PATH = saved


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()


class Seitenleiste(Base):
    def legacy_entries(self, user, d, *blocks):
        """Tage aus älteren Versionen konnten mehrere Einträge haben – direkt in die Datenbank schreiben."""
        for s, e in blocks:
            self.sql("INSERT INTO entries(user_id,day,start,end,kind) VALUES(?,?,?,?,'arbeit')", self.uid(user), d, s, e)

    """Tagesseite: rechts der letzte offene oder fehlerhafte Tag, darunter die letzten 7 Tage (ersetzt den gelben Hinweis)."""

    def last_workday(self, user):
        d = date.today() - timedelta(days=1)
        while not (self.day(user, d).workday and not self.day(user, d).reason):
            d -= timedelta(days=1)
        return d

    def test_letzter_offener_tag_und_sieben_tage(self):
        c, uid = self.client("gruen"), self.uid("gruen")
        d = self.last_workday("gruen")
        self.sql("UPDATE entries SET cancelled=1 WHERE user_id=? AND day>=?", uid, d.isoformat())
        self.sql("UPDATE absences SET cancelled=1 WHERE user_id=? AND day>=?", uid, d.isoformat())
        if self.day("gruen", date.today()).workday:                         # heute hat Vorrang -> eintragen
            c.post("/eintrag/speichern", d=date.today().isoformat(), start="8:00", end="12:00")
        body = c.get("/tag")[2]
        side = body.split('<aside class="side noprint">')[1].split("</aside>")[0]
        self.assertIn(f"{d.day}.{d.month}.{d.year}", side.split("<hr>")[0])         # oben: der letzte offene Tag
        self.assertIn("Nichts eingetragen", side)
        self.assertEqual(side.split("<hr>")[0].count("<small>"), 1)                 # oben nur ein Hinweis …
        self.assertIn('class="side-alert"', side.split("<hr>")[0])                  # … immer rot
        self.assertEqual(side.split("<hr>")[1].count("<li"), 7)
        self.assertIn("Heute", side)
        self.assertNotIn("ist noch nichts eingetragen", body)                       # kein gelber Hinweis mehr
        # sobald etwas eingetragen ist, ist der Tag nicht mehr offen
        c.post("/eintrag/speichern", d=d.isoformat(), start="8:00", end="14:00")
        side = c.get("/tag")[2].split('<aside class="side noprint">')[1].split("<hr>")[0]
        self.assertNotIn(f"{d.day}.{d.month}.{d.year}", side)
        self.sql("UPDATE absences SET cancelled=0 WHERE user_id=?", uid)
        self.sql("INSERT INTO absences(user_id, day, kind) SELECT ?, day, 'urlaub' FROM (SELECT DISTINCT day FROM entries "
                 "WHERE user_id=? AND cancelled=1 AND day>?)", uid, uid, d.isoformat())
        for x in range(1, 61):
            day = date.today() - timedelta(days=x)
            if self.day("gruen", day).open:
                self.sql("INSERT INTO absences(user_id, day, kind) VALUES(?,?,'urlaub')", uid, day.isoformat())
        side = c.get("/tag")[2].split('<div class="side-in">')[1].split("<hr>")[0]
        self.assertIn("Alles eingetragen", c.get("/tag")[2])

    def test_reihenfolge_oben(self):
        """Oben genau ein roter Hinweis: 1. stimmt nicht (angezeigter Tag), 2. fehlt noch (angezeigter Tag),
        3. letzter vergangener Tag."""
        c, d = self.client("zweig"), self.last_workday("zweig")
        self.sql("UPDATE entries SET cancelled=1 WHERE user_id=? AND day=?", self.uid("zweig"), d.isoformat())
        c.post("/eintrag/speichern", d=d.isoformat(), start="7:00", end="15:00")          # 8 Stunden ohne Pause
        today = date.today().isoformat()
        side = c.get("/tag")[2].split('<div class="side-in">')[1].split("<hr>")[0]
        heads = [h.split("</small>")[0] for h in side.split("<small>")[1:]]
        self.assertEqual(len(heads), 1)
        if self.day("zweig", date.today()).workday:
            self.assertEqual(heads[0], "Fehlt noch")
            c.post("/eintrag/speichern", d=today, start="8:00", end="12:00")
            side = c.get("/tag")[2].split('<div class="side-in">')[1].split("<hr>")[0]
        self.assertIn("<small>Stimmt nicht</small>", side)                          # vergangener Fehler, rot
        self.assertIn(f"{d.day}.{d.month}.{d.year}", side)
        side = c.get(f"/tag?d={d.isoformat()}")[2].split('<div class="side-in">')[1].split("<hr>")[0]
        self.assertEqual(side.split("<small>")[1].split("</small>")[0], "Stimmt nicht")
        self.assertNotIn(today, side.split("<small>Stimmt nicht")[1].split("</div>")[0])

    def test_automatisch_speichern(self):
        """Tagesseite: nur Felder, kein Knopf, keine Liste. Jeder Speichervorgang ersetzt die Arbeitszeit des Tages."""
        c, uid, d = self.client("gruen"), self.uid("gruen"), "2027-02-02"
        q = lambda: [tuple(r) for r in self.sql("SELECT start,end,pauses FROM entries WHERE user_id=? AND day=? AND cancelled=0", uid, d)]
        body = c.get(f"/tag?d={d}")[2]
        form = body.split('<form id="form"')[1].split("</form>")[0]
        self.assertIn('oninput="kitaAutosave(this)"', form)
        self.assertNotIn("Eintragen", body)
        self.assertNotIn("automatisch gespeichert", body)
        self.assertIn("<noscript>", form)                                              # ohne JavaScript: Speichern
        loc = c.post("/eintrag/speichern", d=d, start="8:00", end="16:30")[1]
        self.assertTrue(loc.endswith("#form"))
        self.assertEqual(q(), [(480, 990, "")])
        body = c.get(f"/tag?d={d}")[2]
        self.assertNotIn("Stornieren", body)                                           # keine Liste mehr
        self.assertNotIn('class="blocks"', body)
        self.assertIn('name="start" value="08:00"', body)
        c.post("/eintrag/speichern", d=d, start="8:00", end="16:30", pause1_start="12:00", pause1_end="12:30")
        c.post("/eintrag/speichern", d=d, start="8:00", end="16:30", pause1_start="12:00", pause1_end="12:30")
        self.assertEqual(q(), [(480, 990, "720-750")])
        log = lambda: [r["action"] for r in self.sql("SELECT action FROM audit WHERE user_id=? AND day=? ORDER BY id", uid, d)]
        self.assertEqual(log(), ["Eintrag neu", "Eintrag geändert"])                     # gleiche Werte: kein Protokoll
        pause = c.get(f"/tag?d={d}")[2].split('class="grid pause-row"')[1]
        self.assertIn("Pause Beginn", pause)
        self.assertIn('value="12:00"', pause)
        self.assertIn("bad=end", c.post("/eintrag/speichern", d=d, start="17:00", end="16:00")[1])
        c.post("/eintrag/speichern", d=d, start="", end="")                            # alles leer: Tag gelöscht
        self.assertEqual(q(), [])
        self.assertEqual(log()[-1], "Eintrag storniert")
        # alte Tage mit mehreren Einträgen werden beim Speichern zu einem zusammengefasst
        self.legacy_entries("gruen", d, (420, 660), (720, 900))                        # alter Stand: zwei Einträge
        form = c.get(f"/tag?d={d}")[2].split('<form id="form"')[1]
        self.assertIn('name="start" value="07:00"', form)
        self.assertIn('name="pause1_start" value="11:00"', form)
        c.post("/eintrag/speichern", d=d, start="7:00", end="15:00", pause1_start="11:00", pause1_end="12:00")
        self.assertEqual(q(), [(420, 900, "660-720")])
        self.assertEqual(self.client("zweig").post("/eintrag/speichern", u=uid, d=d, start="8:00", end="9:00")[0], 403)

    def test_woche_und_monat_wie_heute(self):
        c, d = self.client("gruen"), "2027-02-03"
        self.legacy_entries("gruen", d, (420, 660), (720, 900))                        # alter Stand: zwei Einträge
        for path in (f"/woche?d={d}", f"/monat?d={d}"):
            body = c.get(path)[2]
            self.assertIn('<aside class="side noprint">', body, path)                  # Seitenleiste wie auf Heute
            self.assertIn(f'<input type="date" name="d"', body.split('class="datenav')[1], path)
            self.assertLess(body.index('class="cards"'), body.index('class="datenav'), path)
            self.assertIn("7:00–15:00", body, path)                                       # ein Eintrag wie in den Feldern
            self.assertIn("Pause 11:00–12:00", body, path)
        self.assertIn("Monatsbogen Februar 2027", c.get(f"/monat?d={d}")[2])
        self.assertIn("Monatsbogen März 2027", c.get("/monat?y=2027&m=3")[2])               # alte Links gehen weiter

    def test_leitung_sieht_probleme_des_ganzen_teams(self):
        lead, uid, today = self.client("leitung"), self.uid("zweig"), date.today()
        d = self.last_workday("zweig")
        self.sql("UPDATE entries SET cancelled=1 WHERE user_id=? AND day=?", uid, d.isoformat())
        self.client("zweig").post("/eintrag/speichern", d=d.isoformat(), start="7:00", end="15:00")   # zu wenig Pause
        for path in ("/tag", "/woche", "/monat"):
            top = lead.get(path)[2].split('<div class="side-in">')[1].split("<hr>")[0]
            self.assertEqual(top.count("<small>"), 1, path)                           # weiter nur ein Hinweis, rot
            self.assertIn('class="side-alert"><small>Stimmt nicht', top, path)        # Fehler vor Lücken
            self.assertIn(f"Zoe Zweig, ", top, path)
            self.assertIn(f"{d.day}.{d.month}.{d.year}</a>", top, path)
            self.assertIn(f"u={uid}", top.replace("&amp;", "&"), path)
            self.assertIn("weitere", top, path)                                      # Demo: andere Tage sind offen
        # Mitarbeitende sehen weiter nur sich selbst
        self.assertNotIn("Zoe Zweig", self.client("gruen").get("/tag")[2].split('<div class="side-in">')[1].split("<hr>")[0])

    def test_keine_gruene_meldung(self):
        c = self.client("gruen")
        loc = c.post("/eintrag/speichern", d="2027-02-01", start="15:00", end="16:00")[1]
        self.assertIn("msg=", loc)
        self.assertNotIn('class="msg"', c.get(loc)[2])
        self.assertIn("err=", c.post("/eintrag/speichern", d="2027-02-01", start="16", end="15")[1])   # Fehler bleiben
