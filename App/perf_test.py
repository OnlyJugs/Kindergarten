"""NF08: Ladezeit messen – 16 Mitarbeitende, 2 Jahre Daten, jede Ansicht unter 2 Sekunden.
Start:  python perf_test.py      (arbeitet mit einer Wegwerf-Datenbank, die echten Daten bleiben unberührt)"""
import http.client
import os
import shutil
import sys
import tempfile
import threading
import time
from datetime import date, timedelta
from urllib.parse import urlencode

TMP = tempfile.mkdtemp(prefix="kita-perf-")
os.environ["KITA_DB"] = os.path.join(TMP, "perf.db")

import app  # noqa: E402
import calc  # noqa: E402
import db  # noqa: E402

LIMIT = 2.0
PEOPLE = 16
YEARS = 2
RUNS = 3


def build(today):
    """16 Mitarbeitende + Leitung + Träger, jeder Arbeitstag der letzten 2 Jahre eingetragen."""
    con = db.connect()
    con.executescript(db.SCHEMA)
    pw = db.hash_pw("kita1234")
    start = today - timedelta(days=365 * YEARS)
    week = {i: (8 * 60, 13 * 60) for i in range(5)}
    con.execute("INSERT INTO users(username,pw,name,role,start_date) VALUES('leitung',?,'Lena Leitung','leitung',?)",
                (pw, start.isoformat()))
    db.save_plan(con, 1, start, 25 * 60, 120, week)
    con.execute("INSERT INTO users(username,pw,name,role,start_date) VALUES('traeger',?,'Tom Träger','traeger',?)",
                (pw, start.isoformat()))
    ids = [1]
    for i in range(1, PEOPLE):
        uid = con.execute("INSERT INTO users(username,pw,name,role,start_date) VALUES(?,?,?,'mitarbeiter',?)",
                          (f"ma{i:02d}", pw, f"Mitarbeiterin {i:02d}", start.isoformat())).lastrowid
        db.save_plan(con, uid, start, 25 * 60, 120, week)
        db.save_plan(con, uid, start + timedelta(days=365), 30 * 60, 150, {k: (8 * 60, 14 * 60) for k in range(5)})
        ids.append(uid)
    entries = audits = 0
    for uid in ids:
        p = db.person(con, con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
        for d in calc.daterange(start, today - timedelta(days=1)):
            plan = p.plan(d)
            if d.weekday() not in plan.schedule:
                continue
            if d.toordinal() % 37 == uid % 37:
                con.execute("INSERT INTO absences(user_id,day,kind) VALUES(?,?,'urlaub')", (uid, d.isoformat()))
                continue
            s, e = plan.schedule[d.weekday()]
            con.execute("INSERT INTO entries(user_id,day,start,end,kind) VALUES(?,?,?,?,'arbeit')", (uid, d.isoformat(), s, e))
            entries += 1
            if d.weekday() in (1, 2, 3):
                con.execute("INSERT INTO entries(user_id,day,start,end,kind,note) VALUES(?,?,?,?,'vz','Einkauf')",
                            (uid, d.isoformat(), 15 * 60, 15 * 60 + 45))
                entries += 1
            if d.toordinal() % 5 == 0:
                db.log(con, uid, uid, d, "Eintrag geändert", "15:00–16:00 Verfügungszeit", "15:00–16:30 Verfügungszeit")
                audits += 1
    for y in range(start.year, today.year + 1):
        for m, dd, name in ((1, 1, "Neujahr"), (5, 1, "Tag der Arbeit"), (10, 3, "Tag der Deutschen Einheit"),
                            (12, 25, "1. Weihnachtstag"), (12, 26, "2. Weihnachtstag")):
            con.execute("INSERT OR IGNORE INTO closures VALUES(?,?,?)", (date(y, m, dd).isoformat(), "feiertag", name))
    con.commit()
    con.close()
    return entries, audits


class Client:
    def __init__(self, port):
        self.port, self.cookie = port, None

    def request(self, method, path, form=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        headers = {"Cookie": self.cookie} if self.cookie else {}
        body = None
        if form is not None:
            body, headers["Content-Type"] = urlencode(form), "application/x-www-form-urlencoded"
        t0 = time.perf_counter()
        conn.request(method, path, body, headers)
        r = conn.getresponse()
        data = r.read()
        dt = time.perf_counter() - t0
        if r.getheader("Set-Cookie"):
            self.cookie = r.getheader("Set-Cookie").split(";")[0]
        conn.close()
        return r.status, dt, len(data)


def main():
    today = date.today()
    print(f"Lege Testdaten an ({PEOPLE} Personen, {YEARS} Jahre) ...")
    entries, audits = build(today)
    print(f"  {entries} Einträge, {audits} Protokollzeilen, Datenbank {os.path.getsize(db.DB_PATH) // 1024} KB")
    srv = app.make_server("127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    first = today - timedelta(days=365 * YEARS)
    views = {
        "leitung": ["/tag", "/woche", "/monat", f"/monat?y={first.year}&m={first.month}", "/leitung", "/protokoll",
                    "/export", "/export/zeiten.csv", "/export/salden.csv", "/mitarbeitende", "/mitarbeitende/bearbeiten?id=5",
                    "/feiertage", f"/feiertage?jahr={today.year}&land=NI", "/einstellungen", "/tag?u=5", "/woche?u=5", "/monat?u=5"],
        "ma07": ["/tag", f"/tag?d={(today - timedelta(days=200)).isoformat()}", "/woche", "/monat", "/einstellungen"],
        "traeger": ["/leitung", "/protokoll", "/export/salden.csv", "/monat?u=9"],
    }
    worst, failed = 0.0, []
    print(f"\n{'Wer':<9}{'Ansicht':<40}{'längste von ' + str(RUNS):>14}  Größe")
    for user, paths in views.items():
        c = Client(port)
        status, dt, _ = c.request("POST", "/login", {"username": user, "password": "kita1234"})
        print(f"{user:<9}{'Anmelden':<40}{dt * 1000:>11.0f} ms")
        worst = max(worst, dt)
        for path in paths:
            runs = [c.request("GET", path) for _ in range(RUNS)]
            slow = max(r[1] for r in runs)
            worst = max(worst, slow)
            ok = runs[0][0] == 200 and slow < LIMIT
            if not ok:
                failed.append(f"{user} {path} (Status {runs[0][0]}, {slow:.2f} s)")
            print(f"{user:<9}{path:<40}{slow * 1000:>11.0f} ms  {runs[0][2] // 1024:>5} KB{'' if ok else '   <-- ZU LANGSAM / FEHLER'}")
    # ein normaler Eintrag (Schreiben) gehört auch dazu
    c = Client(port)
    c.request("POST", "/login", {"username": "ma03", "password": "kita1234"})
    for path, form in (("/eintrag/speichern", {"d": today.isoformat(), "start": "8:00", "end": "16:00",
                                               "pause1_start": "12:00", "pause1_end": "12:30"}),
                       ("/abwesenheit/tag", {"d": (today + timedelta(days=7)).isoformat(), "urlaub": "1"})):
        status, dt, _ = c.request("POST", path, form)
        worst = max(worst, dt)
        print(f"{'ma03':<9}{'Speichern ' + path:<40}{dt * 1000:>11.0f} ms")
        if status != 303 or dt >= LIMIT:
            failed.append(f"ma03 {path}")
    srv.shutdown()
    srv.server_close()
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"\nLangsamste Antwort: {worst * 1000:.0f} ms (Grenze NF08: {LIMIT * 1000:.0f} ms)")
    if failed:
        print("NICHT BESTANDEN:\n  " + "\n  ".join(failed))
        sys.exit(1)
    print("BESTANDEN: Alle Ansichten laden in unter 2 Sekunden.")


if __name__ == "__main__":
    main()
