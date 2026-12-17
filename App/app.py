"""Arbeitszeiterfassung Kita – Prototyp. Start:  python app.py   (nur Python-Standardbibliothek)."""
import argparse
import csv
import errno
import hmac
import io
import os
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import traceback
from datetime import date, datetime, timedelta
from html import escape as E
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit

import calc
import db
import holidays
import jobs
from calc import fmt

ROLES = {"mitarbeiter": "Mitarbeitende", "leitung": "Leitung", "traeger": "Träger"}
HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
SECURE = False   # True, wenn die App über HTTPS läuft (Cookie nur verschlüsselt senden)
EMAIL = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+")
SECRET = secrets.token_bytes(32)   # signiert die Hinweistexte in Weiterleitungen (gilt bis zum nächsten Start)
TIME_PATTERN = "([01]?[0-9]|2[0-3])([:.][0-5][0-9])?|24([:.]00)?"


def sign(text):
    return hmac.new(SECRET, text.encode("utf-8"), "sha256").hexdigest()[:32]


def sign_location(location):
    """Meldungen (?msg= / ?err=) werden nur angezeigt, wenn die App sie selbst erzeugt hat."""
    base, _, anchor = location.partition("#")
    q = parse_qs(urlsplit(base).query)
    for kind in ("err", "msg"):
        if q.get(kind):
            base = f"{base}&sig={sign(kind + ':' + q[kind][-1])}"
            break
    return base + ("#" + anchor if anchor else "")


def flash_from(q):
    for kind in ("err", "msg"):
        if q.get(kind):
            ok = hmac.compare_digest(q.get("sig", "").encode("utf-8"), sign(f"{kind}:{q[kind]}").encode("utf-8"))
            return (kind, q[kind]) if ok else None
    return None


def time_input(name, value="", required=False, extra="", placeholder="08:00"):
    """Uhrzeit als Textfeld: immer 24 Stunden, nie AM/PM – egal, wie der Browser eingestellt ist."""
    return (f'<input name="{name}" value="{E(value)}" placeholder="{placeholder}" maxlength="5" autocomplete="off" '
            f'pattern="{TIME_PATTERN}" title="Uhrzeit mit 24 Stunden, z. B. 08:00 oder 16:30"'
            f'{" required" if required else ""}{extra}>')


def csv_safe(text):
    """Freitext für Excel entschärfen: Zellen, die mit = + - @ beginnen, würden sonst als Formel gelesen."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def pause_reason(minutes):
    """Warum zusätzlich Pause abgezogen wird (gesetzliche Mindestpause, F15–F17)."""
    if minutes == calc.LONG_LEN:
        return "über 9 Stunden ohne Unterbrechung von mindestens 30 Minuten"
    if minutes == calc.LONG_LEN - calc.PAUSE_LEN:
        return "über 9 Stunden: 45 Minuten Pause nötig, weniger eingetragen"
    return "über 6 Stunden ohne Unterbrechung von mindestens 30 Minuten"


def outside(p, d):
    """Meldung, wenn der Tag vor dem Beginn oder nach dem Ende der Erfassung liegt – sonst None."""
    if d < p.start_date:
        return f"Die Erfassung beginnt erst am {p.start_date.strftime('%d.%m.%Y')} – davor kann nichts eingetragen werden"
    if p.end_date and d > p.end_date:
        return f"Die Erfassung endet am {p.end_date.strftime('%d.%m.%Y')} – danach kann nichts eingetragen werden"
    return None


class Redirect(Exception):
    def __init__(self, location, cookie=None):
        self.location, self.cookie = location, cookie


class Forbidden(Exception):
    pass


class NotFound(Exception):
    pass


def url(path, **kw):
    q = {k: v for k, v in kw.items() if v not in (None, "")}
    return path + ("?" + urlencode(q) if q else "")


def signed(m):
    cls = "plus" if m > 0 else "minus" if m < 0 else ""
    return f'<span class="{cls}">{fmt(m, True)}</span>'


def dstr(d, short=False):
    s = f"{d.day}.{d.month}." if short else f"{d.day}.{d.month}.{d.year}"
    return f"{calc.WD_SHORT[d.weekday()]}, {s}"


def clock(m):
    return f"{m // 60:02d}:{m % 60:02d}"   # für <input type=time>


class Ctx:
    def __init__(self, con, q, form, today):
        self.con, self.q, self.form, self.today, self.user = con, q, form, today, None
        self.ip, self.token = "", None
        self.theme, self.here = "auto", "/"     # Darstellung (Cookie) und aufgerufene Adresse für den Schalter

    def val(self, name, default=""):
        return (self.form.get(name) if name in self.form else self.q.get(name, default)) or default

    def day(self):
        try:
            return calc.parse_day(self.val("d")) if self.val("d") else self.today
        except ValueError:
            raise NotFound()

    def target(self):
        """Person, deren Daten gezeigt werden. F04: Mitarbeitende nur sich selbst."""
        raw = self.val("u")
        if not raw or raw == str(self.user["id"]):
            u = self.user
        else:
            if self.user["role"] == "mitarbeiter":
                raise Forbidden()
            u = self.con.execute("SELECT * FROM users WHERE id=?", (raw,)).fetchone()
            if not u:
                raise NotFound()
        if u["role"] == "traeger":
            raise Redirect("/leitung")
        return u

    def uparam(self, u):
        return None if u["id"] == self.user["id"] else u["id"]

    def can_write(self, u):
        return self.user["role"] == "leitung" or (self.user["role"] == "mitarbeiter" and u["id"] == self.user["id"])

    def need_write(self, u):
        if not self.can_write(u):
            raise Forbidden()

    def need(self, *roles):
        if self.user["role"] not in roles:
            raise Forbidden()


# ---------- Seitenrahmen ----------

THEMES = {"auto": ("Automatisch", "wie am Gerät eingestellt"), "hell": ("Hell", ""), "dunkel": ("Dunkel", "")}
COLOR_SCHEME = {"auto": "light dark", "hell": "light", "dunkel": "dark"}
_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">'
THEME_ICONS = {
    "auto": _SVG + '<circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 1 0 18z" fill="currentColor"/></svg>',
    "hell": _SVG + '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4'
                   'M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
    "dunkel": _SVG + '<path d="M20.5 14.5A8.5 8.5 0 1 1 9.5 3.5a7 7 0 0 0 11 11z"/></svg>',
}


def theme_switch(ctx):
    """Symbol-Schaltfläche oben rechts; das Symbol zeigt die aktuelle Darstellung, der Klick öffnet die Auswahl."""
    items = "".join(f'<button name="theme" value="{k}" aria-pressed="{"true" if k == ctx.theme else "false"}">'
                    f'{THEME_ICONS[k]}<span>{l}{f"<small>{t}</small>" if t else ""}</span></button>'
                    for k, (l, t) in THEMES.items())
    label = f"Darstellung: {THEMES[ctx.theme][0]}"
    return (f'<details class="theme"><summary title="{label}" aria-label="{label}">{THEME_ICONS[ctx.theme]}</summary>'
            f'<form class="menu" method="post" action="/darstellung"><input type="hidden" name="back" value="{E(ctx.here)}">'
            f'{items}</form></details>')


def page(ctx, title, body, active="", flash=None, print_name=None, aside=None):
    u = ctx.user
    nav = ""
    if u:
        items = []
        if u["role"] != "traeger":
            items += [("/tag", "Heute"), ("/woche", "Woche"), ("/monat", "Monat")]
        if u["role"] in ("leitung", "traeger"):
            items += [("/leitung", "Übersicht"), ("/protokoll", "Protokoll"), ("/export", "Export")]
        if u["role"] == "leitung":
            items += [("/mitarbeitende", "Mitarbeitende"), ("/feiertage", "Feiertage")]
        items += [("/einstellungen", "Einstellungen")]   # alle Rollen: dort wird auch das Passwort geändert
        links = "".join(f'<a href="{p}" class="{"on" if p == active else ""}">{t}</a>' for p, t in items)
        nav = f"<nav>{links}{print_menu(print_name) if print_name else ''}</nav>"
    who = ""
    if u:
        initial = E((u["name"].strip() or u["username"])[:1].upper())
        who = (f'<details class="usermenu"><summary title="{E(u["name"])}" aria-label="Benutzermenü von {E(u["name"])}">'
               f'{initial}</summary><div class="menu">'
               f'<div class="who"><b>{E(u["name"])}</b><span class="muted">{E(u["username"])} · {ROLES[u["role"]]}</span></div>'
               '<form method="post" action="/logout"><button>Abmelden</button></form></div></details>')
    flash = flash or flash_from(ctx.q)
    if flash and flash[0] == "msg":      # Erfolgsmeldungen (grün) werden nicht angezeigt, nur Fehler
        flash = None
    note = f'<div class="{flash[0]}">{E(flash[1])}</div>' if flash else ""
    if u and u["role"] == "leitung":
        try:
            failed = db.get_setting(ctx.con, "backup_last_error")
        except sqlite3.Error:
            failed = ""
        if failed:
            note = (f'<div class="err noprint">Achtung: Die automatische Datensicherung in den eingestellten Ordner klappt nicht '
                    f'({E(failed)}). <a href="/einstellungen">Einstellungen prüfen</a></div>') + note
    return f"""<!doctype html><html lang="de" data-theme="{ctx.theme}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="color-scheme" content="{COLOR_SCHEME[ctx.theme]}">
<title>{E(title)} – Kita Zeiterfassung</title>
<link rel="stylesheet" href="/static/style.css"></head><body>
<header class="top"><span class="brand">Kita Sonnenschein</span>{theme_switch(ctx)}{who}</header>{nav}
{f'<main class="wide"><div class="withside"><div>{note}{body}</div>{aside}</div></main>' if aside else f'<main>{note}{body}</main>'}
{MENU_SCRIPT}</body></html>"""


def person_banner(ctx, u):
    if u["id"] == ctx.user["id"]:
        return ""
    ro = "" if ctx.can_write(u) else " (nur lesend)"
    return f'<div class="hint noprint">Sie sehen das Zeitkonto von <b>{E(u["name"])}</b>{ro}. <a href="/leitung">Zurück zur Übersicht</a></div>'


# Menüs in der Kopfzeile (Darstellung, Benutzer) und das Menü ⋯ in der Navigationsleiste der Übersichten schließen bei
# Klick daneben oder mit Escape; ohne JavaScript per erneutem Klick aufs Symbol. Öffnet man eines, schließen sich die anderen.
# „Als PDF speichern“ setzt den Seitentitel kurz auf den Dateinamen, den der Browser im Druckfenster als Vorschlag nimmt.
MENU_SCRIPT = """<script>
var KITA_MENUS = "header.top details[open], details.menu[open]";
function kitaPrint(name) {
  document.querySelectorAll("details.menu[open]").forEach(function (m) { m.open = false; });
  if (name) {
    var old = document.title;
    document.title = name;
    window.addEventListener("afterprint", function () { document.title = old; }, {once: true});
  }
  window.print();
}
document.addEventListener("click", function (e) {
  document.querySelectorAll(KITA_MENUS).forEach(function (m) { if (!m.contains(e.target)) m.open = false; });
});
function kitaAbsence(box) {     // Tagesseite: Krankheit/Urlaub – nur eins ankreuzbar, speichert sofort
  if (box.checked) box.form.querySelectorAll("input[type=checkbox]").forEach(function (b) { if (b !== box) b.checked = false; });
  box.form.submit();
}
var kitaTimer;
function kitaAutosave(form) {   // Tagesseite: speichert, sobald alle Zeiten gültig sind und 0,5 s nicht getippt wurde
  clearTimeout(kitaTimer);
  kitaTimer = setTimeout(function () {
    var ok = /^\s*(([01]?[0-9]|2[0-3])[:.][0-5][0-9]|24[:.]00)\s*$/, fields = form.querySelectorAll("input[name$=start], input[name$=end]");
    var empty = Array.prototype.every.call(fields, function (f) { return !f.value.trim(); });
    if (empty && !form.dataset.has) return;              // nichts da, nichts zu löschen
    for (var i = 0; i < fields.length && !empty; i++) {
      var f = fields[i], v = f.value.trim(), pause = f.name.indexOf("pause") === 0;
      var other = pause ? form.querySelector("[name=" + f.name.replace(/(start|end)$/, function (x) { return x === "start" ? "end" : "start"; }) + "]") : null;
      if (pause && !v && other && !other.value.trim()) continue;      // leere Pausenzeile stört nicht
      if (!ok.test(v)) return;
    }
    var a = document.activeElement;
    if (a && a.form === form && a.name) sessionStorage.setItem("kitaFocus", a.name);
    form.submit();
  }, 500);
}
function kitaRemovePause(btn) {
  var form = btn.form;
  btn.closest(".pause-row").remove();
  kitaAutosave(form);
}
(function () {                  // nach dem automatischen Speichern im selben Feld weitertippen
  var name = sessionStorage.getItem("kitaFocus"), f = name && document.querySelector("#form [name='" + name + "']");
  sessionStorage.removeItem("kitaFocus");
  if (f) { f.focus(); f.setSelectionRange(f.value.length, f.value.length); }
})();
function kitaAddPause() {      // Tagesseite: weitere Pausenzeile aus der Vorlage anhängen
  var list = document.getElementById("pauses"), n = +list.dataset.next;
  list.insertAdjacentHTML("beforeend", document.getElementById("pause-row").innerHTML.replace(/__N__/g, n));
  list.dataset.next = n + 1;
  list.lastElementChild.querySelector("input").focus();
}
document.addEventListener("keydown", function (e) {
  if (e.key === "Escape") document.querySelectorAll(KITA_MENUS).forEach(function (m) {
    m.open = false; m.querySelector("summary").focus();
  });
});
</script>"""


def print_menu(file_name):
    """Menü ⋯ rechts in der Navigationsleiste der Übersichten: Drucken / als PDF speichern (file_name = Vorschlag für die PDF-Datei)."""
    return ('<details class="menu noprint"><summary title="Weitere Aktionen" aria-label="Weitere Aktionen">⋯</summary>'
            '<div class="menu-list">'
            '<button type="button" onclick="kitaPrint()">Drucken</button>'
            f'<button type="button" data-file="{E(file_name)}" onclick="kitaPrint(this.dataset.file)">Als PDF speichern</button>'
            '</div></details>')


def hidden(ctx, u, d):
    return f'<input type="hidden" name="u" value="{u["id"]}"><input type="hidden" name="d" value="{d.isoformat()}">'


def pauses_text(pauses):
    return ", ".join(f"{fmt(a)}–{fmt(b)}" for a, b in pauses)


def day_span(day):
    """Ein Tag so, wie ihn die Tagesseite zeigt: (beginn, ende, pausen) oder None."""
    if not day.blocks:
        return None
    ps = sorted([p for _, _, bp in day.blocks for p in bp] +
                [(a[1], b[0]) for a, b in zip(day.blocks, day.blocks[1:]) if b[0] > a[1]])
    return day.blocks[0][0], max(e for _, e, _ in day.blocks), ps


def times_text(day):
    span, parts = day_span(day), []
    if span:
        s, e, ps = span
        parts.append(f"{fmt(s)}–{fmt(e)}" + (f' <span class="muted">· Pause {pauses_text(ps)}</span>' if ps else ""))
    if day.reason:
        parts.append(f"<b>{day.reason}</b>")
    if day.open:
        parts.append('<span class="muted">– offen –</span>')
    return "<br>".join(parts)


# ---------- Anmeldung ----------

def login_form(ctx):
    if ctx.user:
        raise Redirect("/")
    demo = ""
    if db.get_setting(ctx.con, "demo") == "1":
        demo = """<p class="muted">Prototyp mit erfundenen Beispieldaten. Benutzer: <b>leitung</b>, <b>gruen</b>, <b>zweig</b>,
