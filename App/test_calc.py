"""Rechenregeln: Testfälle T01–T13 und T16 aus der Anforderungsanalyse, dazu Dienstplan ab Stichtag,
45-Minuten-Regel und Feiertage.   Start:  python -m unittest -v"""
import os
import tempfile
import unittest
from datetime import date, timedelta

os.environ.setdefault("KITA_DB", os.path.join(tempfile.mkdtemp(), "unused.db"))

import calc  # noqa: E402
import db  # noqa: E402
import holidays  # noqa: E402
from calc import fmt  # noqa: E402

H = 60
MON = date(2026, 11, 2)  # ein Montag
WEEK = {i: (8 * H, 13 * H) for i in range(5)}


def t(text):
    return calc.parse_clock(text)


def person(base, vz, sched=None):
    return calc.Person(plans=[calc.Plan(date(2026, 1, 1), base, vz, sched or WEEK)], start_date=date(2026, 1, 1))


def week(p, blocks=None, absences=None, start=MON):
    blocks, absences = blocks or {}, absences or {}
    return calc.total([calc.compute_day(p, start + timedelta(days=i), blocks.get(i, []), absences.get(i))
                       for i in range(7)])


class Rechenregeln(unittest.TestCase):
    def test_T01_tagessoll(self):
        self.assertEqual(fmt(calc.daily_target(25 * H, 2 * H, 5)), "5:24")
        self.assertEqual(fmt(calc.daily_target(30 * H, 4 * H, 5)), "6:48")
        self.assertEqual(fmt(calc.daily_target(20 * H, 150, 5)), "4:30")

    def test_T02_pause(self):
        net = lambda *b: fmt(sum(e - s for s, e in b) - calc.pause_deduction(list(b)))
        self.assertEqual(net((t("8:00"), t("14:00"))), "6:00")
        self.assertEqual(net((t("8:00"), t("15:00"))), "6:30")
        self.assertEqual(net((t("8:00"), t("13:00")), (t("14:00"), t("17:00"))), "8:00")
        self.assertEqual(net((t("8:00"), t("17:00"))), "8:30")
        # Lücke unter 30 Minuten zählt nicht als Pause
        self.assertEqual(net((t("8:00"), t("12:00")), (t("12:20"), t("15:20"))), "6:30")

    def test_pause_45_minuten_regel(self):
        ded = lambda *b: calc.pause_deduction(list(b), long_rule=True)
        self.assertEqual(ded((t("8:00"), t("17:00"))), 30)                               # genau 9:00 -> 30
        self.assertEqual(ded((t("8:00"), t("17:01"))), 45)                               # über 9:00 -> 45
        self.assertEqual(ded((t("8:00"), t("12:30")), (t("13:00"), t("18:30"))), 15)     # 30 gemacht -> 15 fehlen
        self.assertEqual(ded((t("8:00"), t("12:30")), (t("13:15"), t("18:45"))), 0)      # 45 am Stück
        self.assertEqual(ded((t("8:00"), t("10:00")), (t("10:15"), t("13:00")), (t("13:30"), t("18:30"))), 0)  # 15 + 30
        self.assertEqual(ded((t("8:00"), t("11:00")), (t("11:15"), t("14:00")), (t("14:15"), t("18:30"))), 45)  # nur 15er-Lücken
        self.assertEqual(ded((t("8:00"), t("14:00"))), 0)
        self.assertEqual(ded((t("8:00"), t("15:00"))), 30)
        # ohne die Einstellung bleibt es bei 30 Minuten
        self.assertEqual(calc.pause_deduction([(t("8:00"), t("19:00"))]), 30)

    def test_pause_45_gilt_erst_ab_stichtag(self):
        p = person(25 * H, 2 * H)
        p.long_pause_from = MON + timedelta(days=1)
        block = [(t("8:00"), t("18:00"), "kern")]
        self.assertEqual(calc.compute_day(p, MON, block).pause, 30)
        self.assertEqual(calc.compute_day(p, MON + timedelta(days=1), block).pause, 45)

    def test_T03_bloecke(self):
        p = person(25 * H, 2 * H)
        d = calc.compute_day(p, MON, [(t("6:15"), t("6:30")), (t("16:00"), t("17:00")), (t("17:00"), t("17:15"))])
        self.assertEqual(fmt(d.work), "1:30")
        self.assertEqual(d.pause, 0)

    def test_T04_woche(self):
        p = person(25 * H, 2 * H)
        b = {i: [(8 * H, 13 * H, "kern")] for i in range(5)}
        b[1].append((t("15:00"), t("16:00"), "vz"))
        b[2].append((t("18:00"), t("19:00"), "vz"))
        b[3].append((t("16:15"), t("17:00"), "vz"))
        w = week(p, b)
        self.assertEqual((fmt(w["work"]), fmt(w["ist"]), fmt(w["soll"]), fmt(w["diff"], True)),
                         ("27:45", "27:45", "27:00", "+0:45"))

    def test_T05_urlaubstag(self):
        p = person(25 * H, 2 * H)
        b = {i: [(8 * H, 13 * H, "kern")] for i in range(1, 5)}
        b[2].append((t("15:00"), t("16:36"), "vz"))
        w = week(p, b, {0: "urlaub"})
        self.assertEqual((fmt(w["ist"]), fmt(w["diff"])), ("27:00", "0:00"))

    def test_T06_krank_ganze_woche(self):
        w = week(person(25 * H, 2 * H), absences={i: "krank" for i in range(5)})
        self.assertEqual((fmt(w["ist"]), fmt(w["diff"])), ("27:00", "0:00"))

    def test_T07_vier_tage(self):
        sched = {0: (8 * H, 17 * H), 1: (14 * H, 17 * H), 2: (8 * H, 17 * H), 3: (14 * H, 17 * H)}
        p = person(23 * H, 4 * H, sched)
        self.assertEqual(fmt(p.plan(MON).target), "6:45")
        kern = week(p, {i: [(s, e, "kern")] for i, (s, e) in sched.items()})
        self.assertEqual(fmt(kern["ist"]), "23:00")
        d = calc.compute_day(p, MON + timedelta(days=1), [], "urlaub")
        self.assertEqual(fmt(d.credit), "6:45")
        self.assertEqual(calc.compute_day(p, MON + timedelta(days=4), [], None, "feiertag").credit, 0)

    def test_T08_T09_monatssaldo(self):
        soll = 20 * calc.daily_target(25 * H, 2 * H, 5)
        self.assertEqual(fmt(soll), "108:00")
        self.assertEqual(fmt(195 + (106 * H + 30) - soll, True), "+1:45")
        self.assertEqual(fmt(-120 + 110 * H - soll, True), "0:00")
        self.assertEqual(fmt(-120 + (104 * H + 30) - soll, True), "−5:30")

    def test_T12_format(self):
        self.assertEqual(fmt(45 + 30), "1:15")
        self.assertEqual(fmt(3 * 20), "1:00")
        self.assertEqual(fmt(-90, True), "−1:30")
        self.assertEqual(calc.parse_signed("-1:30"), -90)
        self.assertRaises(ValueError, calc.parse_hm, "0:75")
        self.assertRaises(ValueError, calc.parse_hm, "1,25")

    def test_T13_eingabepruefung(self):
        self.assertEqual(calc.check_block(t("17:00"), t("16:00"), []), "Ende liegt vor Beginn")
        self.assertIn("Überschneidung", calc.check_block(t("15:30"), t("16:30"), [(t("15:00"), t("16:00"))]))
        self.assertIsNone(calc.check_block(t("16:00"), t("17:00"), [(t("15:00"), t("16:00"))]))

    def test_T16_warnung(self):
        self.assertFalse(39 * H + 59 >= calc.WARN_BALANCE)
        self.assertTrue(40 * H >= calc.WARN_BALANCE)


