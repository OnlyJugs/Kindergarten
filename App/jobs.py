"""Hintergrunddienste: tägliche Datensicherung und E-Mail-Erinnerungen."""
import os
import re
import smtplib
import ssl
import threading
import time
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

import calc
import db

DAILY_KEEP = 30        # tägliche Sicherungen der letzten 30 Tage
MONTHLY_KEEP = 36      # danach je Monat die älteste Sicherung, 3 Jahre lang (NF09: mindestens 2 Jahre)
BACKUP_NAME = re.compile(r"^kita-(\d{4}-\d{2}-\d{2})\.db$")
MAIL_KEYS = ("mail_on", "mail_time", "mail_host", "mail_port", "mail_security", "mail_user",
             "mail_from", "mail_url", "mail_leitung")


# ---------- Datensicherung ----------

def backup_dir(con):
    return db.get_setting(con, "backup_dir") or db.default_backup_dir()


def list_backups(folder):
    """[(datum, pfad)] der täglichen Sicherungen, neueste zuerst."""
    out = []
    if os.path.isdir(folder):
        for name in os.listdir(folder):
            m = BACKUP_NAME.match(name)
            if m:
                try:
                    out.append((date.fromisoformat(m.group(1)), os.path.join(folder, name)))
                except ValueError:
                    pass
    return sorted(out, reverse=True)


def to_delete(days, today):
    """Welche Sicherungstage dürfen weg? Behalten: letzte 30 Tage + älteste Sicherung je Monat (36 Monate)."""
    recent_from = today - timedelta(days=DAILY_KEEP)
    oldest_month = (today.year * 12 + today.month - 1) - MONTHLY_KEEP
    keep, first_of_month = set(), {}
    for d in sorted(days):
        if d >= recent_from:
            keep.add(d)
        elif d.year * 12 + d.month - 1 >= oldest_month:
            first_of_month.setdefault((d.year, d.month), d)
    keep.update(first_of_month.values())
    return sorted(set(days) - keep)


def configured_dir():
    con = db.connect()
    try:
        return backup_dir(con)
    finally:
        con.close()


def backup_now(today=None, folder=None):
    """Sicherung für heute anlegen (ersetzt eine vorhandene von heute) und alte aufräumen."""
    today = today or date.today()
    folder = folder or configured_dir()
    path = db.backup_to(os.path.join(folder, f"kita-{today.isoformat()}.db"))
    files = dict(list_backups(folder))
    for d in to_delete(list(files), today):
        try:
            os.remove(files[d])
        except OSError:
            pass
    return path


def backup_if_due(today=None):
    """True = heute wurde im eingestellten Ordner gesichert. Ist der Ordner nicht erreichbar (USB-Laufwerk
    abgezogen), wird ersatzweise einmal am Tag in den Standardordner gesichert und der Fehler weitergegeben."""
    today = today or date.today()
    folder = configured_dir()
    name = f"kita-{today.isoformat()}.db"
    if os.path.exists(os.path.join(folder, name)):
        return False
    try:
        backup_now(today, folder)
    except Exception:
        fallback = db.default_backup_dir()
        if os.path.abspath(folder) != os.path.abspath(fallback) and not os.path.exists(os.path.join(fallback, name)):
            backup_now(today, fallback)
        raise
    return True


# ---------- E-Mail ----------

def mail_config(con):
    cfg = {k: db.get_setting(con, k) for k in MAIL_KEYS}
    cfg["mail_password"] = db.get_setting(con, "mail_password")
    return cfg


def send_mail(cfg, to, subject, body):
    host = cfg.get("mail_host", "").strip()
    if not host:
        raise ValueError("Es ist kein Postausgangsserver eingetragen")
    msg = EmailMessage()
    msg["From"] = cfg.get("mail_from") or cfg.get("mail_user")
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid()
    msg.set_content(body)
    port = int(cfg.get("mail_port") or 587)
    security = cfg.get("mail_security") or "starttls"
    if security == "ssl":
        smtp = smtplib.SMTP_SSL(host, port, timeout=20, context=ssl.create_default_context())
    else:
        smtp = smtplib.SMTP(host, port, timeout=20)
    try:
        if security == "starttls":
            smtp.starttls(context=ssl.create_default_context())
        if cfg.get("mail_user"):
            smtp.login(cfg["mail_user"], cfg.get("mail_password", ""))
        smtp.send_message(msg)
    finally:
        try:
            smtp.quit()
        except Exception:
            pass


def day_list(days):
    return "\n".join(f"  - {calc.WD_SHORT[d.weekday()]}, {d.day}.{d.month}.{d.year}" for d in days)