<b>kurz</b>, <b>blau</b>, <b>traeger</b> – Passwort jeweils <b>kita1234</b></p>"""
    return page(ctx, "Anmelden", f"""<div class="card" style="max-width:420px;margin:2rem auto">
<h1>Anmelden</h1><form method="post" action="/login">
<label>Benutzername <input name="username" autofocus autocomplete="username"></label>
<label>Passwort <input name="password" type="password" autocomplete="current-password"></label>
<button class="primary" style="width:100%">Anmelden</button></form>{demo}</div>""")


def login(ctx):
    con = ctx.con
    name = ctx.form.get("username", "").strip().lower()[:60]
    ukey, ipkey = "u:" + name, "ip:" + ctx.ip
    if db.locked(con, ukey, db.LOCK_USER) or db.locked(con, ipkey, db.LOCK_IP):
        raise Redirect(url("/login", err=f"Zu viele Fehlversuche. Bitte in {db.LOCK_MINUTES} Minuten noch einmal versuchen."))
    u = con.execute("SELECT * FROM users WHERE username=? AND active=1", (name,)).fetchone()
    ok = db.check_pw(ctx.form.get("password", ""), u["pw"] if u else db.DUMMY_PW)
    if not u or not ok:
        db.note_fail(con, ukey)
        db.note_fail(con, ipkey)
        if u and db.locked(con, ukey, db.LOCK_USER):
            db.log(con, u["id"], u["id"], None, "Anmeldung gesperrt", "",
                   f"{db.LOCK_USER} falsche Passwörter – {db.LOCK_MINUTES} Minuten gesperrt")
        raise Redirect(url("/login", err="Benutzername oder Passwort ist falsch"))
    db.clear_fails(con, ukey)
    token = secrets.token_urlsafe(32)
    con.execute("INSERT INTO sessions VALUES(?,?,?)", (db.token_hash(token), u["id"], datetime.now().isoformat()))
    raise Redirect("/", cookie=session_cookie(token))


def session_cookie(token):
    if token is None:
        return "sid=; Max-Age=0; Path=/"
    return f"sid={token}; HttpOnly; SameSite=Strict; Path=/" + ("; Secure" if SECURE else "")


def theme_set(ctx):
    """Hell/Dunkel/Auto für dieses Gerät merken (Cookie) und zur selben Seite zurück."""
    choice = ctx.form.get("theme", "auto")
    if choice not in THEMES:
        choice = "auto"
    try:
        back = urlsplit(ctx.form.get("back", "/"))
    except ValueError:
        back = urlsplit("/")
    path = back.path if not back.scheme and not back.netloc and ("GET", back.path) in ROUTES else "/"
    keep = [(k, v) for k, v in parse_qsl(back.query) if k not in ("msg", "err", "sig")]   # Meldungen nicht übernehmen
    raise Redirect(path + ("?" + urlencode(keep) if keep and path != "/" else ""), cookie=theme_cookie(choice))


def theme_cookie(choice):
    if choice == "auto":
        return "theme=; Max-Age=0; Path=/"
    return f"theme={choice}; Max-Age=31536000; SameSite=Lax; Path=/" + ("; Secure" if SECURE else "")


def logout(ctx):
    ctx.con.execute("DELETE FROM sessions WHERE token=?", (ctx.token,))
    raise Redirect("/login", cookie=session_cookie(None))


def password_form(ctx):
    raise Redirect("/einstellungen")             # alte Lesezeichen: das Formular steht jetzt in den Einstellungen


def password_card():
    return f"""<form method="post" action="/passwort" class="card"><h2>Passwort ändern</h2>
<label>Bisheriges Passwort <input name="old" type="password" autocomplete="current-password" required></label>
<label>Neues Passwort (mindestens {db.PW_MIN} Zeichen) <input name="new" type="password" autocomplete="new-password" required minlength="{db.PW_MIN}"></label>
<label>Neues Passwort wiederholen <input name="new2" type="password" autocomplete="new-password" required></label>
<button class="primary">Passwort speichern</button></form>"""


def password_save(ctx):
    f, u = ctx.form, ctx.user
    key = f"pw:{u['id']}"
    err = None
    if db.locked(ctx.con, key, db.LOCK_USER):
        err = f"Zu viele Fehlversuche. Bitte in {db.LOCK_MINUTES} Minuten noch einmal versuchen."
    elif not db.check_pw(f.get("old", ""), u["pw"]):
        db.note_fail(ctx.con, key)
        err = "Das bisherige Passwort stimmt nicht"
    elif len(f.get("new", "")) < db.PW_MIN:
        err = f"Das neue Passwort braucht mindestens {db.PW_MIN} Zeichen"
    elif f.get("new") != f.get("new2"):
        err = "Die beiden neuen Passwörter sind nicht gleich"
    elif f.get("new") == f.get("old"):
        err = "Das neue Passwort muss sich vom bisherigen unterscheiden"
    if err:
        raise Redirect(url("/einstellungen", err=err))
    ctx.con.execute("UPDATE users SET pw=? WHERE id=?", (db.hash_pw(f["new"]), u["id"]))
    ctx.con.execute("DELETE FROM sessions WHERE user_id=? AND token!=?", (u["id"], ctx.token))
    db.clear_fails(ctx.con, key)
    db.set_setting(ctx.con, "demo", "0")      # ab jetzt stimmt der Hinweis auf die Beispielkonten nicht mehr
    db.log(ctx.con, u["id"], u["id"], None, "Passwort geändert")
    raise Redirect(url("/einstellungen", msg="Das Passwort wurde geändert"))


def home(ctx):
    raise Redirect("/leitung" if ctx.user["role"] == "traeger" else "/tag")


# ---------- Tag (Haupteingabe) ----------

def datenav(path, unit, d, prev, nxt, up):
    """◀ zurück · Datumsfeld · vor ▶ – gleich auf Tag, Woche und Monat. Das Datumsfeld springt zu Tag/Woche/Monat
    des gewählten Datums."""
    return f"""<div class="datenav noprint">
<a class="btn" href="{url(path, d=prev.isoformat(), u=up)}">◀ {unit} zurück</a>
<form method="get" action="{path}" class="row">{f'<input type="hidden" name="u" value="{up}">' if up else ''}
<input type="date" name="d" value="{d.isoformat()}" onchange="this.form.submit()" style="width:auto"></form>
<a class="btn" href="{url(path, d=nxt.isoformat(), u=up)}">{unit} vor ▶</a></div>"""


def week_stats(ctx, u, p, d):
    mon = calc.monday(d)
    week = list(calc.daterange(mon, mon + timedelta(days=6)))
    t = calc.total(db.days(ctx.con, u, week[0], week[-1], p))
    left = max(0, t["soll"] - t["ist"])
    own = u["id"] == ctx.user["id"]
    wk = "Diese Woche" if mon == calc.monday(ctx.today) else f"Woche ab {mon.day}.{mon.month}."
    return f"""<div class="cards">
<div class="stat"><small>{"Mein Saldo" if own else "Saldo"} (Stand heute)</small><b>{signed(db.balance_today(ctx.con, u, ctx.today, p))}</b></div>
<div class="stat"><small>{wk} gearbeitet</small><b>{fmt(t["ist"])}</b> <span class="muted">von {fmt(t["soll"])}</span></div>
<div class="stat"><small>{"Das muss ich noch machen" if own else "Noch offen in dieser Woche"}</small><b>{fmt(left)}</b></div>
</div>"""


def active_absence(ctx, u, d):
    return ctx.con.execute("SELECT * FROM absences WHERE user_id=? AND day=? AND cancelled=0",
                           (u["id"], d.isoformat())).fetchone()


def day_problem(day):
    """Was an einem Tag nicht stimmt oder fehlt: ("falsch" | "fehlt", Text) oder None."""
    if day.pause:
        return "falsch", f"Zu wenig Pause: {pause_reason(day.pause)} – {fmt(day.pause)} werden abgezogen"
    if day.open:
        return "fehlt", "Nichts eingetragen"
    return None


def team_problems(ctx):
    """Für die Leitung: alle Probleme aller aktiven Beschäftigten – (art, tag, person, text), das Wichtigste zuerst:
    erst was nicht stimmt (auch heute), dann vergangene Tage ohne Eintrag; jeweils der neueste Tag zuerst."""
    today, found = ctx.today, []
    for a in accounts(ctx.con):
        p = db.person(ctx.con, a)
        first = max(p.start_date, today - timedelta(days=60))
        if first > today:
            continue
        for x in db.days(ctx.con, a, first, today, p):
            why = day_problem(x)
            if why and (why[0] == "falsch" or x.date < today):     # heute darf noch fehlen
                found.append((why[0], x.date, a, why[1]))
    found.sort(key=lambda f: (f[0] != "falsch", -f[1].toordinal(), f[2]["name"]))
    return found


def day_sidebar(ctx, u, p, d):
    """Seitenleiste der Tagesseite. Oben nach Wichtigkeit: was am angezeigten Tag nicht stimmt, was an ihm noch
    fehlt, dann der letzte vergangene Tag mit Fehler oder Lücke. Darunter die letzten 7 Tage."""
    up, today = ctx.uparam(u), ctx.today
    link = lambda x, text: f'<a href="{url("/tag", d=x.isoformat(), u=up)}">{text}</a>'
    box = lambda cls, head, day, text: (f'<div class="{cls}"><small>{head}</small><b>{link(day, dstr(day))}</b>'
                                        f'<span>{E(text)}</span></div>')
    viewed = db.days(ctx.con, u, d, d, p)[0]
    top = None                                            # oben steht höchstens ein Hinweis, immer rot
    if viewed.pause:                                      # 1. stimmt nicht (angezeigter Tag)
        top = box("side-alert", "Stimmt nicht", d, day_problem(viewed)[1])
    elif viewed.open and d <= today:                      # 2. fehlt noch (angezeigter Tag)
        top = box("side-alert", "Fehlt noch", d, "Noch nichts eingetragen")
    else:                                                 # 3. letzter vergangener Tag mit Fehler oder Lücke
        first = max(p.start_date, today - timedelta(days=60))
        past = db.days(ctx.con, u, first, today - timedelta(days=1), p) if first < today else []
        problems = [(x, day_problem(x)) for x in past if x.date != d]
        problems = [(x, why) for x, why in problems if why]
        if problems:
            last, (kind, text) = problems[-1]
            top = box("side-alert", "Stimmt nicht" if kind == "falsch" else "Fehlt noch", last.date, text)
    if ctx.user["role"] == "leitung":                    # Leitung: oben das Wichtigste aus dem ganzen Team
        found = team_problems(ctx)
        top = None
        if found:
            kind, day, a, text = found[0]
            more = (f'<span class="muted">+ {len(found) - 1} weitere – <a href="/leitung">Übersicht</a></span>'
                    if len(found) > 1 else "")
            top = (f'<div class="side-alert"><small>{"Stimmt nicht" if kind == "falsch" else "Fehlt noch"}</small>'
                   f'<b><a href="{url("/tag", d=day.isoformat(), u=ctx.uparam(a))}">{E(a["name"])}, {dstr(day)}</a></b>'
                   f'<span>{E(text)}</span>{more}</div>')
    top = [top or '<div class="side-ok"><small>Zuletzt offen</small><b>Alles eingetragen ✓</b></div>']
    week = db.days(ctx.con, u, today - timedelta(days=6), today, p)
    rows = []
    for x in week:
        why = day_problem(x) if x.date < today or x.pause else None
        if why and why[0] == "fehlt":
            state = '<span class="minus">fehlt</span>'
        elif why:
            state = f'<span class="minus" title="{E(why[1])}">⚠ {fmt(x.ist)}</span> {signed(x.diff)}'
        elif x.reason:
            state = f'<span class="muted">{E(x.reason)}</span>'
        elif x.blocks or x.credit:
            state = f'{fmt(x.ist)} {signed(x.diff) if x.workday or x.diff else ""}'
        elif x.workday:
            state = '<span class="muted">noch offen</span>'      # heute
        else:
            state = '<span class="muted">frei</span>'
        label = "Heute" if x.date == today else dstr(x.date, True)
        cls = ' class="on"' if x.date == d else ""
        rows.append(f'<li{cls}>{link(x.date, label)}<span>{state}</span></li>')
    return (f'<aside class="side noprint"><div class="side-in">{"".join(top)}<hr><h2>Letzte 7 Tage</h2>'
            f'<ul class="side-days">{"".join(rows)}</ul></div></aside>')


def view_day(ctx):
    u, d = ctx.target(), ctx.day()
    con, p, up = ctx.con, db.person(ctx.con, u), ctx.uparam(u)
    write = ctx.can_write(u)
    day = db.days(con, u, d, d, p)[0]
    rows = con.execute("SELECT * FROM entries WHERE user_id=? AND day=? ORDER BY cancelled, start",
                       (u["id"], d.isoformat())).fetchall()
    absence = active_absence(ctx, u, d)
    closure = con.execute("SELECT * FROM closures WHERE day=?", (d.isoformat(),)).fetchone()
    blocked = outside(p, d)
    can_add = write and not blocked and not absence      # neue Zeiten / Ändern nur an normalen Tagen
    hid = hidden(ctx, u, d)
    out = [person_banner(ctx, u), week_stats(ctx, u, p, d)]

    title = "Heute" if d == ctx.today else calc.WEEKDAYS[d.weekday()]
    out.append(datenav("/tag", "Tag", d, d - timedelta(days=1), d + timedelta(days=1), up))
    out.append(f"""<div class="card"><h1>{title}, {d.day}. {calc.MONTHS[d.month - 1]} {d.year}</h1>""")

    if blocked:
        ignored = " Die Einträge an diesem Tag zählen nicht mit." if any(not r["cancelled"] for r in rows) else ""
        out.append(f'<div class="hint">{E(blocked)}.{ignored}</div>')
    if closure:
        credit = f" – Gutschrift {fmt(day.credit)}" if day.credit else ""
        out.append(f'<div class="hint"><b>{calc.CLOSURES[closure["kind"]]}:</b> {E(closure["name"])}{credit}</div>')
    if absence:
        undo = (f'<form class="inline" method="post" action="/abwesenheit/storno">{hid}'
                f'<input type="hidden" name="id" value="{absence["id"]}"><button class="small">Zurücknehmen</button></form>'
                ) if write and absence["kind"] not in DAY_ABSENCES else ""
        out.append(f'<div class="hint"><b>{calc.ABSENCES[absence["kind"]]}</b> – Gutschrift {fmt(day.credit)} '
                   f'(Tagessoll inkl. Verfügungszeit) {undo}</div>')
    if not day.workday and not rows and not blocked:
        out.append('<p class="muted">Kein Arbeitstag laut Dienstplan.</p>')

    active = [r for r in rows if not r["cancelled"]]
    if can_add:
        out.append(entry_form(ctx, d, active, hid))
    elif active:                                          # nur ansehen (oder Tag gesperrt): Zeiten als Text
        s, e, ps = merged(active)
        out.append(f'<p class="times"><b>{fmt(s)}–{fmt(e)}</b> <span class="muted">'
                   f'{"Pause " + pauses_text(ps) if ps else "ohne Pause"}</span></p>')
    if write and not blocked and day.workday and not closure:
        out.append(absence_boxes(hid, absence))
    out.append("</div>")
    return page(ctx, "Tag", "".join(out), "/tag", aside=day_sidebar(ctx, u, p, d), print_name=f"Tag {d.isoformat()} {u['name']}")


def back(ctx, u, d, **kw):
    raise Redirect(url("/tag", d=d.isoformat(), u=ctx.uparam(u), **kw))


def pause_row(n, a="", b="", wrong=()):
    mark = lambda k: ' class="bad"' if k in wrong else ""
    return (f'<div class="grid pause-row"><label>Pause Beginn {time_input(f"pause{n}_start", a, extra=mark(f"pause{n}_start"), placeholder="12:00")}</label>'
            f'<label>Pause Ende {time_input(f"pause{n}_end", b, extra=mark(f"pause{n}_end"), placeholder="12:30")}</label>'
            f'<button type="button" class="rm" onclick="kitaRemovePause(this)" title="Pause entfernen" aria-label="Pause entfernen">×</button></div>')


def merged(active):
    """Alle Einträge eines Tages als ein Feldsatz: frühester Beginn, spätestes Ende, Lücken dazwischen als Pausen."""
    active = sorted(active, key=lambda r: r["start"])
    ps = [p for r in active for p in calc.pauses_from_text(r["pauses"])]
    ps += [(a["end"], b["start"]) for a, b in zip(active, active[1:]) if b["start"] > a["end"]]
    return active[0]["start"], max(r["end"] for r in active), sorted(ps)


def entry_form(ctx, d, active, hid):
    """Beginn, Ende und beliebig viele Pausen. Kein Knopf: gespeichert wird automatisch (siehe kitaAutosave)."""
    if active:
        s, e, ps = merged(active)
        s, e, pauses = clock(s), clock(e), [(clock(a), clock(b)) for a, b in ps]
    else:
        s, e, pauses = "", "", []
    if ctx.q.get("r"):      # nach einem Eingabefehler: die getippten Werte stehen lassen, falsche Felder markieren
        s, e = ctx.q.get("von", ""), ctx.q.get("bis", "")
        pauses = [tuple((p.split("-", 1) + [""])[:2]) for p in ctx.q.get("pz", "").split(";") if p]
    wrong = ctx.q.get("bad", "").split(",")
    mark = lambda k: ' class="bad"' if k in wrong else ""
    rows = "".join(pause_row(i, a, b, wrong) for i, (a, b) in enumerate(pauses, 1))
    return f"""<form id="form" class="noprint entry" method="post" action="/eintrag/speichern" oninput="kitaAutosave(this)"
