"""Datenbank (SQLite), Passwörter, Protokoll, Einstellungen und Beispieldaten."""
import hashlib
import os
import secrets
import sqlite3
from datetime import date, datetime, timedelta

import calc

DB_PATH = os.environ.get("KITA_DB") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "kita.db")
SESSION_DAYS = 30
LOCK_MINUTES = 15      # Sperre nach zu vielen falschen Passwörtern
LOCK_USER = 5          # Fehlversuche pro Benutzername
LOCK_IP = 30           # Fehlversuche pro Gerät/Adresse
PW_MIN = 8

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, pw TEXT NOT NULL,
  name TEXT NOT NULL, role TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
  vacation INTEGER NOT NULL DEFAULT 30, start_date TEXT NOT NULL,
  start_balance INTEGER NOT NULL DEFAULT 0, email TEXT NOT NULL DEFAULT '',
  end_date TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS plans(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, valid_from TEXT NOT NULL,
  base INTEGER NOT NULL DEFAULT 0, vz INTEGER NOT NULL DEFAULT 0, UNIQUE(user_id, valid_from));
CREATE TABLE IF NOT EXISTS plan_days(
  plan_id INTEGER NOT NULL, weekday INTEGER NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL,
  PRIMARY KEY(plan_id, weekday));
CREATE TABLE IF NOT EXISTS entries(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, day TEXT NOT NULL,
  start INTEGER NOT NULL, end INTEGER NOT NULL, kind TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '', cancelled INTEGER NOT NULL DEFAULT 0, pauses TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS entries_user_day ON entries(user_id, day);
CREATE TABLE IF NOT EXISTS absences(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, day TEXT NOT NULL, kind TEXT NOT NULL,
  cancelled INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS absences_user_day ON absences(user_id, day);
CREATE TABLE IF NOT EXISTS closures(day TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, by_id INTEGER NOT NULL, user_id INTEGER,
  day TEXT, action TEXT NOT NULL, old TEXT NOT NULL DEFAULT '', new TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS login_fails(key TEXT NOT NULL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS login_fails_key ON login_fails(key, at);
"""


def connect(path=None):
    con = sqlite3.connect(path or DB_PATH, timeout=15)
    con.row_factory = sqlite3.Row
    return con


def default_backup_dir():
    return os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "backups")


def backup_to(path):
    """Vollständige, konsistente Kopie der Datenbank (auch während die App läuft)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    src, dst = connect(), sqlite3.connect(tmp)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    os.replace(tmp, path)
    return path


# ---------- Passwörter, Sitzungen, Anmeldeschutz ----------

def hash_pw(password, salt=None):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000).hex()
    return f"{salt}${h}"


def check_pw(password, stored):
    salt = stored.split("$")[0]
    return secrets.compare_digest(hash_pw(password, salt), stored)


DUMMY_PW = hash_pw(secrets.token_hex(8))   # gleiche Rechenzeit bei unbekanntem Benutzernamen


def token_hash(token):
    """In der Datenbank (und damit in jeder Sicherung) steht nur der Hash des Anmelde-Tokens."""
    return hashlib.sha256(token.encode()).hexdigest()


def session_user(con, token):
    """token = Hash aus token_hash()."""
    oldest = (datetime.now() - timedelta(days=SESSION_DAYS)).isoformat()
    return con.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id "
                       "WHERE s.token=? AND s.created>? AND u.active=1", (token, oldest)).fetchone()


def _lock_since():
    return (datetime.now() - timedelta(minutes=LOCK_MINUTES)).isoformat(timespec="seconds")


def locked(con, key, limit):
    n = con.execute("SELECT COUNT(*) FROM login_fails WHERE key=? AND at>?", (key, _lock_since())).fetchone()[0]
    return n >= limit


def note_fail(con, key):
    con.execute("DELETE FROM login_fails WHERE at<=?", (_lock_since(),))
    con.execute("INSERT INTO login_fails VALUES(?,?)", (key, datetime.now().isoformat(timespec="seconds")))


def clear_fails(con, key):
    con.execute("DELETE FROM login_fails WHERE key=?", (key,))


# ---------- Einstellungen und Protokoll ----------

def get_setting(con, key, default=""):
    r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def set_setting(con, key, value):
    con.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)))


def log(con, by_id, user_id, day, action, old="", new=""):
    con.execute("INSERT INTO audit(at,by_id,user_id,day,action,old,new) VALUES(?,?,?,?,?,?,?)",
                (datetime.now().isoformat(timespec="seconds"), by_id, user_id,
                 day.isoformat() if isinstance(day, date) else day, action, old, new))