def reminder_messages(con, today):
    """[(empfänger, betreff, text)] für alle, bei denen bis einschließlich heute Arbeitstage offen sind."""
    cfg = mail_config(con)
    link = f"\n\nZur Zeiterfassung: {cfg['mail_url']}" if cfg.get("mail_url") else ""
    out, summary = [], []
    until = today + timedelta(days=1)
    for u in con.execute("SELECT * FROM users WHERE active=1 AND role!='traeger' ORDER BY name").fetchall():
        missing = db.open_days(con, u, until)
        if missing and missing[-1] == today and con.execute(
                "SELECT 1 FROM stamps WHERE user_id=? AND day=?", (u["id"], today.isoformat())).fetchone():
            missing = missing[:-1]          # ist gerade eingestempelt: heute fehlt nichts
        if not missing:
            continue
        summary.append(f"{u['name']}: {len(missing)} Tag(e) offen – "
                       + ", ".join(f"{d.day}.{d.month}." for d in missing[-10:]))
        if u["email"]:
            out.append((u["email"], "Zeiterfassung: Es fehlen noch Einträge",
                        f"Hallo {u['name']},\n\nfür diese Arbeitstage ist in der Zeiterfassung noch nichts eingetragen:\n\n"
                        f"{day_list(missing[-15:])}\n\nBitte tragen Sie Ihre Zeiten nach (oder Urlaub, Krankheit, Entlastungstag)."
                        f"{link}\n\nDiese Nachricht wurde automatisch erstellt."))
    if summary and cfg.get("mail_leitung") == "1":
        for u in con.execute("SELECT * FROM users WHERE active=1 AND role='leitung' AND email!=''").fetchall():
            out.append((u["email"], "Zeiterfassung: Offene Tage im Team",
                        f"Hallo {u['name']},\n\nbei diesen Mitarbeitenden fehlen noch Einträge:\n\n  - "
                        + "\n  - ".join(summary) + f"{link}\n\nDiese Nachricht wurde automatisch erstellt."))
    return out


def send_reminders(today=None):
    """Alle Erinnerungen verschicken. Gibt (gesendet, fehler) zurück."""
    today = today or date.today()
    con = db.connect()
    try:
        cfg = mail_config(con)
        messages = reminder_messages(con, today)
    finally:
        con.close()
    sent, errors = 0, []
    for to, subject, body in messages:
        try:
            send_mail(cfg, to, subject, body)
            sent += 1
        except Exception as ex:   # ein Fehler bei einer Adresse soll die anderen nicht aufhalten
            errors.append(f"{to}: {ex}")
    return sent, errors


def reminders_if_due(now=None):
    now = now or datetime.now()
    con = db.connect()
    try:
        cfg = mail_config(con)
        last = db.get_setting(con, "mail_last_run")
    finally:
        con.close()
    if cfg.get("mail_on") != "1" or now.weekday() > 4 or last == now.date().isoformat():
        return False
    try:
        due = min(calc.parse_clock(cfg.get("mail_time") or "18:00"), 23 * 60 + 59)   # „24:00“ käme sonst nie
    except ValueError:
        due = 18 * 60
    if now.hour * 60 + now.minute < due:
        return False
    sent, errors = send_reminders(now.date())
    note(mail_last_run=now.date().isoformat(), mail_last_result=f"{sent} E-Mail(s) verschickt",
         mail_last_error="; ".join(errors)[:500])
    return True


def note(**values):
    con = db.connect()
    try:
        for k, v in values.items():
            db.set_setting(con, k, v)
        con.commit()
    finally:
        con.close()


# ---------- Zeitsteuerung ----------

_printed = set()


def setting(key):
    con = db.connect()
    try:
        return db.get_setting(con, key)
    finally:
        con.close()


def tick():
    try:
        backup_if_due()                      # ohne Fehler heißt: die Sicherung von heute liegt im eingestellten Ordner
        if setting("backup_last_error"):
            note(backup_last_error="")
    except Exception as ex:
        if str(ex) not in _printed:          # in der Konsole nur einmal je Fehler, nicht jede Minute
            _printed.add(str(ex))
            print(f"Achtung: Die Datensicherung hat nicht geklappt: {ex}", flush=True)
        try:
            since = re.match(r"seit \d\d\.\d\d\.\d{4}", setting("backup_last_error"))   # Datum des ersten Fehlers behalten
            note(backup_last_error=f"{since.group(0) if since else f'seit {datetime.now():%d.%m.%Y}'}: {ex}"[:500])
        except Exception:
            pass
    try:
        reminders_if_due()
    except Exception as ex:
        try:
            note(mail_last_error=f"{datetime.now():%d.%m.%Y %H:%M}: {ex}"[:500])
        except Exception:
            pass


def start(interval=60):
    def loop():
        while True:
            tick()
            time.sleep(interval)
    threading.Thread(target=loop, name="kita-jobs", daemon=True).start()