data-has="{1 if active else ''}"><h2>Arbeitszeit</h2>{hid}
<div class="grid"><label>Beginn {time_input("start", s, extra=mark("start"))}</label>
<label>Ende {time_input("end", e, extra=mark("end"), placeholder="16:30")}</label></div>
<div id="pauses" class="pauses" data-next="{len(pauses) + 1}">{rows}</div>
<template id="pause-row">{pause_row("__N__")}</template>
<button type="button" class="small" onclick="kitaAddPause()">+ Pause hinzufügen</button>
<noscript><button class="primary">Speichern</button></noscript></form>"""


def read_entry(ctx, u, d, skip_id=None):
    """Beginn, Ende und Pausen aus dem Formular prüfen. Gibt (beginn, ende, pausen_text) zurück."""
    f = ctx.form
    nums = sorted({int(k[5:-6]) for k in f if k.startswith("pause") and k.endswith("_start") and k[5:-6].isdigit()}
                  | {int(k[5:-4]) for k in f if k.startswith("pause") and k.endswith("_end") and k[5:-4].isdigit()})
    raw = [(f.get(f"pause{n}_start", "").strip()[:8], f.get(f"pause{n}_end", "").strip()[:8]) for n in nums[:20]]
    raw = [(a, b) for a, b in raw if a or b]      # leere Pausenzeilen zählen nicht

    def fail(text, *bad):
        """Zurück zum Formular: Die Eingaben bleiben stehen, die falschen Felder werden markiert."""
        raise Redirect(url("/tag", d=d.isoformat(), u=ctx.uparam(u), r=1,
                           von=f.get("start", "").strip()[:8], bis=f.get("end", "").strip()[:8],
                           pz=";".join(f"{a}-{b}" for a, b in raw), bad=",".join(bad), err=text) + "#form")

    blocked = outside(db.person(ctx.con, u), d)
    if blocked:
        back(ctx, u, d, err=blocked)
    absent = active_absence(ctx, u, d)
    if absent:
        back(ctx, u, d, err=f"Für diesen Tag ist {calc.ABSENCES[absent['kind']]} eingetragen. "
                            "Bitte zuerst zurücknehmen (nur ganze Tage möglich).")
    times, wrong, why = {}, [], ""
    for k in ("start", "end"):
        try:
            times[k] = calc.parse_clock(f.get(k, ""))
        except ValueError as ex:
            wrong.append(k)
            why = why or str(ex)
    pauses = []
    for i, (a, b) in enumerate(raw, 1):
        try:
            pauses.append((calc.parse_clock(a), calc.parse_clock(b)))
        except ValueError as ex:
            wrong += [k for k, v in ((f"pause{i}_start", a), (f"pause{i}_end", b)) if not v or not valid_clock(v)]
            why = why or ("Bitte bei jeder Pause Beginn und Ende eintragen" if not a or not b else str(ex))
    if wrong:
        fail(f"{why} – nichts gespeichert", *wrong)
    s, e = times["start"], times["end"]
    err = calc.check_block(s, e, others(ctx, u, d, skip_id))
    if err:
        fail(f"{err} – nichts gespeichert", *(("end",) if e <= s else ("start", "end")))
    err, i = calc.check_pauses(s, e, pauses)
    if err:
        fail(f"{err} – nichts gespeichert", f"pause{i}_start", f"pause{i}_end")
    if not calc.segments(s, e, pauses):
        fail("Die Pausen umfassen die ganze Zeit – nichts gespeichert", "start", "end")
    return s, e, calc.pauses_to_text(pauses)


def valid_clock(text):
    try:
        calc.parse_clock(text)
        return True
    except ValueError:
        return False


def others(ctx, u, d, skip_id=None):
    return [(r["start"], r["end"]) for r in ctx.con.execute(
        "SELECT id,start,end FROM entries WHERE user_id=? AND day=? AND cancelled=0", (u["id"], d.isoformat()))
        if skip_id != "*" and r["id"] != skip_id]


def insert_entry(ctx, u, d, s, e, pauses="", action="Eintrag neu"):
    ctx.con.execute("INSERT INTO entries(user_id,day,start,end,kind,pauses) VALUES(?,?,?,?,'arbeit',?)",
                    (u["id"], d.isoformat(), s, e, pauses))
    db.log(ctx.con, ctx.user["id"], u["id"], d, action, "", db.describe(s, e, pauses))


def entry_new(ctx):
    u, d = ctx.target(), ctx.day()
    ctx.need_write(u)
    insert_entry(ctx, u, d, *read_entry(ctx, u, d))
    back(ctx, u, d, msg="Gespeichert")


def entry_save(ctx):
    """Tagesseite: die Felder speichern. Mehrere alte Einträge des Tages werden zu einem zusammengefasst,
    alle Felder leer = Arbeitszeit des Tages löschen."""
    u, d = ctx.target(), ctx.day()
    ctx.need_write(u)
    active = ctx.con.execute("SELECT * FROM entries WHERE user_id=? AND day=? AND cancelled=0 ORDER BY start",
                             (u["id"], d.isoformat())).fetchall()
    stay = url("/tag", d=d.isoformat(), u=ctx.uparam(u)) + "#form"
    f = ctx.form
    if not any(v.strip() for k, v in f.items() if k in ("start", "end") or k.startswith("pause")):
        for r in active:
            ctx.con.execute("UPDATE entries SET cancelled=1 WHERE id=?", (r["id"],))
            db.log(ctx.con, ctx.user["id"], u["id"], d, "Eintrag storniert", db.describe(r["start"], r["end"], r["pauses"]), "")
        raise Redirect(stay)
    s, e, pauses = read_entry(ctx, u, d, "*")
    if not active:
        insert_entry(ctx, u, d, s, e, pauses)
        raise Redirect(stay)
    keep, rest = active[0], active[1:]
    if not rest and (s, e, pauses) == (keep["start"], keep["end"], keep["pauses"] or ""):
        raise Redirect(stay)                              # nichts geändert: nichts protokollieren
    for r in rest:
        ctx.con.execute("UPDATE entries SET cancelled=1 WHERE id=?", (r["id"],))
    old = "; ".join(db.describe(r["start"], r["end"], r["pauses"]) for r in active)
    ctx.con.execute("UPDATE entries SET start=?, end=?, pauses=? WHERE id=?", (s, e, pauses, keep["id"]))
    db.log(ctx.con, ctx.user["id"], u["id"], d, "Eintrag geändert", old, db.describe(s, e, pauses))
    raise Redirect(stay)


def get_entry(ctx, u):
    r = ctx.con.execute("SELECT * FROM entries WHERE id=? AND user_id=? AND cancelled=0",
                        (ctx.form.get("id"), u["id"])).fetchone()
    if not r:
        raise NotFound()
    return r


def entry_edit(ctx):
    u = ctx.target()
    ctx.need_write(u)
    r = get_entry(ctx, u)
    d = date.fromisoformat(r["day"])
    s, e, pauses = read_entry(ctx, u, d, r["id"])
    stay = url("/tag", d=d.isoformat(), u=ctx.uparam(u), msg="Änderung gespeichert")
    if (s, e, pauses) == (r["start"], r["end"], r["pauses"] or ""):
        raise Redirect(stay)                              # nichts geändert: nichts protokollieren
    ctx.con.execute("UPDATE entries SET start=?, end=?, pauses=? WHERE id=?", (s, e, pauses, r["id"]))
    db.log(ctx.con, ctx.user["id"], u["id"], d, "Eintrag geändert",
           db.describe(r["start"], r["end"], r["pauses"]), db.describe(s, e, pauses))
    raise Redirect(stay)


def entry_cancel(ctx):
    u = ctx.target()
    ctx.need_write(u)
    r = get_entry(ctx, u)
    ctx.con.execute("UPDATE entries SET cancelled=1 WHERE id=?", (r["id"],))
    db.log(ctx.con, ctx.user["id"], u["id"], r["day"], "Eintrag storniert",
           db.describe(r["start"], r["end"], r["pauses"]), "storniert")
    back(ctx, u, date.fromisoformat(r["day"]), msg="Eintrag storniert")


def absence_set(ctx):
    u, d = ctx.target(), ctx.day()
    ctx.need_write(u)
    kind, con = ctx.form.get("kind"), ctx.con
    if kind not in calc.ABSENCES:
        raise NotFound()
    to = d
    if ctx.form.get("to"):
        try:
            to = calc.parse_day(ctx.form["to"])
        except ValueError:
            back(ctx, u, d, err="Bitte das Datum prüfen")
        if to < d or (to - d).days > 60:
            back(ctx, u, d, err="Das Ende muss nach dem Beginn liegen (höchstens 60 Tage)")
    p = db.person(con, u)
    span = (u["id"], d.isoformat(), to.isoformat())
    taken = {r["day"] for r in con.execute("SELECT day FROM absences WHERE user_id=? AND cancelled=0 AND day BETWEEN ? AND ?", span)}
    worked = {r["day"] for r in con.execute("SELECT day FROM entries WHERE user_id=? AND cancelled=0 AND day BETWEEN ? AND ?", span)}
    closed = {r["day"] for r in con.execute("SELECT day FROM closures WHERE day BETWEEN ? AND ?", span[1:])}
    if to == d:   # ein einzelner Tag: genaue Rückmeldung
        k = d.isoformat()
        if not p.is_workday(d):
            back(ctx, u, d, err=outside(p, d) or "Das ist kein Arbeitstag laut Dienstplan")
        if k in closed:
            back(ctx, u, d, err="Das ist ein Feiertag oder Schließtag – der Tag wird schon gutgeschrieben")
        if k in taken:
            back(ctx, u, d, err="Für diesen Tag ist schon eine Abwesenheit eingetragen")
        if k in worked:
            back(ctx, u, d, err="Für diesen Tag sind schon Zeiten eingetragen. "
                                "Bitte zuerst stornieren (nur ganze Tage möglich).")
    possible = [x for x in calc.daterange(d, to) if p.is_workday(x) and x.isoformat() not in closed]
    if not possible:      # nur Wochenende, freie Tage, Feiertage
        back(ctx, u, d, err="Im gewählten Zeitraum liegt kein Arbeitstag")
    added, skipped = 0, []
    for x in possible:
        k = x.isoformat()
        if k in taken or k in worked:
            skipped.append(x)
            continue
        con.execute("INSERT INTO absences(user_id,day,kind) VALUES(?,?,?)", (u["id"], k, kind))
        db.log(con, ctx.user["id"], u["id"], x, "Abwesenheit neu", "", calc.ABSENCES[kind])
        added += 1
    if not added:
        back(ctx, u, d, err="Es wurde nichts eingetragen: An allen Arbeitstagen im Zeitraum steht schon etwas")
    msg = f"{calc.ABSENCES[kind]} eingetragen" if to == d else f"{calc.ABSENCES[kind]}: {added} Arbeitstag(e) eingetragen"
    if skipped:
        msg += " · übersprungen (schon etwas eingetragen): " + ", ".join(f"{x.day}.{x.month}." for x in skipped)
    back(ctx, u, d, msg=msg)


DAY_ABSENCES = ("krank", "urlaub")      # als Kästchen auf der Tagesseite


def absence_boxes(hid, absence):
    """Krankheit / Urlaub für diesen Tag als Kästchen; ein Klick speichert sofort (und leert die Zeiten des Tages)."""
    cur = absence["kind"] if absence else None
    boxes = "".join(f'<label class="check"><input type="checkbox" name="{k}" value="1" onchange="kitaAbsence(this)"'
                    f'{" checked" if cur == k else ""}> {calc.ABSENCES[k]}</label>' for k in DAY_ABSENCES)
    return (f'<form method="post" action="/abwesenheit/tag" class="absence noprint">{hid}{boxes}'
            '<noscript><button class="small">Speichern</button></noscript></form>')


def absence_day(ctx):
    """Kästchen Krankheit/Urlaub: angekreuzt = für diesen Tag eintragen, leer = zurücknehmen."""
    u, d = ctx.target(), ctx.day()
    ctx.need_write(u)
    con = ctx.con
    want = [k for k in DAY_ABSENCES if ctx.form.get(k)]
    if len(want) > 1:
        back(ctx, u, d, err="Bitte nur Krankheit oder Urlaub ankreuzen")
    want = want[0] if want else None
    cur = active_absence(ctx, u, d)
    if (cur["kind"] if cur else None) == want:
        back(ctx, u, d)
    if want:
        p = db.person(con, u)
        if not p.is_workday(d):
            back(ctx, u, d, err=outside(p, d) or "Das ist kein Arbeitstag laut Dienstplan")
        if con.execute("SELECT 1 FROM closures WHERE day=?", (d.isoformat(),)).fetchone():
            back(ctx, u, d, err="Das ist ein Feiertag oder Schließtag – der Tag wird schon gutgeschrieben")
        for r in con.execute("SELECT * FROM entries WHERE user_id=? AND day=? AND cancelled=0", (u["id"], d.isoformat())):
            con.execute("UPDATE entries SET cancelled=1 WHERE id=?", (r["id"],))     # Zeiten des Tages leeren
            db.log(con, ctx.user["id"], u["id"], d, "Eintrag storniert", db.describe(r["start"], r["end"], r["pauses"]), "")
    if cur:
        con.execute("UPDATE absences SET cancelled=1 WHERE id=?", (cur["id"],))
        db.log(con, ctx.user["id"], u["id"], d, "Abwesenheit storniert", calc.ABSENCES[cur["kind"]], "storniert")
    if want:
        con.execute("INSERT INTO absences(user_id,day,kind) VALUES(?,?,?)", (u["id"], d.isoformat(), want))
        db.log(con, ctx.user["id"], u["id"], d, "Abwesenheit neu", "", calc.ABSENCES[want])
    back(ctx, u, d, msg=f"{calc.ABSENCES[want]} eingetragen" if want else "Abwesenheit zurückgenommen")


def absence_cancel(ctx):
    u = ctx.target()
    ctx.need_write(u)
    r = ctx.con.execute("SELECT * FROM absences WHERE id=? AND user_id=? AND cancelled=0",
                        (ctx.form.get("id"), u["id"])).fetchone()
    if not r:
        raise NotFound()
    ctx.con.execute("UPDATE absences SET cancelled=1 WHERE id=?", (r["id"],))
    db.log(ctx.con, ctx.user["id"], u["id"], r["day"], "Abwesenheit storniert", calc.ABSENCES[r["kind"]], "storniert")
    back(ctx, u, date.fromisoformat(r["day"]), msg="Abwesenheit zurückgenommen")


# ---------- Woche / Monat ----------

def day_table(ctx, u, ds, sums):
    up = ctx.uparam(u)
    rows = []
    for x in ds:
        cls = "" if x.workday or x.blocks else "off"
        span = day_span(x)
        breaks = sum(b - a for a, b in span[2]) + x.pause if span else x.pause
        rows.append(f'<tr class="{cls}"><td><a href="{url("/tag", d=x.date.isoformat(), u=up)}">{dstr(x.date, True)}</a></td>'
                    f'<td>{times_text(x)}</td>'
                    f'<td class="n">{fmt(breaks) if breaks else ""}</td>'
                    f'<td class="n">{fmt(x.credit) if x.credit else ""}</td>'
                    f'<td class="n"><b>{fmt(x.ist)}</b></td><td class="n">{fmt(x.soll)}</td><td class="n">{signed(x.diff)}</td></tr>')
    t = sums
    t = dict(sums, breaks=sum((sum(b - a for a, b in day_span(x)[2]) if x.blocks else 0) + x.pause for x in ds), pause=0)
    return f"""<div class="scroll"><table><tr><th>Tag</th><th>Zeiten</th><th class="n">Pausen</th>