class DienstplanAbStichtag(unittest.TestCase):
    def setUp(self):
        four = {0: (8 * H, 14 * H), 1: (8 * H, 14 * H), 2: (8 * H, 14 * H), 3: (8 * H, 14 * H)}
        self.p = calc.Person(plans=[calc.Plan(date(2026, 10, 1), 25 * H, 2 * H, WEEK),
                                    calc.Plan(date(2026, 11, 4), 24 * H, 4 * H, four)], start_date=date(2026, 10, 1))

    def test_alter_plan_bleibt_vor_dem_stichtag(self):
        self.assertEqual(fmt(self.p.plan(date(2026, 11, 3)).target), "5:24")
        self.assertEqual(fmt(self.p.plan(date(2026, 11, 4)).target), "7:00")
        self.assertEqual(self.p.plan(date(2026, 9, 1)).base, 25 * H)   # vor dem ersten Stichtag: erster Plan

    def test_arbeitstage_und_gutschrift_je_plan(self):
        fri_old, fri_new = date(2026, 10, 30), date(2026, 11, 6)
        self.assertTrue(self.p.is_workday(fri_old))
        self.assertFalse(self.p.is_workday(fri_new))
        self.assertEqual(fmt(calc.compute_day(self.p, date(2026, 11, 2), [], "urlaub").credit), "5:24")
        self.assertEqual(fmt(calc.compute_day(self.p, date(2026, 11, 5), [], "krank").credit), "7:00")

    def test_woche_mit_wechsel(self):
        # Mo, Di alter Plan (5:24), Mi, Do neuer Plan (7:00), Fr frei
        w = week(self.p, start=date(2026, 11, 2))
        self.assertEqual(fmt(w["soll"]), "24:48")


