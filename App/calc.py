"""Rechenregeln der Arbeitszeiterfassung. Alles in ganzen Minuten (NF07)."""
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from fractions import Fraction

ABSENCES = {"urlaub": "Urlaub", "krank": "Krankheit", "entlastung": "Entlastungstag"}
CLOSURES = {"feiertag": "Feiertag", "schliesstag": "Schließtag"}
WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
WD_SHORT = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
          "September", "Oktober", "November", "Dezember"]

PAUSE_AFTER = 6 * 60   # mehr als 6:00 Stunden ...
PAUSE_LEN = 30         # ... -> 30 Minuten Pause
LONG_AFTER = 9 * 60    # optional: mehr als 9:00 Stunden ...
LONG_LEN = 45          # ... -> 45 Minuten Pause
MIN_GAP = 15           # kürzere Unterbrechungen zählen nicht als Pause
WARN_BALANCE = 40 * 60  # F27
MIN_YEAR, MAX_YEAR = 2000, 2100   # nur in diesem Zeitraum wird gerechnet und eingetragen


def fmt(minutes, sign=False):
    """Minuten -> 'H:MM' (F24). Mit sign=True: '+1:30' / '−1:30'."""
    m = abs(int(minutes))
    s = f"{m // 60}:{m % 60:02d}"
    if minutes < 0:
        return "−" + s
    return "+" + s if sign and m else s


def parse_hm(text, max_minutes=None):
    """'8:00', '8.30', '8' -> Minuten. ValueError bei ungültiger Eingabe."""
    m = re.fullmatch(r"\s*(\d{1,3})(?:[:.](\d{2}))?\s*", text or "")
    if not m:
        raise ValueError("Bitte eine Zeit im Format Stunden:Minuten eingeben, z. B. 8:00")
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if mi > 59:
        raise ValueError("Minuten müssen zwischen 00 und 59 liegen")
    total = h * 60 + mi
    if max_minutes is not None and total > max_minutes:
        raise ValueError("Die Zeit ist zu groß")
    return total


def parse_clock(text):
    return parse_hm(text, 24 * 60)


def parse_signed(text):
    t = (text or "").strip().replace("−", "-")
    neg = t.startswith("-")
    v = parse_hm(t.lstrip("+-"))
    return -v if neg else v


def pauses_from_text(text):
    """'720-750,900-915' (so steht es in der Datenbank) -> [(720, 750), (900, 915)]."""
    out = []
    for part in (text or "").split(","):
        if "-" in part:
            a, b = part.split("-", 1)
            out.append((int(a), int(b)))
    return sorted(out)


def pauses_to_text(pauses):
    return ",".join(f"{a}-{b}" for a, b in sorted(pauses))


def segments(start, end, pauses):
    """Arbeitsabschnitte eines Eintrags: Beginn bis Ende ohne die eingetragenen Pausen."""
    out, cur = [], start
    for a, b in sorted(pauses):
        a, b = max(a, start), min(b, end)
        if b <= a:
            continue
        if a > cur:
            out.append((cur, a))
        cur = max(cur, b)
    if end > cur:
        out.append((cur, end))
    return out


def check_pauses(start, end, pauses):
    """Pausen müssen zwischen Beginn und Ende liegen und dürfen sich nicht überschneiden.
    Gibt (Fehlermeldung, Nummer der Pause ab 1) zurück oder (None, None)."""
    last = None
    for i, (a, b) in sorted(enumerate(pauses, 1), key=lambda x: x[1]):
        if b <= a:
            return "Bei einer Pause liegt das Ende vor dem Beginn", i
        if a < start or b > end:
            return f"Die Pause {fmt(a)}–{fmt(b)} liegt nicht zwischen Beginn und Ende", i
        if last and a < last[1]:
            return f"Die Pausen {fmt(last[0])}–{fmt(last[1])} und {fmt(a)}–{fmt(b)} überschneiden sich", i
        last = (a, b)
    return None, None