<th class="n">Gutschrift</th><th class="n">Ist</th><th class="n">Soll</th><th class="n">+/−</th></tr>
{"".join(rows)}<tr class="sum"><td colspan="2">Summe</td><td class="n">{fmt(t["breaks"] + t["pause"])}</td>
<td class="n">{fmt(t["credit"])}</td><td class="n">{fmt(t["ist"])}</td><td class="n">{fmt(t["soll"])}</td><td class="n">{signed(t["diff"])}</td></tr></table></div>"""


def view_week(ctx):
    u, d = ctx.target(), ctx.day()
    p, up, mon = db.person(ctx.con, u), ctx.uparam(u), calc.monday(d)
    week = list(calc.daterange(mon, mon + timedelta(days=6)))
    ds = db.days(ctx.con, u, week[0], week[-1], p)
    t = calc.total(ds)
    kw = mon.isocalendar()[1]
    last = week[-1]
    span = (f"{mon.day}.–{last.day}. {calc.MONTHS[last.month - 1]} {last.year}" if mon.month == last.month else
            f"{mon.day}. {calc.MONTHS[mon.month - 1]} – {last.day}. {calc.MONTHS[last.month - 1]} {last.year}")
    body = (person_banner(ctx, u) + week_stats(ctx, u, p, d)
            + datenav("/woche", "Woche", mon, mon - timedelta(days=7), mon + timedelta(days=7), up)
            + f"""<div class="card"><h1>Woche {kw}: {span}<span class="printonly">{E(u["name"])}</span></h1>
{day_table(ctx, u, ds, t)}</div>""")
    return page(ctx, "Woche", body, "/woche", aside=day_sidebar(ctx, u, p, ctx.today), print_name=f'Woche {mon.isocalendar()[0]}-KW{kw:02d} {u["name"]}')


def month_data(con, u, y, m, p):
    first, last = calc.month_bounds(y, m)
    ds = db.days(con, u, first, last, p)
    return ds, calc.total(ds), db.balance_before(con, u, first, p)


def vacation_taken(con, u, p, year):
    rows = con.execute("SELECT day FROM absences WHERE user_id=? AND kind='urlaub' AND cancelled=0 AND day LIKE ?",
                       (u["id"], f"{year}-%"))
    closed = {r["day"] for r in con.execute("SELECT day FROM closures WHERE day LIKE ?", (f"{year}-%",))}
    return sum(p.is_workday(date.fromisoformat(r["day"])) and r["day"] not in closed for r in rows.fetchall())


def view_month(ctx):
    u = ctx.target()
    try:
        if ctx.q.get("d"):
            y, m = ctx.day().year, ctx.day().month
        else:
            y, m = int(ctx.q.get("y", ctx.today.year)), int(ctx.q.get("m", ctx.today.month))
        if not calc.MIN_YEAR <= y <= calc.MAX_YEAR:
            raise ValueError()
        date(y, m, 1)
    except (ValueError, OverflowError):
        raise NotFound()
    p, up = db.person(ctx.con, u), ctx.uparam(u)
    ds, t, carry = month_data(ctx.con, u, y, m, p)
    py, pm = (y - 1, 12) if m == 1 else (y, m - 1)
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    taken = vacation_taken(ctx.con, u, p, y)
    workdays = sum(1 for x in ds if x.workday)
    first, last = calc.month_bounds(y, m)
    base_plan = p.plan(first)
    valid = [base_plan] + [pl for pl in p.plans if first < pl.valid_from <= last and pl is not base_plan]
    line = lambda pl: (f'Grundarbeitszeit {fmt(pl.base)} + Verfügungszeit {fmt(pl.vz)} pro Woche · '
                       f'{len(pl.schedule)} Arbeitstage · Tagessoll {pl.target_text()}')
    if len(valid) == 1 and base_plan.exact:
        plan_info = f'{line(base_plan)} · Monatssoll {workdays} × {fmt(base_plan.target)} = {fmt(t["soll"])}'
    elif len(valid) == 1:
        plan_info = f'{line(base_plan)} · Monatssoll bei {workdays} Arbeitstagen: {fmt(t["soll"])}'
    else:
        plan_info = "<br>".join(
            (f'ab {pl.valid_from.day}.{pl.valid_from.month}.: ' if i else 'bis dahin: ') + line(pl)
            for i, pl in enumerate(valid)) + f'<br>Monatssoll bei {workdays} Arbeitstagen: {fmt(t["soll"])}'
    period = ""
    if p.end_date and p.end_date <= last:
        period = f'<div class="hint">Die Erfassung endet am {p.end_date.strftime("%d.%m.%Y")}.</div>'
    sel = ctx.today if (ctx.today.year, ctx.today.month) == (y, m) else first
    body = f"""{person_banner(ctx, u)}<div class="cards">
<div class="stat"><small>Übertrag Vormonat</small><b>{signed(carry)}</b></div>
<div class="stat"><small>{calc.MONTHS[m - 1]} gearbeitet</small><b>{fmt(t["ist"])}</b> <span class="muted">von {fmt(t["soll"])}</span></div>
<div class="stat"><small>Saldo Ende {calc.MONTHS[m - 1]}</small><b>{signed(carry + t["diff"])}</b></div></div>
{datenav("/monat", "Monat", sel, date(py, pm, 1), date(ny, nm, 1), up)}
<div class="card"><h1>Monatsbogen {calc.MONTHS[m - 1]} {y}<span class="printonly">{E(u["name"])}</span></h1>
<p class="muted small">{plan_info}</p>{period}
{day_table(ctx, u, ds, t)}</div>
<div class="card"><h2>Urlaub {y}</h2>Anspruch {u["vacation"]} Tage · genommen/eingetragen {taken} · verbleibend <b>{u["vacation"] - taken}</b></div>
<p class="printonly">Datum, Unterschrift Mitarbeiter/in: ______________________ &nbsp; Leitung: ______________________</p>"""
    return page(ctx, "Monat", body, "/monat", aside=day_sidebar(ctx, u, p, ctx.today), print_name=f'Monatsbogen {y}-{m:02d} {u["name"]}')


# ---------- Leitung / Träger ----------

def accounts(con, active_only=True):
    sql = "SELECT * FROM users WHERE role!='traeger'" + (" AND active=1" if active_only else "") + " ORDER BY name"
    return con.execute(sql).fetchall()


def view_overview(ctx):
    ctx.need("leitung", "traeger")
    rows = []
    for u in accounts(ctx.con):
        p = db.person(ctx.con, u)
        plan = p.plan(ctx.today)
        bal = db.balance_today(ctx.con, u, ctx.today, p)
        flag = bal >= calc.WARN_BALANCE
        n_open = len(db.open_days(ctx.con, u, ctx.today, p=p))
        me = None if u["id"] == ctx.user["id"] else u["id"]
        rows.append(f'<tr class="{"flag" if flag else ""}"><td><b>{E(u["name"])}</b><br><span class="muted">{ROLES[u["role"]]}</span></td>'
                    f'<td class="n">{fmt(plan.base + plan.vz)}</td><td class="n">{plan.target_text()}</td><td class="n">{signed(bal)}</td>'
                    f'<td>{"<span class=badge>Gesprächsbedarf (ab +40:00)</span>" if flag else ""}'
                    f'{f" {n_open} Tage offen" if n_open else ""}</td>'
                    f'<td class="noprint"><a href="{url("/tag", u=me)}">Tag</a> · <a href="{url("/woche", u=me)}">Woche</a> · '
                    f'<a href="{url("/monat", u=me)}">Monat</a></td></tr>')
    warn = ""
    clash = ctx.con.execute(
        "SELECT DISTINCT u.id, u.name, a.day FROM absences a JOIN entries e ON e.user_id=a.user_id AND e.day=a.day "
        "JOIN users u ON u.id=a.user_id WHERE a.cancelled=0 AND e.cancelled=0 ORDER BY a.day DESC LIMIT 20").fetchall()
    if clash and ctx.user["role"] == "leitung":
        links = ", ".join(
            f'<a href="{url("/tag", u=None if r["id"] == ctx.user["id"] else r["id"], d=r["day"])}">'
            f'{E(r["name"])}, {date.fromisoformat(r["day"]).strftime("%d.%m.%Y")}</a>' for r in clash)
        warn = ('<div class="hint">An diesen Tagen stehen Abwesenheit <b>und</b> Arbeitszeit zugleich (aus einem älteren '
                f'Programmstand) – dort zählt beides. Bitte eines von beiden zurücknehmen bzw. stornieren: {links}</div>')
    body = f"""<h1>Übersicht aller Mitarbeitenden</h1><p class="printonly">Stand {ctx.today.strftime("%d.%m.%Y")}</p>{warn}<div class="card"><div class="scroll"><table>
<tr><th>Name</th><th class="n">Wochensoll</th><th class="n">Tagessoll</th><th class="n">Saldo (Stand heute)</th><th>Hinweis</th><th class="noprint">Ansehen</th></tr>
{"".join(rows)}</table></div></div>"""
    return page(ctx, "Übersicht", body, "/leitung", print_name=f"Übersicht {ctx.today.isoformat()}")


AUDIT_PAGE = 200


def view_audit(ctx):
    ctx.need("leitung", "traeger")
    con = ctx.con
    names = {r["id"]: r["name"] for r in con.execute("SELECT id,name FROM users")}
    uid = ctx.q.get("u", "")
    try:
        pg = min(max(int(ctx.q.get("seite", 0)), 0), 100_000)
    except ValueError:
        pg = 0
    where, args = ("WHERE user_id=?", (uid,)) if uid else ("", ())
    total = con.execute(f"SELECT COUNT(*) FROM audit {where}", args).fetchone()[0]
    rows = con.execute(f"SELECT * FROM audit {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                       (*args, AUDIT_PAGE, pg * AUDIT_PAGE)).fetchall()
    opts = '<option value="">Alle</option>' + "".join(
        f'<option value="{k}"{" selected" if str(k) == uid else ""}>{E(v)}</option>' for k, v in sorted(names.items(), key=lambda x: x[1]))
    trs = "".join(
        f'<tr><td>{E(r["at"].replace("T", " "))}</td><td>{E(names.get(r["by_id"], "?"))}</td>'
        f'<td>{E(names.get(r["user_id"], "–"))}</td><td>{E(date.fromisoformat(r["day"]).strftime("%d.%m.%Y")) if r["day"] else ""}</td>'
        f'<td>{E(r["action"])}</td><td>{E(r["old"])}</td><td>{E(r["new"])}</td></tr>' for r in rows)
    first = pg * AUDIT_PAGE + 1 if rows else 0
    newer = f'<a class="btn small" href="{url("/protokoll", u=uid, seite=pg - 1 or None)}">◀ Neuere</a>' if pg else ""
    older = (f'<a class="btn small" href="{url("/protokoll", u=uid, seite=pg + 1)}">Ältere ▶</a>'
             if (pg + 1) * AUDIT_PAGE < total else "")
    pager = (f'<div class="row between noprint" style="margin:.6rem 0"><span>{newer}</span>'
             f'<span class="muted">Einträge {first}–{pg * AUDIT_PAGE + len(rows)} von {total} (neueste zuerst)</span><span>{older}</span></div>')
    who = names.get(int(uid)) if uid.isdigit() else None
    shown = f'Betrifft: {E(who)} · ' if who else ""
    body = f"""<h1>Änderungsprotokoll</h1><p class="printonly">{shown}Einträge {first}–{pg * AUDIT_PAGE + len(rows)} von {total}, Stand {ctx.today.strftime("%d.%m.%Y")}</p>
<form method="get" class="row noprint" style="margin-bottom:.8rem">
<select name="u" onchange="this.form.submit()" style="max-width:300px">{opts}</select></form>{pager}
<div class="card"><div class="scroll"><table><tr><th>Wann</th><th>Wer</th><th>Betrifft</th><th>Tag</th><th>Was</th><th>Alter Wert</th><th>Neuer Wert</th></tr>
{trs or '<tr><td colspan="7" class="muted">Keine Einträge.</td></tr>'}</table></div></div>{pager}"""
    return page(ctx, "Protokoll", body, "/protokoll",
                print_name=f"Änderungsprotokoll {ctx.today.isoformat()}" + (f" {who}" if who else ""))


def view_export(ctx):
    ctx.need("leitung", "traeger")
    return page(ctx, "Export", """<h1>Export für den Träger</h1><div class="card">