class Konto(unittest.TestCase):
    """Saldo über Monats- und Jahresgrenzen mit echter Datenbank (T10, T11)."""

    def setUp(self):
        self.saved = db.DB_PATH
        db.DB_PATH = os.path.join(tempfile.mkdtemp(), "konto.db")
        self.con = db.connect()
        self.con.executescript(db.SCHEMA)
        self.con.execute("INSERT INTO users(id,username,pw,name,role,start_date,start_balance) "
                         "VALUES(1,'a','x','A','mitarbeiter','2026-10-01',105)")
        db.save_plan(self.con, 1, date(2026, 10, 1), 25 * H, 2 * H, WEEK)
        self.u = self.con.execute("SELECT * FROM users").fetchone()
        # jeden Arbeitstag genau Tagessoll (5:24) arbeiten: 8:00–13:24
        for d in calc.daterange(date(2026, 10, 1), date(2027, 1, 31)):
            if d.weekday() < 5:
                self.add(d, 480, 804, "kern")

    def tearDown(self):
        self.con.close()
        db.DB_PATH = self.saved

    def add(self, d, s, e, kind):
        self.con.execute("INSERT INTO entries(user_id,day,start,end,kind) VALUES(1,?,?,?,?)", (d.isoformat(), s, e, kind))

    def saldo_ende(self, y, m):
        return db.balance_before(self.con, self.u, calc.month_bounds(y, m)[1] + timedelta(days=1))

    def test_T11_nachtrag(self):
        self.con.execute("UPDATE entries SET end=end-75 WHERE day='2026-11-03'")   # November −1:15
        self.assertEqual(fmt(self.saldo_ende(2026, 10), True), "+1:45")
        self.assertEqual(fmt(self.saldo_ende(2026, 11), True), "+0:30")
        self.add(date(2026, 10, 15), 900, 960, "vz")                               # Nachtrag +1:00
        self.assertEqual(fmt(self.saldo_ende(2026, 10), True), "+2:45")
        self.assertEqual(fmt(self.saldo_ende(2026, 11), True), "+1:30")

    def test_T10_jahreswechsel(self):
        self.add(date(2026, 12, 5), 600, 1235, "mehr")   # Samstag 10:00–20:35 = 10:35 − 0:30 Pause
        dez = self.saldo_ende(2026, 12)
        self.assertEqual(fmt(dez, True), "+11:50")
        self.assertEqual(db.balance_before(self.con, self.u, date(2027, 1, 1)), dez)
        self.assertEqual(fmt(self.saldo_ende(2027, 1), True), "+11:50")

    def test_storniert_zaehlt_nicht(self):
        before = self.saldo_ende(2026, 10)
        self.con.execute("UPDATE entries SET cancelled=1 WHERE day='2026-10-05'")
        self.assertEqual(self.saldo_ende(2026, 10), before - 324)

    def test_neuer_plan_aendert_vergangenheit_nicht(self):
        okt = self.saldo_ende(2026, 10)
        db.save_plan(self.con, 1, date(2026, 11, 1), 20 * H, 2 * H, WEEK)   # ab November nur noch 4:24 Tagessoll
        self.u = self.con.execute("SELECT * FROM users").fetchone()
        self.assertEqual(self.saldo_ende(2026, 10), okt)
        self.assertEqual(self.saldo_ende(2026, 11), okt + 21 * 60)          # 21 Arbeitstage × 1:00 mehr als Soll

    def test_offene_tage(self):
        self.con.execute("DELETE FROM entries WHERE day IN ('2026-11-10','2026-11-11')")
        self.con.execute("INSERT INTO absences(user_id,day,kind) VALUES(1,'2026-11-11','krank')")
        self.assertEqual(db.open_days(self.con, self.u, date(2026, 11, 20)), [date(2026, 11, 10)])