def check_block(start, end, others):
    """F14. others = [(start, end), ...] am selben Tag. Gibt Fehlermeldung oder None zurück."""
    if end <= start:
        return "Ende liegt vor Beginn"
    for s, e in others:
        if start < e and end > s:
            return f"Überschneidung mit {fmt(s)}–{fmt(e)}"
    return None


def pause_deduction(blocks, long_rule=False):
    """F15–F17. blocks = [(start, end), ...] -> abzuziehende Pause in Minuten.

    long_rule (Einstellung der Leitung, Rückfrage R04): bei mehr als 9:00 Stunden 45 Minuten.
    Als Pause zählt wie bei F17 nur, wenn eine Unterbrechung von mindestens 30 Minuten dabei ist;
    für die 45 Minuten werden dann alle Unterbrechungen ab 15 Minuten zusammengezählt.
    """
    blocks = sorted(blocks)
    gross = sum(e - s for s, e in blocks)
    if gross <= PAUSE_AFTER:
        return 0
    long_rule = long_rule and gross > LONG_AFTER
    gaps = [s2 - e1 for (_, e1), (s2, _) in zip(blocks, blocks[1:])]
    if not any(g >= PAUSE_LEN for g in gaps):
        return LONG_LEN if long_rule else PAUSE_LEN
    if long_rule and sum(g for g in gaps if g >= MIN_GAP) < LONG_LEN:
        return LONG_LEN - PAUSE_LEN
    return 0


def daily_target(base, vz, workdays):
    """F07: Tagessoll = (Grundarbeitszeit + Verfügungszeit) / Arbeitstage."""
    return (base + vz) // workdays if workdays else 0


@dataclass
class Plan:
    """Dienstplan einer Person, gültig ab einem Stichtag bis zum nächsten Plan."""
    valid_from: date = date(2000, 1, 1)
    base: int = 0                 # Grundarbeitszeit pro Woche
    vz: int = 0                   # Verfügungszeit pro Woche
    schedule: dict = field(default_factory=dict)  # Wochentag 0..6 -> (von, bis)
    id: int = None

    @property
    def target(self):
        """Tagessoll (abgerundet auf ganze Minuten, siehe target_for)."""
        return daily_target(self.base, self.vz, len(self.schedule))

    @property
    def exact(self):
        """Geht das Wochensoll ohne Rest auf die Arbeitstage auf?"""
        return not self.schedule or (self.base + self.vz) % len(self.schedule) == 0

    def target_for(self, weekday):
        """Tagessoll eines Wochentags. Geht die Teilung nicht auf, bekommen die ersten Arbeitstage der
        Woche je eine Minute mehr – so ergibt die Woche immer genau Grundarbeitszeit + Verfügungszeit."""
        if weekday not in self.schedule:
            return 0
        q, r = divmod(self.base + self.vz, len(self.schedule))
        return q + (1 if sorted(self.schedule).index(weekday) < r else 0)

    def target_text(self):
        return fmt(self.target) if self.exact else f"{fmt(self.target)}–{fmt(self.target + 1)}"

    def same(self, base, vz, schedule):
        return (self.base, self.vz, self.schedule) == (base, vz, schedule)

    def text(self):
        days = ", ".join(f"{WD_SHORT[w]} {fmt(s)}–{fmt(e)}" for w, (s, e) in sorted(self.schedule.items()))
        return f"Grund {fmt(self.base)}, VZ {fmt(self.vz)}; {days or 'kein Arbeitstag'}"


NO_PLAN = Plan()