<p>Die Dateien lassen sich mit Excel oder LibreOffice öffnen.</p><div class="row">
<a class="btn primary" href="/export/zeiten.csv">Alle Einträge (CSV)</a>
<a class="btn primary" href="/export/salden.csv">Monatssalden (CSV)</a></div></div>""", "/export")


def csv_response(name, header, rows):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(header)
    w.writerows(rows)
    return ("csv", name, ("﻿" + buf.getvalue()).encode("utf-8"))


def export_entries(ctx):
    ctx.need("leitung", "traeger")
    rows = []
    for r in ctx.con.execute("SELECT u.name, e.* FROM entries e JOIN users u ON u.id=e.user_id ORDER BY u.name, e.day, e.start"):
        ps = calc.pauses_from_text(r["pauses"])
        work = sum(b - a for a, b in calc.segments(r["start"], r["end"], ps))
        rows.append([csv_safe(r["name"]), r["day"], "Arbeitszeit", fmt(r["start"]), fmt(r["end"]), pauses_text(ps),
                     fmt(work), "storniert" if r["cancelled"] else "aktiv"])
    for r in ctx.con.execute("SELECT u.name, a.* FROM absences a JOIN users u ON u.id=a.user_id ORDER BY u.name, a.day"):
        rows.append([csv_safe(r["name"]), r["day"], calc.ABSENCES[r["kind"]], "", "", "", "", "storniert" if r["cancelled"] else "aktiv"])
    rows.sort(key=lambda x: (x[0], x[1]))     # stabil: innerhalb eines Tages bleibt die Reihenfolge nach Uhrzeit
    return csv_response("zeiten.csv", ["Name", "Datum", "Art", "Beginn", "Ende", "Pausen", "Arbeitszeit", "Status"], rows)


def export_balances(ctx):
    ctx.need("leitung", "traeger")
    rows = []
    for u in accounts(ctx.con, active_only=False):
        p = db.person(ctx.con, u)
        y, m = p.start_date.year, p.start_date.month
        bal = p.start_balance
        until = min(ctx.today, p.end_date) if p.end_date else ctx.today   # nach dem Austritt kein Soll mehr
        while (y, m) <= (until.year, until.month):
            first, last = calc.month_bounds(y, m)
            ds = db.days(ctx.con, u, max(first, p.start_date), min(last, until), p)
            if last < ctx.today:
                state = "abgeschlossen"
            elif p.end_date and p.end_date <= ctx.today:
                state = f"abgeschlossen (Erfassung bis {p.end_date.strftime('%d.%m.%Y')})"
            else:       # laufender Monat: nur bis heute, wie der „Saldo (Stand heute)“ in der Übersicht
                state = f"laufend, Stand {ctx.today.strftime('%d.%m.%Y')}"
                if ds and ds[-1].date == ctx.today and ds[-1].open:
                    ds = ds[:-1]        # heute zählt erst, wenn etwas eingetragen ist
            t = calc.total(ds)
            rows.append([csv_safe(u["name"]), f"{y}-{m:02d}", fmt(bal, True), fmt(t["ist"]), fmt(t["soll"]),
                         fmt(t["diff"], True), fmt(bal + t["diff"], True), state])
            bal += t["diff"]
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return csv_response("salden.csv", ["Name", "Monat", "Übertrag", "Ist", "Soll", "Differenz", "Saldo", "Stand"], rows)


# ---------- Mitarbeitende verwalten (F01, F05, F06) ----------

def plan_days_text(plan):
    return ", ".join(f"{calc.WD_SHORT[w]} {fmt(s)}–{fmt(e)}" for w, (s, e) in sorted(plan.schedule.items()))


def view_people(ctx):
    ctx.need("leitung")
    trs = []
    for u in ctx.con.execute("SELECT * FROM users ORDER BY active DESC, name").fetchall():
        p = db.person(ctx.con, u)
        plan = p.plan(ctx.today)
        nxt = next((pl for pl in p.plans if pl.valid_from > ctx.today), None)
        change = f'<br><span class="muted">Änderung ab {nxt.valid_from.strftime("%d.%m.%Y")}</span>' if nxt else ""
        trs.append(f'<tr class="{"" if u["active"] else "off"}"><td><b>{E(u["name"])}</b><br><span class="muted">{E(u["username"])}'
                   f'{"" if u["active"] else " · deaktiviert"}</span></td><td>{ROLES[u["role"]]}</td>'
                   f'<td class="n">{fmt(plan.base)}</td><td class="n">{fmt(plan.vz)}</td><td class="n">{plan.target_text()}</td>'
                   f'<td>{plan_days_text(plan)}{change}</td>'
                   f'<td><a class="btn small" href="/mitarbeitende/bearbeiten?id={u["id"]}">Bearbeiten</a></td></tr>')
    body = f"""<div class="row between"><h1>Mitarbeitende</h1><a class="btn primary" href="/mitarbeitende/bearbeiten">+ Neu anlegen</a></div>
<div class="card"><div class="scroll"><table><tr><th>Name</th><th>Rolle</th><th class="n">Grundarbeitszeit</th><th class="n">Verf.-Zeit</th>
<th class="n">Tagessoll</th><th>Dienstplan (Kernzeit) heute</th><th></th></tr>{"".join(trs)}</table></div></div>"""
    return page(ctx, "Mitarbeitende", body, "/mitarbeitende")


class FormError(Exception):
    """Eingabefehler im Formular: Text und die Felder, die markiert werden sollen."""

    def __init__(self, text, *fields):
        super().__init__(text)
        self.text, self.fields = text, fields


def person_values(ctx, u, plan, edit_plan=False):
    """Formularwerte (alles Text) aus der Datenbank bzw. Vorgaben für eine neue Person.
    edit_plan: Das Formular wurde über „Bisherige Pläne → Bearbeiten“ geöffnet und ändert genau diesen Plan."""
    v = {"id": u["id"] if u else "", "plan": plan.id if edit_plan and plan.id else "",
         "name": u["name"] if u else "", "username": u["username"] if u else "",
         "role": u["role"] if u else "mitarbeiter", "email": u["email"] if u else "",
         "vacation": u["vacation"] if u else 30,
         "start_date": u["start_date"] if u else ctx.today.replace(day=1).isoformat(),
         "end_date": u["end_date"] if u else "",
         "start_balance": fmt(u["start_balance"] if u else 0, True),
         "base": fmt(plan.base), "vz": fmt(plan.vz),
         "valid_from": plan.valid_from.isoformat() if plan.id else "",
         "active": "1" if (u["active"] if u else 1) else ""}
    for w in range(7):
        s, e = plan.schedule.get(w, (None, None))
        v[f"von{w}"] = clock(s) if s is not None else ""
        v[f"bis{w}"] = clock(e) if e is not None else ""
    return {k: str(x) for k, x in v.items()}


def person_form_page(ctx, u, p, v, err=None, bad=()):
    """Formular aus den Werten v aufbauen. Nach einem Eingabefehler sind das die abgeschickten Werte,
    damit nichts neu getippt werden muss; die fehlerhaften Felder (bad) werden markiert."""
    g = lambda k: E(v.get(k, ""))
    mark = lambda k: (' class="bad"' if k in bad else "") + (" autofocus" if bad and k == bad[0] else "")
    edit = next((pl for pl in p.plans if str(pl.id) == v.get("plan")), None)     # wird genau dieser Plan bearbeitet?
    plan = edit or (p.plan(ctx.today) if p.plans else None)
    roles = "".join(f'<option value="{k}"{" selected" if k == v.get("role") else ""}>{t}</option>' for k, t in ROLES.items())
    rows = "".join(
        f'<tr><td>{calc.WEEKDAYS[w]}</td><td>{time_input(f"von{w}", v.get(f"von{w}", ""), extra=mark(f"von{w}"))}</td>'
        f'<td>{time_input(f"bis{w}", v.get(f"bis{w}", ""), extra=mark(f"bis{w}"))}</td></tr>' for w in range(7))
    hint = since = history = ""
    if plan and not err:
        net = sum(e - s - calc.pause_deduction([(s, e)]) for s, e in plan.schedule.values())
        if net != plan.base:
            hint = (f'<div class="hint">Hinweis: Der Dienstplan ergibt {fmt(net)} pro Woche (nach Pausenabzug), '
                    f'hinterlegt sind {fmt(plan.base)} Grundarbeitszeit.</div>')
        hint += (f'<p class="muted">Tagessoll: ({fmt(plan.base)} + {fmt(plan.vz)}) / {len(plan.schedule)} Arbeitstage = '
                 f'<b>{plan.target_text()}</b>'
                 + ("" if plan.exact else " (geht nicht glatt auf: die ersten Arbeitstage der Woche zählen eine Minute mehr, "
                                          "damit die Woche genau stimmt)") + '</p>')
    if p.plans and edit:
        since = f"""<div class="hint">Sie bearbeiten den Plan, der bisher ab <b>{edit.valid_from.strftime("%d.%m.%Y")}</b> gilt.
Geänderte Zeiten berichtigen diesen Plan (wirkt rückwirkend ab seinem Stichtag); ein anderes Datum verschiebt seinen Stichtag.
<a href="{url("/mitarbeitende/bearbeiten", id=u["id"])}">Stattdessen eine neue Regelung ab einem späteren Tag anlegen</a></div>
<label style="max-width:22rem">Dieser Plan gilt ab
<input type="date" name="valid_from" value="{g("valid_from")}" required{mark("valid_from")}></label>"""
    elif p.plans:
        since = f"""<label style="max-width:22rem">Arbeitszeit und Dienstplan gelten ab
<input type="date" name="valid_from" value="{g("valid_from")}" required{mark("valid_from")}></label>
<p class="muted"><b>Ändert sich die Arbeitszeit ab einem bestimmten Tag?</b> Dann hier den ersten Tag der neuen Regelung eintragen
und unten die neuen Zeiten – alles davor bleibt unverändert. Bleibt das Datum stehen, wird der angezeigte Plan berichtigt
(wirkt rückwirkend ab diesem Datum). Einen Stichtag verschieben: unten bei „Bisherige Pläne“ auf „Bearbeiten“.</p>"""
    if p.plans:
        today_plan = p.plan(ctx.today)
        trs = []
        for pl in p.plans:
            ask = ("Diesen Plan löschen? Dann gilt der nächste Plan rückwirkend auch für die Zeit davor – bisherige Salden können sich ändern."
                   if pl is p.plans[0] else
                   "Diesen Plan löschen? Ab seinem Stichtag gilt dann wieder der Plan davor – Salden ab diesem Tag können sich ändern.")
            delete = (f'<form class="inline" method="post" action="/mitarbeitende/plan-loeschen" onsubmit="return confirm(\'{ask}\')">'
                      f'<input type="hidden" name="id" value="{u["id"]}"><input type="hidden" name="plan" value="{pl.id}">'
                      f'<button class="small">Löschen</button></form>') if len(p.plans) > 1 else ""
            marks = ((" <span class=badge>gilt heute</span>" if pl is today_plan else "")
                     + (" (wird gerade bearbeitet)" if pl is edit else " (oben angezeigt)" if pl is plan else ""))
            trs.append(f'<tr class="{"sum" if pl is plan else ""}"><td>{pl.valid_from.strftime("%d.%m.%Y")}{marks}</td>'
                       f'<td class="n">{fmt(pl.base)}</td><td class="n">{fmt(pl.vz)}</td><td class="n">{pl.target_text()}</td>'
                       f'<td>{plan_days_text(pl)}</td><td><a class="btn small" href="{url("/mitarbeitende/bearbeiten", id=u["id"], plan=pl.id)}">Bearbeiten</a> {delete}</td></tr>')
        history = f"""<div class="card"><h2>Bisherige Pläne</h2><div class="scroll"><table><tr><th>Gilt ab</th><th class="n">Grundarbeitszeit</th>
<th class="n">Verf.-Zeit</th><th class="n">Tagessoll</th><th>Kernzeit</th><th></th></tr>{"".join(trs)}</table></div></div>"""
    body = f"""<h1>{"Mitarbeitende bearbeiten" if u else "Neu anlegen"}</h1>{hint}