class Feiertage(unittest.TestCase):
    def test_ostern(self):
        for y, (m, d) in {2024: (3, 31), 2025: (4, 20), 2026: (4, 5), 2027: (3, 28), 2038: (4, 25)}.items():
            self.assertEqual(holidays.easter(y), date(y, m, d))

    def test_bundeslaender(self):
        ni = {name: d for d, name, _ in holidays.holidays(2027, "NI")}
        self.assertEqual(len(ni), 10)
        self.assertEqual(ni["Karfreitag"], date(2027, 3, 26))
        self.assertEqual(ni["Christi Himmelfahrt"], date(2027, 5, 6))
        self.assertEqual(ni["Pfingstmontag"], date(2027, 5, 17))
        self.assertIn("Reformationstag", ni)
        self.assertNotIn("Fronleichnam", ni)
        by = {name: (d, regional) for d, name, regional in holidays.holidays(2027, "BY")}
        self.assertEqual(by["Fronleichnam"], (date(2027, 5, 27), False))
        self.assertTrue(by["Mariä Himmelfahrt"][1])
        self.assertIn("Heilige Drei Könige", by)
        sn = {name: d for d, name, _ in holidays.holidays(2026, "SN")}
        self.assertEqual(sn["Buß- und Bettag"], date(2026, 11, 18))
        self.assertIn("Internationaler Frauentag", {n for _, n, _ in holidays.holidays(2027, "BE")})
        for land in holidays.STATES:
            self.assertGreaterEqual(len(holidays.holidays(2027, land)), 9)
        self.assertRaises(ValueError, holidays.holidays, 2027, "XX")


if __name__ == "__main__":
    unittest.main()


class Pausen(unittest.TestCase):
    """Einträge = Beginn, Ende und beliebig viele Pausen dazwischen."""

    def test_eingetragene_pausen_werden_abgezogen(self):
        p = person(25 * H, 2 * H)
        d = calc.compute_day(p, MON, [(t("8:00"), t("16:30"), [(t("12:00"), t("12:30"))])])
        self.assertEqual((fmt(d.work), fmt(d.breaks), d.pause, fmt(d.ist)), ("8:00", "0:30", 0, "8:00"))
        d = calc.compute_day(p, MON, [(t("8:00"), t("17:00"), [(t("10:00"), t("10:15")), (t("12:00"), t("12:30"))])])
        self.assertEqual((fmt(d.work), fmt(d.breaks), d.pause), ("8:15", "0:45", 0))

    def test_zu_wenig_pause_wird_gesetzlich_ergaenzt(self):
        p = person(25 * H, 2 * H)
        d = calc.compute_day(p, MON, [(t("8:00"), t("16:00"), [(t("12:00"), t("12:15"))])])   # nur 15 Minuten
        self.assertEqual((fmt(d.work), d.pause, fmt(d.ist)), ("7:45", 30, "7:15"))
        d = calc.compute_day(p, MON, [(t("8:00"), t("16:00"))])                                 # gar keine Pause
        self.assertEqual((fmt(d.work), d.pause, fmt(d.ist)), ("8:00", 30, "7:30"))

    def test_pausen_pruefen(self):
        s, e = t("8:00"), t("16:00")
        self.assertEqual(calc.check_pauses(s, e, [(t("12:00"), t("12:30"))]), (None, None))
        self.assertEqual(calc.check_pauses(s, e, [(t("12:30"), t("12:00"))])[1], 1)
        self.assertIn("nicht zwischen", calc.check_pauses(s, e, [(t("7:30"), t("8:15"))])[0])
        self.assertIn("überschneiden", calc.check_pauses(s, e, [(t("12:00"), t("12:30")), (t("12:15"), t("13:00"))])[0])

    def test_speichern_und_lesen(self):
        ps = [(t("12:00"), t("12:30")), (t("10:00"), t("10:15"))]
        self.assertEqual(calc.pauses_from_text(calc.pauses_to_text(ps)), sorted(ps))
        self.assertEqual(calc.pauses_from_text(""), [])
        self.assertEqual(calc.segments(t("8:00"), t("16:00"), ps),
                         [(t("8:00"), t("10:00")), (t("10:15"), t("12:00")), (t("12:30"), t("16:00"))])