def describe(start, end, pauses=""):
    """Text fürs Protokoll, z. B. '8:00–16:30, Pause 12:00–12:30'."""
    ps = calc.pauses_from_text(pauses) if isinstance(pauses, str) else pauses
    text = f"{calc.fmt(start)}–{calc.fmt(end)}"
    return text + (", Pause " + ", ".join(f"{calc.fmt(a)}–{calc.fmt(b)}" for a, b in ps) if ps else "")


# ---------- Laden / Rechnen ----------

def person(con, u):
    sched = {}
    for r in con.execute("SELECT d.* FROM plan_days d JOIN plans p ON p.id=d.plan_id WHERE p.user_id=?", (u["id"],)):
        sched.setdefault(r["plan_id"], {})[r["weekday"]] = (r["start"], r["end"])
    plans = [calc.Plan(date.fromisoformat(r["valid_from"]), r["base"], r["vz"], sched.get(r["id"], {}), r["id"])
             for r in con.execute("SELECT * FROM plans WHERE user_id=? ORDER BY valid_from", (u["id"],))]
    long_from = get_setting(con, "pause45_from")
    return calc.Person(plans=plans, start_date=date.fromisoformat(u["start_date"]),
                       start_balance=u["start_balance"],
                       long_pause_from=date.fromisoformat(long_from) if long_from else None,
                       end_date=date.fromisoformat(u["end_date"]) if u["end_date"] else None)


def save_plan(con, user_id, valid_from, base, vz, schedule):
    """Plan zum Stichtag anlegen oder – wenn es zu diesem Tag schon einen gibt – ersetzen."""
    key = (user_id, valid_from.isoformat())
    row = con.execute("SELECT id FROM plans WHERE user_id=? AND valid_from=?", key).fetchone()
    if row:
        pid = row["id"]
        con.execute("UPDATE plans SET base=?, vz=? WHERE id=?", (base, vz, pid))
        con.execute("DELETE FROM plan_days WHERE plan_id=?", (pid,))
    else:
        pid = con.execute("INSERT INTO plans(user_id,valid_from,base,vz) VALUES(?,?,?,?)", (*key, base, vz)).lastrowid
    for wd, (s, e) in schedule.items():
        con.execute("INSERT INTO plan_days VALUES(?,?,?,?)", (pid, wd, s, e))
    return pid


def update_plan(con, plan_id, valid_from, base, vz, schedule):
    """Einen vorhandenen Plan ändern: Stichtag und/oder Zeiten (der Plan bleibt derselbe Datensatz)."""
    con.execute("UPDATE plans SET valid_from=?, base=?, vz=? WHERE id=?", (valid_from.isoformat(), base, vz, plan_id))
    con.execute("DELETE FROM plan_days WHERE plan_id=?", (plan_id,))
    for wd, (s, e) in schedule.items():
        con.execute("INSERT INTO plan_days VALUES(?,?,?,?)", (plan_id, wd, s, e))


def days(con, u, first, last, p=None):
    """Berechnete Tage first..last für eine Person."""
    p = p or person(con, u)
    a, b = first.isoformat(), last.isoformat()
    blocks, absent = {}, {}
    for r in con.execute("SELECT day,start,end,pauses FROM entries WHERE user_id=? AND cancelled=0 "
                         "AND day BETWEEN ? AND ?", (u["id"], a, b)):
        blocks.setdefault(r["day"], []).append((r["start"], r["end"], calc.pauses_from_text(r["pauses"])))
    for r in con.execute("SELECT day,kind FROM absences WHERE user_id=? AND cancelled=0 "
                         "AND day BETWEEN ? AND ?", (u["id"], a, b)):
        absent[r["day"]] = r["kind"]
    closed = {r["day"]: r["kind"] for r in
              con.execute("SELECT day,kind FROM closures WHERE day BETWEEN ? AND ?", (a, b))}
    out = []
    for d in calc.daterange(first, last):
        k = d.isoformat()
        out.append(calc.compute_day(p, d, blocks.get(k, []), absent.get(k), closed.get(k)))
    return out


def balance_before(con, u, d, p=None):
    """Saldo am Ende des Vortags von d (Startsaldo + alle Differenzen seit Beginn). F22/F23."""
    p = p or person(con, u)
    last = d - timedelta(days=1)
    if last < p.start_date:
        return p.start_balance
    return p.start_balance + calc.total(days(con, u, p.start_date, last, p))["diff"]


def balance_today(con, u, today, p=None):
    """Aktueller Saldo: bis gestern, heute nur, wenn schon etwas eingetragen ist."""
    p = p or person(con, u)
    bal = balance_before(con, u, today, p)
    t = days(con, u, today, today, p)[0]
    return bal + (0 if t.open else t.diff)