<form method="post" action="/mitarbeitende/speichern" class="card" novalidate>
<input type="hidden" name="id" value="{g("id")}"><input type="hidden" name="plan" value="{g("plan")}">
<div class="grid"><label>Name <input name="name" value="{g("name")}" required maxlength="80"{mark("name")}></label>
<label>Benutzername <input name="username" value="{g("username")}" required maxlength="60" autocomplete="off"{mark("username")}></label>
<label>{"Neues Passwort (leer = bleibt)" if u else f"Passwort (mind. {db.PW_MIN} Zeichen)"} <input name="password" type="password" autocomplete="new-password"{mark("password")}></label>
<label>Rolle <select name="role"{mark("role")}>{roles}</select></label>
<label>E-Mail für Erinnerungen (freiwillig) <input name="email" value="{g("email")}"{mark("email")}></label></div>
<div class="grid" style="margin-top:.8rem">
<label>Urlaubstage pro Jahr <input name="vacation" type="number" min="0" max="60" value="{g("vacation")}"{mark("vacation")}></label>
<label>Erfassung ab <input name="start_date" type="date" value="{g("start_date")}" required{mark("start_date")}></label>
<label>Erfassung bis (nur bei Austritt) <input name="end_date" type="date" value="{g("end_date")}"{mark("end_date")}></label>
<label>Startsaldo (Übertrag) <input name="start_balance" value="{g("start_balance")}" placeholder="+0:00"{mark("start_balance")}></label></div>
<h2 style="margin-top:1.2rem">Arbeitszeit und Dienstplan</h2>{since}
<div class="grid">
<label>Grundarbeitszeit pro Woche <input name="base" value="{g("base")}" placeholder="25:00"{mark("base")}></label>
<label>Verfügungszeit pro Woche <input name="vz" value="{g("vz")}" placeholder="2:00"{mark("vz")}></label></div>
<p class="muted">Kernzeit je Wochentag (24 Stunden, z. B. 08:00 bis 13:00). Leer lassen = kein Arbeitstag.
Die Zahl der ausgefüllten Tage sind die Arbeitstage pro Woche.</p>
<div class="scroll"><table style="max-width:480px"><tr><th>Tag</th><th>Von</th><th>Bis</th></tr>{rows}</table></div>
<label class="check" style="margin-top:1rem"><input type="checkbox" name="active" value="1" {"checked" if v.get("active") else ""}> Aktiv (kann sich anmelden)</label>
<div class="row"><button class="primary">Speichern</button><a class="btn" href="/mitarbeitende">Abbrechen</a></div></form>{history}"""
    flash = ("err", err + " – bitte die markierten Felder prüfen. Es wurde noch nichts gespeichert.") if err else None
    return page(ctx, "Mitarbeitende", body, "/mitarbeitende", flash=flash)


def view_person_form(ctx):
    ctx.need("leitung")
    uid = ctx.q.get("id")
    u = ctx.con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() if uid else None
    if uid and not u:
        raise NotFound()
    p = db.person(ctx.con, u) if u else calc.Person()
    plan = p.plan(ctx.today)
    if ctx.q.get("plan"):
        plan = next((pl for pl in p.plans if str(pl.id) == ctx.q["plan"]), None)
        if not plan:
            raise NotFound()
    return person_form_page(ctx, u, p, person_values(ctx, u, plan, edit_plan=bool(ctx.q.get("plan"))))


def person_save(ctx):
    ctx.need("leitung")
    f, con = ctx.form, ctx.con
    uid = f.get("id") or None
    if uid and not (uid.isascii() and uid.isdigit()):
        raise NotFound()
    old = con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() if uid else None
    if uid and not old:
        raise NotFound()
    p_old = db.person(con, old) if old else calc.Person()
    try:
        person_store(ctx, old, p_old)
    except FormError as ex:
        con.rollback()
        posted = {k: str(val) for k, val in f.items() if k != "password"}
        return person_form_page(ctx, old, p_old, posted, ex.text, ex.fields)
    raise Redirect(url("/mitarbeitende", msg="Gespeichert"))


def person_store(ctx, old, p_old):
    """Prüft die Eingaben (FormError mit Feldnamen) und speichert Person und Dienstplan."""
    f, con = ctx.form, ctx.con
    uid = old["id"] if old else None

    def day_field(name, required=True):
        if not f.get(name) and not required:
            return None
        try:
            return calc.parse_day(f.get(name, ""))
        except ValueError:
            raise FormError(f"Bitte ein gültiges Datum eintragen (Jahr {calc.MIN_YEAR} bis {calc.MAX_YEAR})", name)

    def hours_field(name):
        try:
            return calc.parse_hm(f.get(name) or "0", 80 * 60)
        except ValueError:
            raise FormError("Bitte Stunden im Format Stunden:Minuten eingeben, z. B. 25:00 (höchstens 80:00)", name)

    name, username = f.get("name", "").strip(), f.get("username", "").strip().lower()
    role, email = f.get("role"), f.get("email", "").strip()
    if not name or len(name) > 80:
        raise FormError("Bitte einen Namen eintragen (höchstens 80 Zeichen)", "name")
    if not username or len(username) > 60:
        raise FormError("Bitte einen Benutzernamen eintragen (höchstens 60 Zeichen)", "username")
    if role not in ROLES:
        raise FormError("Bitte eine Rolle auswählen", "role")
    if (not old or f.get("password")) and len(f.get("password", "")) < db.PW_MIN:
        raise FormError(f"Das Passwort braucht mindestens {db.PW_MIN} Zeichen", "password")
    if email and not EMAIL.fullmatch(email):
        raise FormError("Bitte die E-Mail-Adresse prüfen", "email")
    try:
        vacation = int(f.get("vacation") or 0)
        if not 0 <= vacation <= 366:
            raise ValueError()
    except ValueError:
        raise FormError("Bitte die Urlaubstage prüfen", "vacation")
    start = day_field("start_date")
    end = day_field("end_date", required=False)
    if end and end < start:
        raise FormError("„Erfassung bis“ liegt vor „Erfassung ab“", "end_date")
    try:
        balance = calc.parse_signed(f.get("start_balance") or "0")
    except ValueError:
        raise FormError("Bitte den Startsaldo im Format Stunden:Minuten eingeben, z. B. +3:15 oder -2:00", "start_balance")
    base, vz = hours_field("base"), hours_field("vz")
    valid_from = day_field("valid_from") if old and p_old.plans and "valid_from" in f else start
    active = 1 if f.get("active") else 0
    sched = {}
    for w in range(7):
        a, b = f.get(f"von{w}", "").strip(), f.get(f"bis{w}", "").strip()
        if a or b:
            try:
                s, e = calc.parse_clock(a), calc.parse_clock(b)
            except ValueError:
                raise FormError(f"{calc.WEEKDAYS[w]}: Bitte Von und Bis als Uhrzeit eintragen, z. B. 08:00 und 13:00",
                                *[k for k, val in ((f"von{w}", a), (f"bis{w}", b)) if not re.fullmatch(TIME_PATTERN, val)])
            if e <= s:
                raise FormError(f"{calc.WEEKDAYS[w]}: Ende liegt vor Beginn", f"bis{w}")
            sched[w] = (s, e)
    if role != "traeger" and not sched:
        raise FormError("Bitte mindestens einen Arbeitstag im Dienstplan eintragen", "von0", "bis0")
    if sched and base <= 0:
        raise FormError("Bitte die Grundarbeitszeit pro Woche eintragen, z. B. 25:00", "base")
    if old and old["id"] == ctx.user["id"] and (role != "leitung" or not active):
        raise FormError("Das eigene Konto kann nicht deaktiviert oder herabgestuft werden", "role")
    leaving = False
    if not active and not end:
        if old and not old["active"]:
            raise FormError("Deaktivierte Personen brauchen ein Datum bei „Erfassung bis“ (der letzte Tag, der zählt)", "end_date")
        end, leaving = max(ctx.today, start), True     # Austritt: ab morgen entsteht kein Soll mehr
    if old:
        lo, hi = con.execute(
            "SELECT MIN(day), MAX(day) FROM (SELECT day FROM entries WHERE user_id=? AND cancelled=0 "
            "UNION ALL SELECT day FROM absences WHERE user_id=? AND cancelled=0)", (uid, uid)).fetchone()
        nice = lambda iso: date.fromisoformat(iso).strftime("%d.%m.%Y")
        if lo and start.isoformat() != old["start_date"] and start.isoformat() > lo:
            raise FormError(f"Vor dem neuen Beginn sind schon Zeiten eingetragen (frühester Tag: {nice(lo)}). "
                            "Diese würden nicht mehr mitzählen", "start_date")
        if hi and end and end.isoformat() != old["end_date"] and end.isoformat() < hi:
            if leaving:
                raise FormError(f"Nach heute sind schon Zeiten eingetragen (letzter Tag: {nice(hi)}). Bitte diese zuerst "
                                "stornieren oder bei „Erfassung bis“ den letzten Tag eintragen, der zählen soll", "end_date")
            raise FormError(f"Nach dem neuen Ende sind schon Zeiten eingetragen (letzter Tag: {nice(hi)}). "
                            "Diese würden nicht mehr mitzählen", "end_date")
        if not old["active"] and active and end and end <= ctx.today and end.isoformat() == old["end_date"]:
            raise FormError(f"Die Person ist wieder aktiv, aber die Erfassung endet am {end.strftime('%d.%m.%Y')}. "
                            "Bitte „Erfassung bis“ leeren oder anpassen", "end_date")

    def summary(u):
        return (f'{u["name"]}, {u["username"]}, {ROLES[u["role"]]}, Urlaub {u["vacation"]}, ab {u["start_date"]}'
                + (f' bis {u["end_date"]}' if u["end_date"] else "")
                + f', Startsaldo {fmt(u["start_balance"], True)}, {"aktiv" if u["active"] else "deaktiviert"}'
                + (f', {u["email"]}' if u["email"] else ""))

    new = dict(name=name, username=username, role=role, vacation=vacation, start_date=start.isoformat(),
               end_date=end.isoformat() if end else "", start_balance=balance, active=active, email=email)
    try:
        if old:
            before = summary(old)
            con.execute("UPDATE users SET name=?, username=?, role=?, vacation=?, start_date=?, end_date=?, start_balance=?, "
                        "active=?, email=? WHERE id=?",
                        (name, username, role, vacation, new["start_date"], new["end_date"], balance, active, email, uid))
            if f.get("password"):
                con.execute("UPDATE users SET pw=? WHERE id=?", (db.hash_pw(f["password"]), uid))
                con.execute("DELETE FROM sessions WHERE user_id=? AND token!=?", (uid, ctx.token))
                for key in ("u:" + old["username"], "u:" + username, f"pw:{uid}"):
                    db.clear_fails(con, key)       # eine Anmeldesperre soll das neue Passwort nicht aufhalten
                db.set_setting(con, "demo", "0")
                db.log(con, ctx.user["id"], uid, None, "Passwort neu gesetzt")
            if not active:
                con.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        else:
            before = ""
            uid = con.execute("INSERT INTO users(username,pw,name,role,vacation,start_date,end_date,start_balance,active,email) "
                              "VALUES(?,?,?,?,?,?,?,?,?,?)",
                              (username, db.hash_pw(f["password"]), name, role, vacation, new["start_date"], new["end_date"],
                               balance, active, email)).lastrowid
    except sqlite3.IntegrityError:
        raise FormError("Diesen Benutzernamen gibt es schon", "username")
    if before != summary(new):
        db.log(con, ctx.user["id"], uid, None, "Stammdaten geändert" if old else "Person angelegt", before, summary(new))

    if sched or base or vz:
        stamp = lambda d: d.strftime("%d.%m.%Y")
        text = calc.Plan(valid_from, base, vz, sched).text()
        edited = next((pl for pl in p_old.plans if str(pl.id) == f.get("plan")), None)
        exact = next((pl for pl in p_old.plans if pl.valid_from == valid_from), None)
        if edited:
            # Über „Bisherige Pläne → Bearbeiten“: genau dieser Plan wird geändert (Zeiten und/oder Stichtag).
            if exact and exact is not edited:
                raise FormError(f"Ab dem {stamp(valid_from)} gibt es schon einen anderen Plan. Bitte diesen in der Liste "
                                "„Bisherige Pläne“ bearbeiten oder löschen", "valid_from")
            first, last = sorted((edited.valid_from, valid_from))
            jumped = next((pl for pl in p_old.plans if pl is not edited and first < pl.valid_from < last), None)
            if jumped:      # sonst gälte plötzlich ein anderer Plan für Zeiten, die schon abgerechnet sind
                raise FormError(f"Der Stichtag kann nicht über den Plan vom {stamp(jumped.valid_from)} hinweg verschoben werden. "
                                "Für eine neue Regelung bitte „Stattdessen eine neue Regelung … anlegen“ wählen", "valid_from")
            moved, changed = edited.valid_from != valid_from, not edited.same(base, vz, sched)
            if moved or changed:
                db.update_plan(con, edited.id, valid_from, base, vz, sched)
                db.log(con, ctx.user["id"], uid, None,
                       "Dienstplan berichtigt" if changed else "Dienstplan: Stichtag verschoben",
                       f"ab {stamp(edited.valid_from)}: {edited.text()}", f"ab {stamp(valid_from)}: {text}")
        else:
            # Normales Formular: gleiches Datum = Plan berichtigen, neues Datum = neue Regelung ab diesem Tag.
            # Ein vorhandener Plan wird hier nie verschoben – alles vor dem Datum bleibt, wie es ist.
            current = exact or (p_old.plan(valid_from) if p_old.plans else None)
            if not current or not current.same(base, vz, sched):
                db.save_plan(con, uid, valid_from, base, vz, sched)
                db.log(con, ctx.user["id"], uid, None,
                       ("Dienstplan berichtigt" if exact else "Dienstplan geändert") if p_old.plans else "Dienstplan angelegt",
                       current.text() if current else "", f"ab {stamp(valid_from)}: {text}")
            elif not exact and "valid_from" in f:
                raise FormError(f"Ab dem {stamp(valid_from)} gilt ohnehin schon genau dieser Plan – es gäbe nichts zu ändern. "
                                "Für eine neue Regelung bitte unten die neuen Zeiten eintragen. Soll ein Stichtag verschoben "
                                "werden: unten bei „Bisherige Pläne“ auf „Bearbeiten“", "valid_from")


def plan_delete(ctx):
    ctx.need("leitung")
    u = ctx.con.execute("SELECT * FROM users WHERE id=?", (ctx.form.get("id"),)).fetchone()
    if not u:
        raise NotFound()
    p = db.person(ctx.con, u)
    plan = next((pl for pl in p.plans if str(pl.id) == ctx.form.get("plan")), None)
    if not plan:
        raise NotFound()
    if len(p.plans) < 2:
        raise Redirect(url("/mitarbeitende/bearbeiten", id=u["id"], err="Der einzige Plan kann nicht gelöscht werden"))
    ctx.con.execute("DELETE FROM plan_days WHERE plan_id=?", (plan.id,))
    ctx.con.execute("DELETE FROM plans WHERE id=?", (plan.id,))
    db.log(ctx.con, ctx.user["id"], u["id"], None, "Dienstplan gelöscht",
           f"ab {plan.valid_from.strftime('%d.%m.%Y')}: {plan.text()}", "")
    raise Redirect(url("/mitarbeitende/bearbeiten", id=u["id"], msg="Plan gelöscht"))


# ---------- Feiertage / Schließtage (F19) ----------

def booked_on(con, days):
    """{tag: [namen]} – wer hat an diesen Tagen schon Zeiten eingetragen?"""
    out = {}
    for k in days:
        names = [r["name"] for r in con.execute(
            "SELECT DISTINCT u.name FROM entries e JOIN users u ON u.id=e.user_id WHERE e.day=? AND e.cancelled=0 ORDER BY u.name", (k,))]
        if names:
            out[k] = names
    return out


def booked_warning(con, days):
    hit = booked_on(con, days)
    if not hit:
        return ""
    parts = [f"{date.fromisoformat(k).strftime('%d.%m.')} ({', '.join(n[:3])}{' u. a.' if len(n) > 3 else ''})"
             for k, n in list(hit.items())[:4]]
    more = f" und {len(hit) - 4} weitere Tage" if len(hit) > 4 else ""
    return (" · Achtung: An diesen Tagen sind schon Zeiten eingetragen – dort zählen jetzt die Zeiten und die Gutschrift. "
            "Bitte prüfen: " + "; ".join(parts) + more)


def view_closures(ctx, add=None, err=None, bad=()):
    """add/err/bad: nach einem Eingabefehler die abgeschickten Werte, die Meldung und die falschen Felder."""
    ctx.need("leitung")
    con = ctx.con
    a = add or {}
    mark = lambda k: ' class="bad"' if k in bad else ""
    trs = "".join(
        f'<tr><td>{dstr(date.fromisoformat(r["day"]))}</td><td>{calc.CLOSURES[r["kind"]]}</td><td>{E(r["name"])}</td>'
        f'<td><form class="inline" method="post" action="/feiertage/entfernen"><input type="hidden" name="day" value="{r["day"]}">'
        f'<button class="small">Entfernen</button></form></td></tr>'
        for r in con.execute("SELECT * FROM closures ORDER BY day"))
    opts = "".join(f'<option value="{k}"{" selected" if k == a.get("kind") else ""}>{v}</option>' for k, v in calc.CLOSURES.items())

    land = ctx.q.get("land") or db.get_setting(con, "bundesland")
    try:
        year = int(ctx.q.get("jahr", ctx.today.year))
    except ValueError:
        year = ctx.today.year
    year = min(max(year, calc.MIN_YEAR), calc.MAX_YEAR)
    lands = '<option value="">Bitte wählen</option>' + "".join(
        f'<option value="{k}"{" selected" if k == land else ""}>{v}</option>' for k, v in holidays.STATES.items())
    proposal = ""
    if ctx.q.get("jahr") and land in holidays.STATES:
        have = {r["day"] for r in con.execute("SELECT day FROM closures WHERE day LIKE ?", (f"{year}-%",))}
        found = holidays.holidays(year, land)
        booked = booked_on(con, [d.isoformat() for d, _, _ in found])
        items = []
        for d, name, regional in found:
            k = d.isoformat()
            if k in have:
                items.append(f'<li><span class="grow muted">✓ {dstr(d)} – {name} (schon eingetragen)</span></li>')
                continue
            extra = ""
            if regional:
                extra = ' <span class="muted">(nur in Teilen des Landes – bitte prüfen)</span>'
            elif k in booked:
                extra = (f' <span class="minus">(an diesem Tag haben schon {len(booked[k])} Person(en) Zeiten eingetragen – '
                         'bitte erst prüfen)</span>')
            items.append(f'<li><label class="check grow" style="margin:0"><input type="checkbox" name="t{k}" value="1"'
                         f'{"" if regional or k in booked else " checked"}> {dstr(d)} – {name}{extra}</label></li>')
        proposal = f"""<form method="post" action="/feiertage/uebernehmen" class="card">
<h2>Vorschlag: Feiertage {year} in {holidays.STATES[land]}</h2>
<input type="hidden" name="jahr" value="{year}"><input type="hidden" name="land" value="{land}">
<ul class="blocks">{"".join(items)}</ul>
<p class="muted">Vorschlag ohne Gewähr: einmalige oder nur örtliche Feiertage bitte unten selbst ergänzen.</p>
<button class="primary">Ausgewählte eintragen</button></form>"""
    elif ctx.q.get("jahr"):
        proposal = '<div class="err">Bitte ein Bundesland auswählen</div>'

    body = f"""<h1>Feiertage und Schließtage</h1>