@dataclass
class Person:
    plans: list = field(default_factory=list)     # nach valid_from aufsteigend
    start_date: date = date(2000, 1, 1)
    start_balance: int = 0
    long_pause_from: date = None                  # 45-Minuten-Regel gilt ab diesem Tag (None = aus)
    end_date: date = None                         # letzter Tag der Erfassung (Austritt), None = läuft weiter

    def plan(self, d):
        """Der am Tag d gültige Plan (vor dem ersten Stichtag gilt der erste Plan)."""
        cur = self.plans[0] if self.plans else NO_PLAN
        for pl in self.plans:
            if pl.valid_from > d:
                break
            cur = pl
        return cur

    def in_period(self, d):
        return d >= self.start_date and (self.end_date is None or d <= self.end_date)

    def is_workday(self, d):
        return self.in_period(d) and d.weekday() in self.plan(d).schedule

    def vz_target(self, days):
        """Verfügungszeit-Soll für einen Zeitraum (anteilig je Arbeitstag, am Ende einmal gerundet)."""
        total = sum((Fraction(self.plan(d).vz, len(self.plan(d).schedule)) for d in days if self.is_workday(d)), Fraction(0))
        return int(total + Fraction(1, 2))


@dataclass
class Day:
    date: date
    workday: bool = False
    soll: int = 0
    work: int = 0          # Arbeitszeit: Beginn bis Ende ohne die eingetragenen Pausen
    breaks: int = 0        # eingetragene Pausen
    pause: int = 0         # zusätzlich abgezogene gesetzliche Pause (F15–F17), wenn zu wenig Pause eingetragen ist
    credit: int = 0
    reason: str = ""      # Grund der Gutschrift / Abwesenheit
    blocks: list = field(default_factory=list)   # [(beginn, ende, [(pause_von, pause_bis), ...]), ...]
    open: bool = False     # Arbeitstag ohne jeden Eintrag

    @property
    def ist(self):
        return self.work - self.pause + self.credit

    @property
    def diff(self):
        return self.ist - self.soll


def compute_day(p, d, blocks, absence=None, closure=None):
    """blocks = [(beginn, ende[, pausen]), ...] (nur aktive; pausen = [(von, bis), ...]). absence/closure = Art oder None."""
    blocks = sorted((b[0], b[1], list(b[2]) if len(b) > 2 and isinstance(b[2], (list, tuple)) else []) for b in blocks)
    day = Day(date=d, blocks=blocks)
    plan = p.plan(d)
    day.workday = p.is_workday(d)
    if day.workday:
        day.soll = plan.target_for(d.weekday())
    counted = blocks if p.in_period(d) else []     # vor Beginn / nach Ende der Erfassung zählt nichts (nur Anzeige)
    parts = []
    for s, e, ps in counted:
        seg = segments(s, e, ps)
        parts += seg
        day.work += sum(b - a for a, b in seg)
        day.breaks += (e - s) - sum(b - a for a, b in seg)
    long_rule = p.long_pause_from is not None and d >= p.long_pause_from
    day.pause = pause_deduction(parts, long_rule)    # eingetragene Pausen zählen als Lücken (F17)
    if closure:
        day.reason = CLOSURES[closure]
    if absence:
        day.reason = ABSENCES[absence]
    if day.workday and (absence or closure):
        day.credit = day.soll          # F18 / F19
    day.open = day.workday and not blocks and not absence and not closure
    return day


def total(days):
    keys = ("soll", "work", "breaks", "pause", "credit", "ist", "diff")
    return {k: sum(getattr(d, k) for d in days) for k in keys}


def daterange(a, b):
    while a <= b:
        yield a
        a += timedelta(days=1)


def monday(d):
    return d - timedelta(days=d.weekday())


def parse_day(text):
    """'2026-12-10' -> date; ValueError bei ungültigem Datum oder außerhalb von MIN_YEAR..MAX_YEAR."""
    d = date.fromisoformat(text or "")
    if not MIN_YEAR <= d.year <= MAX_YEAR:
        raise ValueError("Datum außerhalb des erlaubten Zeitraums")
    return d


def month_bounds(y, m):
    first = date(y, m, 1)
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return first, nxt - timedelta(days=1)