def open_days(con, u, today, limit=60, p=None):
    """F34: Arbeitstage vor 'today' ohne jeden Eintrag."""
    p = p or person(con, u)
    first = max(p.start_date, today - timedelta(days=limit))
    if first >= today:
        return []
    return [d.date for d in days(con, u, first, today - timedelta(days=1), p) if d.open]


# ---------- Anlegen, Umstellen älterer Datenbanken ----------

def has_users():
    """Gibt es in der Datenbank schon Konten? (False auch, wenn es die Datei noch nicht gibt)"""
    if not os.path.exists(DB_PATH):
        return False
    con = connect()
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return "users" in tables and con.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0
    finally:
        con.close()


def init(demo=True):
    """Datenbank anlegen bzw. einen älteren Stand umstellen. Ist sie noch leer, kommen die Beispieldaten hinein –
    oder mit demo=False nur ein erstes Leitungskonto (dann wird dessen Startpasswort zurückgegeben)."""
    con = connect()
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    cols = {r[1] for r in con.execute("PRAGMA table_info(users)")}
    entry_cols = {r[1] for r in con.execute("PRAGMA table_info(entries)")}
    if "users" in tables and ("schedule" in tables or not {"email", "end_date"} <= cols or "pauses" not in entry_cols):
        # älterer Stand: vor jeder Umstellung eine Sicherung ablegen
        backup_to(os.path.join(default_backup_dir(), f"kita-vor-update-{datetime.now():%Y%m%d-%H%M%S}.db"))
    con.executescript(SCHEMA)
    migrate(con)
    first_pw = None
    if con.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        if demo:
            seed(con)
        else:
            first_pw = first_account(con)
    con.execute("DELETE FROM sessions WHERE created<? OR length(token)!=64",   # abgelaufen oder noch im Klartext
                ((datetime.now() - timedelta(days=SESSION_DAYS)).isoformat(),))
    con.commit()
    con.close()
    return first_pw


def first_account(con):
    """Leerer Anfang für den echten Einsatz: ein Leitungskonto mit Zufallspasswort, keine Beispieldaten."""
    pw = secrets.token_urlsafe(9)
    con.execute("INSERT INTO users(username,pw,name,role,start_date) VALUES('leitung',?,'Leitung','leitung',?)",
                (hash_pw(pw), date.today().replace(day=1).isoformat()))
    set_setting(con, "demo", "0")
    return pw