<p class="muted">Diese Tage werden allen automatisch mit dem Tagessoll gutgeschrieben, wenn sie auf einen Arbeitstag fallen.</p>
<form method="get" action="/feiertage" class="card"><h2>Gesetzliche Feiertage vorschlagen</h2><div class="grid">
<label>Jahr <input type="number" name="jahr" min="{calc.MIN_YEAR}" max="{calc.MAX_YEAR}" value="{year}" required></label>
<label>Bundesland <select name="land" required>{lands}</select></label>
<button>Vorschlag anzeigen</button></div></form>{proposal}
<form method="post" action="/feiertage/neu" class="card"><h2>Einzeln hinzufügen (z. B. Schließtage)</h2><div class="grid">
<label>Von <input type="date" name="from" value="{E(a.get("from", ""))}" required{mark("from")}></label>
<label>Bis (bei mehreren Tagen) <input type="date" name="to" value="{E(a.get("to", ""))}"{mark("to")}></label>
<label>Art <select name="kind">{opts}</select></label>
<label>Bezeichnung <input name="name" value="{E(a.get("name", ""))}" required maxlength="80" placeholder="z. B. Sommerferien"{mark("name")}></label></div>
<button class="primary" style="margin-top:.7rem">Hinzufügen</button></form>
<div class="card"><div class="scroll"><table><tr><th>Datum</th><th>Art</th><th>Bezeichnung</th><th></th></tr>{trs}</table></div></div>"""
    return page(ctx, "Feiertage", body, "/feiertage", flash=("err", err) if err else None)


def closure_add(ctx):
    ctx.need("leitung")
    f, con = ctx.form, ctx.con

    def fail(text, *bad):
        con.rollback()
        ctx.q = {}
        return view_closures(ctx, add=f, err=text + " – nichts gespeichert.", bad=bad)

    try:
        a = calc.parse_day(f.get("from", ""))
    except ValueError:
        return fail("Bitte das Datum „Von“ eintragen", "from")
    try:
        b = calc.parse_day(f["to"]) if f.get("to") else a
    except ValueError:
        return fail("Bitte das Datum „Bis“ prüfen", "to")
    if b < a or (b - a).days > 60:
        return fail("„Bis“ muss nach „Von“ liegen (höchstens 60 Tage)", "to")
    name, kind = f.get("name", "").strip()[:80], f.get("kind")
    if kind not in calc.CLOSURES:
        raise NotFound()
    if not name:
        return fail("Bitte eine Bezeichnung eintragen", "name")
    short = lambda k: date.fromisoformat(k).strftime("%d.%m.")
    have = {r["day"]: r["name"] for r in con.execute("SELECT * FROM closures WHERE day BETWEEN ? AND ?", (a.isoformat(), b.isoformat()))}
    new = [d.isoformat() for d in calc.daterange(a, b) if d.isoformat() not in have]
    if not new:       # vorhandene Einträge werden nie stillschweigend überschrieben
        if a == b:
            return fail(f"Am {a.strftime('%d.%m.%Y')} ist schon „{have[a.isoformat()]}“ eingetragen. "
                        "Bitte diesen Eintrag zuerst entfernen", "from")
        return fail("An allen Tagen im Zeitraum ist schon etwas eingetragen", "from", "to")
    for k in new:
        con.execute("INSERT INTO closures VALUES(?,?,?)", (k, kind, name))
        db.log(con, ctx.user["id"], None, k, f"{calc.CLOSURES[kind]} eingetragen", "", name)
    msg = "Gespeichert" if len(new) == 1 else f"{len(new)} Tage eingetragen"
    if have:
        msg += " · schon eingetragen und unverändert: " + ", ".join(short(k) for k in sorted(have))
    raise Redirect(url("/feiertage", msg=msg + booked_warning(con, new)))


def closure_suggest_save(ctx):
    ctx.need("leitung")
    f = ctx.form
    try:
        year, land = int(f.get("jahr", "")), f.get("land", "")
        proposal = holidays.holidays(year, land) if calc.MIN_YEAR <= year <= calc.MAX_YEAR else None
    except ValueError:
        proposal = None
    if proposal is None:
        raise Redirect(url("/feiertage", err="Bitte Jahr und Bundesland prüfen"))
    added = []
    for d, name, _ in proposal:
        k = d.isoformat()
        if f.get("t" + k) and not ctx.con.execute("SELECT 1 FROM closures WHERE day=?", (k,)).fetchone():
            ctx.con.execute("INSERT INTO closures VALUES(?,?,?)", (k, "feiertag", name))
            db.log(ctx.con, ctx.user["id"], None, d, "Feiertag eingetragen", "", name)
            added.append(k)
    db.set_setting(ctx.con, "bundesland", land)
    raise Redirect(url("/feiertage", msg=f"{len(added)} Feiertag(e) eingetragen" + booked_warning(ctx.con, added)))


def closure_remove(ctx):
    ctx.need("leitung")
    r = ctx.con.execute("SELECT * FROM closures WHERE day=?", (ctx.form.get("day"),)).fetchone()
    if r:
        ctx.con.execute("DELETE FROM closures WHERE day=?", (r["day"],))
        db.log(ctx.con, ctx.user["id"], None, r["day"], f"{calc.CLOSURES[r['kind']]} entfernt", r["name"], "")
    raise Redirect(url("/feiertage", msg="Entfernt"))


# ---------- Einstellungen (Pausenregel, Datensicherung, E-Mail) ----------

MAIL_FIELDS = {"on": ("mail_on", ""), "leitung": ("mail_leitung", ""), "time": ("mail_time", "18:00"), "host": ("mail_host", ""),
               "port": ("mail_port", "587"), "security": ("mail_security", "starttls"), "user": ("mail_user", ""),
               "from": ("mail_from", ""), "url": ("mail_url", "")}


def view_settings(ctx, mail=None, err=None, bad=()):
    """mail/err/bad: nach einem Eingabefehler im E-Mail-Formular die abgeschickten Werte, Meldung, falsche Felder."""
    if ctx.user["role"] != "leitung":            # alle anderen sehen hier nur das eigene Passwort
        return page(ctx, "Einstellungen", f'<div class="col slim"><h1>Einstellungen</h1>{password_card()}</div>', "/einstellungen")
    con = ctx.con
    g = lambda k, default="": db.get_setting(con, k, default)
    mv = {name: (mail.get(name, "") if mail is not None else g(key, default)) for name, (key, default) in MAIL_FIELDS.items()}
    mark = lambda k: ' class="bad"' if k in bad else ""
    p45 = g("pause45_from")
    folder = jobs.backup_dir(con)
    backups = jobs.list_backups(folder)
    blist = "".join(f"<li>{d.strftime('%d.%m.%Y')} – {os.path.getsize(path) // 1024} KB</li>" for d, path in backups[:5])
    berr = f'<div class="err">Letzte Sicherung fehlgeschlagen: {E(g("backup_last_error"))}</div>' if g("backup_last_error") else ""
    sec = mv["security"]
    secs = "".join(f'<option value="{k}"{" selected" if k == sec else ""}>{v}</option>' for k, v in
                   (("starttls", "STARTTLS (üblich, Port 587)"), ("ssl", "SSL/TLS (Port 465)"), ("none", "unverschlüsselt (nur intern)")))
    merr = f'<div class="err">Fehler beim letzten Versand: {E(g("mail_last_error"))}</div>' if g("mail_last_error") else ""
    mlast = (f'<p class="muted">Letzter Lauf: {E(g("mail_last_run"))} – {E(g("mail_last_result"))}</p>' if g("mail_last_run") else "")
    body = f"""<div class="col"><h1>Einstellungen</h1>{password_card()}
<form method="post" action="/einstellungen/pause" class="card"><h2>Pausenregel</h2>
<p>Immer gültig: Bei mehr als 6:00 Stunden ohne Unterbrechung von mindestens 30 Minuten werden 30 Minuten abgezogen.</p>
<label class="check"><input type="checkbox" name="on" value="1" {"checked" if p45 else ""}> Zusätzlich: bei mehr als 9:00 Stunden 45 Minuten Pause</label>
<label style="max-width:16rem">Gilt ab <input type="date" name="from" value="{E(p45) or ctx.today.isoformat()}"></label>
<p class="muted">Die Regel gilt erst ab dem eingetragenen Tag – frühere Tage und Salden bleiben, wie sie sind.
Wurden schon 30 Minuten Pause gemacht, werden nur die fehlenden 15 Minuten abgezogen.</p>
<button class="primary">Speichern</button></form>

<div class="card"><h2>Datensicherung</h2>{berr}
<p>Die App sichert jeden Tag automatisch alle Daten. Aufbewahrt werden die letzten {jobs.DAILY_KEEP} Tage und danach
eine Sicherung pro Monat für {jobs.MONTHLY_KEEP // 12} Jahre.</p>
<p>Ordner: <b>{E(folder)}</b> · {len(backups)} Sicherung(en)</p><ul>{blist}</ul>
<form method="post" action="/einstellungen/sicherung">
<label>Anderer Ordner (z. B. USB-Laufwerk oder Netzlaufwerk; leer = Standardordner)
<input name="dir" value="{E(g("backup_dir"))}" placeholder="E:\\Kita-Sicherung"></label>
<div class="row"><button class="primary">Ordner speichern</button>
<button formaction="/einstellungen/sichern">Jetzt sichern</button></div></form></div>

<form method="post" action="/einstellungen/mail" class="card" id="mail" novalidate><h2>Erinnerung per E-Mail</h2>{merr}{mlast}
<p class="muted">Wer bis zur eingestellten Uhrzeit für einen Arbeitstag nichts eingetragen hat, bekommt montags bis freitags
eine E-Mail – wenn bei der Person eine E-Mail-Adresse hinterlegt ist (Seite „Mitarbeitende“).</p>
<label class="check"><input type="checkbox" name="on" value="1" {"checked" if mv["on"] == "1" else ""}> Erinnerungen verschicken</label>
<label class="check"><input type="checkbox" name="leitung" value="1" {"checked" if mv["leitung"] == "1" else ""}> Leitung bekommt eine Übersicht, bei wem Tage offen sind</label>
<div class="grid">
<label>Uhrzeit (24 Stunden, 00:00 bis 23:59) {time_input("time", mv["time"], extra=mark("time"))}</label>
<label>Postausgangsserver (SMTP) <input name="host" value="{E(mv["host"])}" placeholder="smtp.beispiel.de"{mark("host")}></label>
<label>Port <input name="port" inputmode="numeric" value="{E(mv["port"])}"{mark("port")}></label>
<label>Verschlüsselung <select name="security">{secs}</select></label>
<label>Benutzername <input name="user" value="{E(mv["user"])}" autocomplete="off"></label>
<label>Passwort {"(gespeichert – leer = bleibt)" if g("mail_password") else ""} <input type="password" name="password" autocomplete="new-password"></label>
<label>Absender-Adresse <input name="from" value="{E(mv["from"])}" placeholder="kita@beispiel.de"{mark("from")}></label>
<label>Adresse der App (für den Link in der E-Mail) <input name="url" value="{E(mv["url"])}" placeholder="https://kita-pc:8080"{mark("url")}></label></div>
<div class="row" style="margin-top:.7rem"><button class="primary">Speichern</button>
<button formaction="/einstellungen/mailtest">Speichern und Test-E-Mail an mich</button>
<button formaction="/einstellungen/mailjetzt">Speichern und Erinnerungen jetzt verschicken</button></div></form>

<form method="post" action="/einstellungen/hinweis" class="card"><h2>Anmeldeseite</h2>
<label class="check"><input type="checkbox" name="demo" value="1" {"checked" if g("demo") == "1" else ""}> Hinweis auf die Beispielkonten und ihr Passwort anzeigen (nur zum Ausprobieren)</label>
<p class="muted">Schaltet sich von selbst aus, sobald jemand ein Passwort ändert.</p>
<button class="primary">Speichern</button></form>"""
    flash = ("err", err + " – bitte das markierte Feld prüfen. Die E-Mail-Einstellungen wurden noch nicht gespeichert.") if err else None
    return page(ctx, "Einstellungen", body + "</div>", "/einstellungen", flash=flash)


def settings_pause(ctx):
    ctx.need("leitung")
    new = ""
    if ctx.form.get("on"):
        try:
            new = date.fromisoformat(ctx.form.get("from", "")).isoformat()
        except ValueError:
            raise Redirect(url("/einstellungen", err="Bitte das Datum „Gilt ab“ eintragen"))
    old = db.get_setting(ctx.con, "pause45_from")
    if old != new:
        db.set_setting(ctx.con, "pause45_from", new)
        text = lambda v: f"45 Minuten bei mehr als 9:00 Stunden, ab {date.fromisoformat(v).strftime('%d.%m.%Y')}" if v else "nur 30-Minuten-Regel"
        db.log(ctx.con, ctx.user["id"], None, None, "Pausenregel geändert", text(old), text(new))
    raise Redirect(url("/einstellungen", msg="Gespeichert"))


def settings_hint(ctx):
    ctx.need("leitung")
    db.set_setting(ctx.con, "demo", "1" if ctx.form.get("demo") else "0")
    raise Redirect(url("/einstellungen", msg="Gespeichert"))


def settings_backup(ctx):
    ctx.need("leitung")
    folder = ctx.form.get("dir", "").strip()
    if folder:
        ctx.con.rollback()      # Schreibsperre freigeben: die Prüfung kann dauern, andere sollen weiter speichern können
        try:
            if not os.path.isabs(folder):
                raise OSError("Bitte den vollständigen Pfad angeben")
            os.makedirs(folder, exist_ok=True)
            probe = os.path.join(folder, "schreibtest.tmp")
            with open(probe, "w") as fh:
                fh.write("ok")
            os.remove(probe)
        except OSError as ex:
            raise Redirect(url("/einstellungen", err=f"In diesen Ordner kann nicht geschrieben werden: {ex}"))
        ctx.con.execute("BEGIN IMMEDIATE")
    old = db.get_setting(ctx.con, "backup_dir")
    if old != folder:
        db.set_setting(ctx.con, "backup_dir", folder)
        db.log(ctx.con, ctx.user["id"], None, None, "Sicherungsordner geändert", old or "Standard", folder or "Standard")


def settings_backup_save(ctx):
    settings_backup(ctx)
    raise Redirect(url("/einstellungen", msg="Gespeichert"))


def settings_backup_now(ctx):
    settings_backup(ctx)
    ctx.con.commit()
    try:
        path = jobs.backup_now()
    except Exception as ex:
        raise Redirect(url("/einstellungen", err=f"Die Sicherung hat nicht geklappt: {ex}"))
    db.set_setting(ctx.con, "backup_last_error", "")
    raise Redirect(url("/einstellungen", msg=f"Gesichert nach {path}"))


def settings_mail(ctx):
    ctx.need("leitung")
    f, con = ctx.form, ctx.con
    on = "1" if f.get("on") else "0"
    try:
        minutes = calc.parse_clock(f.get("time") or "18:00")
        if minutes >= 24 * 60:
            raise ValueError()
    except ValueError:
        raise FormError("Bitte eine Uhrzeit von 00:00 bis 23:59 eintragen", "time")
    when = clock(minutes)
    try:
        port = int(f.get("port") or 587)
        if not 1 <= port <= 65535:
            raise ValueError()
    except ValueError:
        raise FormError("Bitte den Port prüfen (1 bis 65535, üblich: 587)", "port")
    host, user = f.get("host", "").strip()[:200], f.get("user", "").strip()[:200]
    security, sender, link = f.get("security"), f.get("from", "").strip(), f.get("url", "").strip()[:200]
    if security not in ("starttls", "ssl", "none"):
        raise NotFound()
    if sender and not EMAIL.fullmatch(sender):
        raise FormError("Bitte die Absender-Adresse prüfen", "from")
    if link and not re.fullmatch(r"https?://[^\s<>\"']+", link):
        raise FormError("Die Adresse der App muss mit http:// oder https:// beginnen", "url")
    if on == "1" and not host:
        raise FormError("Für den Versand wird der Postausgangsserver gebraucht", "host")
    if on == "1" and not sender:
        raise FormError("Für den Versand wird die Absender-Adresse gebraucht", "from")
    values = dict(mail_on=on, mail_time=when, mail_host=host, mail_port=port, mail_security=security,
                  mail_user=user, mail_from=sender, mail_url=link, mail_leitung="1" if f.get("leitung") else "0")
    changed = [k for k, v in values.items() if db.get_setting(con, k) != str(v)]
    for k, v in values.items():
        db.set_setting(con, k, v)
    if f.get("password"):
        db.set_setting(con, "mail_password", f["password"])
        changed.append("mail_password")
    if changed:
        db.log(con, ctx.user["id"], None, None, "E-Mail-Einstellungen geändert", "",
               f"Erinnerungen {'an' if on == '1' else 'aus'}, {when} Uhr, Server {host or '–'}")


def mail_form_error(ctx):
    """E-Mail-Einstellungen speichern. Bei einem Eingabefehler: die Seite mit den getippten Werten (sonst None)."""
    try:
        settings_mail(ctx)
    except FormError as ex:
        ctx.con.rollback()
        ctx.q = {}
        return view_settings(ctx, mail=ctx.form, err=ex.text, bad=ex.fields)
    return None


def settings_mail_save(ctx):
    again = mail_form_error(ctx)
    if again:
        return again
    raise Redirect(url("/einstellungen", msg="Gespeichert"))


def settings_mail_test(ctx):
    again = mail_form_error(ctx)
    if again:
        return again
    ctx.con.commit()
    if not ctx.user["email"]:
        raise Redirect(url("/einstellungen", err="Bitte zuerst unter „Mitarbeitende“ die eigene E-Mail-Adresse eintragen"))
    try:
        jobs.send_mail(jobs.mail_config(ctx.con), ctx.user["email"], "Zeiterfassung: Test-E-Mail",
                       "Diese Test-E-Mail zeigt: Der Versand aus der Zeiterfassung funktioniert.")
    except Exception as ex:
        raise Redirect(url("/einstellungen", err=f"Die Test-E-Mail konnte nicht verschickt werden: {str(ex)[:300]}"))
    raise Redirect(url("/einstellungen", msg=f"Test-E-Mail an {ctx.user['email']} verschickt"))


def settings_mail_now(ctx):
    again = mail_form_error(ctx)
    if again:
        return again
    ctx.con.commit()
    try:
        sent, errors = jobs.send_reminders(ctx.today)
    except Exception as ex:
        raise Redirect(url("/einstellungen", err=f"Der Versand hat nicht geklappt: {str(ex)[:300]}"))
    if errors:
        raise Redirect(url("/einstellungen", err=f"{sent} verschickt, {len(errors)} fehlgeschlagen: {'; '.join(errors)[:300]}"))
    raise Redirect(url("/einstellungen", msg=f"{sent} Erinnerung(en) verschickt"))


ROUTES = {
    ("GET", "/"): home, ("GET", "/login"): login_form, ("POST", "/login"): login, ("POST", "/logout"): logout,
    ("POST", "/darstellung"): theme_set,
    ("GET", "/passwort"): password_form, ("POST", "/passwort"): password_save,
    ("GET", "/tag"): view_day, ("GET", "/woche"): view_week, ("GET", "/monat"): view_month,
    ("POST", "/eintrag/speichern"): entry_save, ("POST", "/eintrag/neu"): entry_new, ("POST", "/eintrag/aendern"): entry_edit, ("POST", "/eintrag/storno"): entry_cancel,
    ("POST", "/abwesenheit/setzen"): absence_set, ("POST", "/abwesenheit/tag"): absence_day, ("POST", "/abwesenheit/storno"): absence_cancel,
    ("GET", "/leitung"): view_overview, ("GET", "/protokoll"): view_audit, ("GET", "/export"): view_export,
    ("GET", "/export/zeiten.csv"): export_entries, ("GET", "/export/salden.csv"): export_balances,
    ("GET", "/mitarbeitende"): view_people, ("GET", "/mitarbeitende/bearbeiten"): view_person_form,
    ("POST", "/mitarbeitende/speichern"): person_save, ("POST", "/mitarbeitende/plan-loeschen"): plan_delete,
    ("GET", "/feiertage"): view_closures, ("POST", "/feiertage/neu"): closure_add,
    ("POST", "/feiertage/uebernehmen"): closure_suggest_save, ("POST", "/feiertage/entfernen"): closure_remove,
    ("GET", "/einstellungen"): view_settings, ("POST", "/einstellungen/pause"): settings_pause,
    ("POST", "/einstellungen/sicherung"): settings_backup_save, ("POST", "/einstellungen/sichern"): settings_backup_now,
    ("POST", "/einstellungen/mail"): settings_mail_save, ("POST", "/einstellungen/mailtest"): settings_mail_test,
    ("POST", "/einstellungen/mailjetzt"): settings_mail_now, ("POST", "/einstellungen/hinweis"): settings_hint,
}
PUBLIC = {"/login", "/darstellung"}
TRAEGER_POST = {"/logout", "/passwort", "/darstellung"}   # Träger: sonst nur lesend (F03)


class Handler(BaseHTTPRequestHandler):
    server_version = "KitaZeit/0.2"
    timeout = 30

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def log_message(self, *args):
        pass

    def send(self, status, body, ctype="text/html; charset=utf-8", headers=()):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, location, cookie=None):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def dispatch(self, method):
        try:
            parts = urlsplit(self.path)
        except ValueError:
            return self.send(400, b"Ungueltige Anfrage")
        path = parts.path
        if method == "GET" and path == "/static/style.css":
            with open(os.path.join(STATIC, "style.css"), "rb") as fh:
                return self.send(200, fh.read(), "text/css; charset=utf-8")
        q = {k: v[-1] for k, v in parse_qs(parts.query).items()}
        form = {}
        if method == "POST":
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if not 0 <= n <= 100_000:
                self.close_connection = True
                return self.send(400, b"Ungueltige Anfrage")
            raw = self.rfile.read(n)        # erst vollständig lesen, dann antworten (sonst bricht die Verbindung ab)
            origin = self.headers.get("Origin")
            if origin:
                try:
                    foreign = urlsplit(origin).netloc != self.headers.get("Host")
                except ValueError:
                    foreign = True
                if foreign:
                    return self.send(403, b"Kein Zugriff")
            form = {k: v[-1] for k, v in parse_qs(raw.decode("utf-8", "replace"), keep_blank_values=True).items()}
        con = db.connect()
        ctx = Ctx(con, q, form, date.today())
        ctx.ip = self.client_address[0]
        ctx.here = self.path
        theme = re.search(r"(?:^|;\s*)theme=(hell|dunkel)(?:;|$)", self.headers.get("Cookie", ""))
        if theme:
            ctx.theme = theme.group(1)
        try:
            sid = re.search(r"(?:^|;\s*)sid=([A-Za-z0-9_-]+)", self.headers.get("Cookie", ""))
            if sid:
                ctx.token = db.token_hash(sid.group(1))
                ctx.user = db.session_user(con, ctx.token)
            route = ROUTES.get((method, path))
            if not route:
                raise NotFound()
            if not ctx.user and path not in PUBLIC:
                raise Redirect("/login")
            if method == "POST" and ctx.user and ctx.user["role"] == "traeger" and path not in TRAEGER_POST:
                raise Forbidden()
            if method == "POST":
                con.execute("BEGIN IMMEDIATE")   # Prüfen und Speichern am Stück: keine doppelten Einträge durch gleichzeitige Anfragen
            try:
                result = route(ctx)
            except Redirect as r:
                result = r
            con.commit()        # schlägt das Speichern fehl, greift unten die Fehlerseite (nicht erst nach der Antwort)
            if isinstance(result, Redirect):
                return self.redirect(sign_location(result.location), result.cookie)
            if isinstance(result, tuple):
                _, name, data = result
                return self.send(200, data, "text/csv; charset=utf-8",
                                 [("Content-Disposition", f'attachment; filename="{name}"')])
            self.send(200, result.encode("utf-8"))
        except Redirect as r:       # nur noch Weiterleitungen vor dem Aufruf der Seite (z. B. zur Anmeldung)
            con.rollback()
            self.redirect(sign_location(r.location), r.cookie)
        except Forbidden:
            con.rollback()
            ctx.q = {}
            self.send(403, page(ctx, "Kein Zugriff", '<div class="card"><h1>Kein Zugriff</h1>'
                      '<p>Diese Seite dürfen Sie nicht aufrufen.</p><a class="btn" href="/">Zur Startseite</a></div>').encode("utf-8"))
        except NotFound:
            con.rollback()
            ctx.q = {}
            self.send(404, page(ctx, "Nicht gefunden", '<div class="card"><h1>Seite nicht gefunden</h1>'
                      '<a class="btn" href="/">Zur Startseite</a></div>').encode("utf-8"))
        except Exception as ex:
            if isinstance(ex, OSError):     # Verbindung abgebrochen: nichts mehr zu senden
                raise
            con.rollback()
            log_error(method, path)
            ctx.q = {}
            self.send(500, page(ctx, "Fehler", '<div class="card"><h1>Da ist etwas schiefgegangen</h1>'
                      '<p>Die Eingabe wurde nicht gespeichert. Bitte noch einmal versuchen. Wenn es wieder passiert, '
                      'bitte der Leitung Bescheid geben (Datei fehler.log).</p><a class="btn" href="/">Zur Startseite</a></div>').encode("utf-8"))
        finally:
            con.close()


def log_error(method, path):
    """Unerwartete Fehler mit Zeitpunkt in fehler.log neben der Datenbank festhalten (ohne Formularinhalte)."""
    text = f"--- {datetime.now():%Y-%m-%d %H:%M:%S} {method} {path}\n{traceback.format_exc()}\n"
    sys.stderr.write(text)
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(db.DB_PATH)), "fehler.log"), "a", encoding="utf-8") as fh:
            fh.write(text)
    except OSError:
        pass


# ---------- Server, HTTPS ----------

class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"   # unter Windows könnte sonst ein zweiter Start denselben Port belegen
    tls = None

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):    # Windows: auch 127.0.0.1 und 0.0.0.0 nicht doppelt auf einem Port
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def finish_request(self, request, client_address):
        """Läuft im eigenen Thread je Verbindung – hier (nicht beim Annehmen) wird verschlüsselt."""
        if not self.tls:
            return super().finish_request(request, client_address)
        request.settimeout(30)
        first = request.recv(1, socket.MSG_PEEK)
        if first and first != b"\x16":           # kein TLS: jemand hat http:// statt https:// eingegeben
            head = request.recv(8192)
            host = re.search(rb"\r\nHost:[ \t]*([A-Za-z0-9.\-]+(?::[0-9]{1,5})?)[ \t]*\r\n", head, re.I)
            path = re.match(rb"GET (/[A-Za-z0-9/_.\-]*) HTTP/", head)
            if host:
                target = b"https://" + host.group(1) + (path.group(1) if path else b"/")
                request.sendall(b"HTTP/1.0 301 Moved Permanently\r\nLocation: " + target +
                                b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            else:
                text = "Bitte die Adresse mit https:// beginnen.".encode("utf-8")
                request.sendall(b"HTTP/1.0 400 Bad Request\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: "
                                + str(len(text)).encode() + b"\r\nConnection: close\r\n\r\n" + text)
            return
        secure = self.tls.wrap_socket(request, server_side=True)
        try:
            super().finish_request(secure, client_address)
        finally:
            try:
                secure.close()
            except OSError:
                pass

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], OSError):   # abgebrochene Verbindungen, TLS-Fehler: kein Aufsehen
            return
        super().handle_error(request, client_address)


def make_server(host, port, cert=None, key=None):
    global SECURE
    tls = None
    if cert:                    # zuerst das Zertifikat laden: Fehler dabei sollen keinen Port belegen
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(cert, key)
    srv = Server((host, port), Handler)
    srv.tls = tls
    SECURE = bool(cert)
    return srv


def local_addresses():
    try:
        return [ip for ip in socket.gethostbyname_ex(socket.gethostname())[2] if not ip.startswith("127.")]
    except OSError:
        return []


def make_cert(cert, key):
    """Selbst ausgestelltes Zertifikat für diesen PC erzeugen (braucht das kostenlose Programm OpenSSL)."""
    exe = shutil.which("openssl") or next((p for p in (
        r"C:\Program Files\Git\usr\bin\openssl.exe", r"C:\Program Files\Git\mingw64\bin\openssl.exe",
        r"C:\Program Files\OpenSSL-Win64\bin\openssl.exe") if os.path.exists(p)), None)
    if not exe:
        raise SystemExit("Für HTTPS wird ein Zertifikat gebraucht, aber das Programm 'openssl' wurde nicht gefunden.\n"
                         "Entweder OpenSSL installieren oder ein vorhandenes Zertifikat angeben: --cert datei.pem --key datei.pem")
    host = socket.gethostname()
    san = ",".join([f"DNS:{n}" for n in dict.fromkeys(["localhost", host])]
                   + [f"IP:{ip}" for ip in dict.fromkeys(["127.0.0.1"] + local_addresses())])
    run = subprocess.run([exe, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert,
                          "-days", "825", "-subj", f"/CN={host}", "-addext", f"subjectAltName={san}"],
                         capture_output=True, text=True)
    if run.returncode != 0 or not os.path.exists(cert):
        raise SystemExit("Das Zertifikat konnte nicht erzeugt werden:\n" + run.stderr[-800:])
    print(f"Zertifikat erzeugt: {cert} (gültig für {san})")


def main():
    ap = argparse.ArgumentParser(description="Kita Arbeitszeiterfassung")
    ap.add_argument("--host", default="127.0.0.1", help="0.0.0.0 = im Kita-Netz erreichbar")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--https", action="store_true", help="verschlüsselt (erzeugt bei Bedarf cert.pem/key.pem)")
    ap.add_argument("--cert", help="eigenes Zertifikat (PEM)")
    ap.add_argument("--key", help="Schlüssel zum Zertifikat (PEM)")
    ap.add_argument("--no-jobs", action="store_true", help="keine automatische Sicherung/Erinnerung")
    ap.add_argument("--leer", action="store_true",
                    help="neue Datenbank ohne Beispieldaten anlegen (für den echten Einsatz; erstes Konto: leitung)")
    args = ap.parse_args()
    if args.leer and db.has_users():
        raise SystemExit(f"--leer legt eine neue, leere Datenbank an – in {db.DB_PATH} stehen aber schon Daten.\n"
                         "Bitte diese Datei zuerst umbenennen oder verschieben (nicht löschen) und dann noch einmal starten.")
    cert, key = args.cert, args.key
    if bool(cert) != bool(key):
        raise SystemExit("--cert und --key gehören zusammen")
    if args.https and not cert:
        cert, key = os.path.join(HERE, "cert.pem"), os.path.join(HERE, "key.pem")
        if not (os.path.exists(cert) and os.path.exists(key)):
            make_cert(cert, key)
    try:
        srv = make_server(args.host, args.port, cert, key)
    except ssl.SSLError as ex:
        raise SystemExit(f"Das Zertifikat konnte nicht geladen werden ({cert}, {key}): {ex}")
    except OSError as ex:
        if getattr(ex, "winerror", None) in (10048, 10013) or ex.errno in (errno.EADDRINUSE, errno.EACCES):
            raise SystemExit(f"Port {args.port} ist belegt. Läuft die App schon in einem anderen Fenster? Dann bitte dieses "
                             f"benutzen oder zuerst schließen. Sonst einen anderen Port wählen, z. B. --port {args.port + 1}")
        raise SystemExit(f"Die App konnte nicht gestartet werden: {ex}")
    first_pw = db.init(demo=not args.leer)
    if first_pw:
        print("Leere Datenbank angelegt (ohne Beispieldaten).\n"
              f"  Erstes Konto:  Benutzer  leitung   Passwort  {first_pw}\n"
              "  Bitte gleich anmelden, unter \"Einstellungen\" das Passwort ändern und unter \"Mitarbeitende\" die eigenen Angaben eintragen.\n"
              "  Dieses Passwort wird nur jetzt angezeigt.", flush=True)
    if not args.no_jobs:
        jobs.start()
    scheme = "https" if cert else "http"
    print(f"Kita Zeiterfassung läuft: {scheme}://localhost:{args.port}  (Beenden mit Strg+C)")
    if args.host not in ("127.0.0.1", "localhost"):
        for ip in local_addresses():
            print(f"  im Netz: {scheme}://{ip}:{args.port}")
        if not cert:
            print("  Hinweis: ohne --https werden Passwörter im Netz unverschlüsselt übertragen.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("Beendet.")


if __name__ == "__main__":
    main()