def migrate(con):
    """Ältere Stände umstellen: Dienstplan mit Stichtag (plans/plan_days), E-Mail-Feld, Austrittsdatum."""
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "pauses" not in {r[1] for r in con.execute("PRAGMA table_info(entries)")}:
        # Einträge sind jetzt Beginn, Ende und Pausen (keine Art/Bemerkung mehr); alte Einträge bleiben, wie sie sind
        con.execute("ALTER TABLE entries ADD COLUMN pauses TEXT NOT NULL DEFAULT ''")
    cols = {r[1] for r in con.execute("PRAGMA table_info(users)")}
    for col in ("email", "end_date"):
        if col not in cols:
            con.execute(f"ALTER TABLE users ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
    if "schedule" in tables:
        for u in con.execute("SELECT * FROM users").fetchall():
            sched = {r["weekday"]: (r["start"], r["end"]) for r in
                     con.execute("SELECT * FROM schedule WHERE user_id=?", (u["id"],))}
            if sched or u["base"] or u["vz"]:
                save_plan(con, u["id"], date.fromisoformat(u["start_date"]), u["base"], u["vz"], sched)
        con.execute("DROP TABLE schedule")
        for col in ("base", "vz"):
            con.execute(f"ALTER TABLE users DROP COLUMN {col}")
    if get_setting(con, "end_date_filled") != "1":
        # Einmalig: Wer schon deaktiviert war, hat noch kein „Erfassung bis“ – ohne das liefe das Soll ewig weiter.
        boss = con.execute("SELECT id FROM users WHERE role='leitung' ORDER BY active DESC, id LIMIT 1").fetchone()
        for u in con.execute("SELECT * FROM users WHERE active=0 AND end_date=''").fetchall():
            last = con.execute(
                "SELECT MAX(day) FROM (SELECT day FROM entries WHERE user_id=? AND cancelled=0 "
                "UNION ALL SELECT day FROM absences WHERE user_id=? AND cancelled=0)", (u["id"], u["id"])).fetchone()[0]
            off = con.execute(
                "SELECT MAX(at) FROM audit WHERE user_id=? AND action='Stammdaten geändert' "
                "AND new LIKE '%deaktiviert%' AND old NOT LIKE '%deaktiviert%'", (u["id"],)).fetchone()[0]
            end = max(x for x in (u["start_date"], last, off[:10] if off else None) if x)
            con.execute("UPDATE users SET end_date=? WHERE id=?", (end, u["id"]))
            log(con, boss["id"] if boss else u["id"], u["id"], None, "Erfassung bis nachgetragen (Programm-Update)",
                "", f"bis {end} – deaktivierte Person, bitte prüfen")
        set_setting(con, "end_date_filled", "1")
    con.commit()


def seed(con):
    """Beispieldaten (NF10: alles erfunden)."""
    pw = hash_pw("kita1234")
    start = date(2026, 10, 1)
    H = 60
    week = lambda s, e, n=5: {i: (s, e) for i in range(n)}
    people = [
        # username, name, rolle, grund, vz, dienstplan
        ("leitung", "Lena Leitung", "leitung", 25 * H, 2 * H, week(8 * H, 13 * H)),
        ("gruen", "Gabi Grün", "mitarbeiter", 30 * H, 4 * H, week(7 * H + 30, 13 * H + 30)),
        ("zweig", "Zoe Zweig", "mitarbeiter", 20 * H, 150, week(8 * H, 12 * H)),
        ("kurz", "Kim Kurz", "mitarbeiter", 23 * H, 4 * H,
         {0: (8 * H, 17 * H), 1: (14 * H, 17 * H), 2: (8 * H, 17 * H), 3: (14 * H, 17 * H)}),
        ("blau", "Ben Blau", "mitarbeiter", 25 * H, 210, week(8 * H, 13 * H)),
        ("traeger", "Tom Träger", "traeger", 0, 0, {}),
    ]
    ids = {}
    for username, name, role, base, vz, sched in people:
        cur = con.execute("INSERT INTO users(username,pw,name,role,start_date) VALUES(?,?,?,?,?)",
                          (username, pw, name, role, start.isoformat()))
        ids[username] = cur.lastrowid
        if sched:
            save_plan(con, cur.lastrowid, start, base, vz, sched)
    con.execute("UPDATE users SET start_balance=? WHERE username='blau'", (46 * H,))
    # Beispiel für eine Dienstplanänderung ab Stichtag: mehr Verfügungszeit ab Januar
    save_plan(con, ids["zweig"], date(2027, 1, 1), 20 * H, 210, week(8 * H, 12 * H))
    set_setting(con, "demo", "1")

    for day, kind, name in [
        ("2026-12-25", "feiertag", "1. Weihnachtstag"), ("2026-12-26", "feiertag", "2. Weihnachtstag"),
        ("2026-12-28", "schliesstag", "Schließzeit zwischen den Jahren"),
        ("2026-12-29", "schliesstag", "Schließzeit zwischen den Jahren"),
        ("2026-12-30", "schliesstag", "Schließzeit zwischen den Jahren"),
        ("2026-12-31", "schliesstag", "Schließzeit zwischen den Jahren"),
        ("2027-01-01", "feiertag", "Neujahr"),
    ]:
        con.execute("INSERT INTO closures VALUES(?,?,?)", (day, kind, name))

    # Einträge von Oktober bis vor drei Tagen (danach bleibt etwas zum Ausprobieren offen)
    absent = {("zweig", date(2026, 11, 9)): "urlaub", ("zweig", date(2026, 11, 10)): "urlaub",
              ("gruen", date(2026, 11, 18)): "krank", ("kurz", date(2026, 10, 20)): "urlaub",
              ("leitung", date(2026, 10, 30)): "entlastung"}
    notes = ["Einkauf", "Dienstbesprechung", "Protokoll", "Bastelangebot", "Mappen"]
    end = date.today() - timedelta(days=3)
    for username, _, role, _, vz, sched in people:
        uid = ids[username]
        if not sched:
            continue
        per_week = vz + (60 if username == "blau" else 15 if username == "gruen" else -15 if username == "zweig" else 0)
        for d in calc.daterange(start, end):
            if d.weekday() not in sched:
                continue
            if (username, d) in absent:
                con.execute("INSERT INTO absences(user_id,day,kind) VALUES(?,?,?)",
                            (uid, d.isoformat(), absent[(username, d)]))
                continue
            s, e = sched[d.weekday()]
            con.execute("INSERT INTO entries(user_id,day,start,end,kind) VALUES(?,?,?,?,'kern')",
                        (uid, d.isoformat(), s, e))
            # Verfügungszeit auf zwei Tage der Woche verteilt
            if d.weekday() in (1, 2):
                dur = per_week // 2
                if d.weekday() == 2:   # Mittwochabend
                    vs = 18 * H
                else:
                    vs = max(e + 45, 15 * H) if e < 17 * H else 17 * H + 45
                con.execute("INSERT INTO entries(user_id,day,start,end,kind,note) VALUES(?,?,?,?,'vz',?)",
                            (uid, d.isoformat(), vs, vs + dur, notes[d.toordinal() % len(notes)]))
