"""Gesetzliche Feiertage der deutschen Bundesländer (als Vorschlag für die Leitung)."""
from datetime import date, timedelta

STATES = {
    "BW": "Baden-Württemberg", "BY": "Bayern", "BE": "Berlin", "BB": "Brandenburg", "HB": "Bremen",
    "HH": "Hamburg", "HE": "Hessen", "MV": "Mecklenburg-Vorpommern", "NI": "Niedersachsen",
    "NW": "Nordrhein-Westfalen", "RP": "Rheinland-Pfalz", "SL": "Saarland", "SN": "Sachsen",
    "ST": "Sachsen-Anhalt", "SH": "Schleswig-Holstein", "TH": "Thüringen",
}


def easter(year):
    """Ostersonntag (gregorianischer Kalender, Verfahren nach Butcher/Meeus)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def holidays(year, state):
    """[(datum, name, regional)] – regional = gilt nur in Teilen des Landes (nicht vorausgewählt)."""
    if state not in STATES:
        raise ValueError("Unbekanntes Bundesland")
    es = easter(year)
    out = []

    def add(d, name, states=None, regional=()):
        if states is None or state in states:
            out.append((d, name, False))
        elif state in regional:
            out.append((d, name, True))

    add(date(year, 1, 1), "Neujahr")
    add(date(year, 1, 6), "Heilige Drei Könige", ("BW", "BY", "ST"))
    add(date(year, 3, 8), "Internationaler Frauentag", ("BE", "MV") if year >= 2023 else ("BE",) if year >= 2019 else ())
    add(es - timedelta(days=2), "Karfreitag")
    add(es, "Ostersonntag", ("BB",))
    add(es + timedelta(days=1), "Ostermontag")
    add(date(year, 5, 1), "Tag der Arbeit")
    if year in (2020, 2025):
        add(date(year, 5, 8), "Tag der Befreiung (einmalig)", ("BE",))
    add(es + timedelta(days=39), "Christi Himmelfahrt")
    add(es + timedelta(days=49), "Pfingstsonntag", ("BB",))
    add(es + timedelta(days=50), "Pfingstmontag")
    add(es + timedelta(days=60), "Fronleichnam", ("BW", "BY", "HE", "NW", "RP", "SL"), regional=("SN", "TH"))
    add(date(year, 8, 8), "Augsburger Friedensfest", (), regional=("BY",))
    add(date(year, 8, 15), "Mariä Himmelfahrt", ("SL",), regional=("BY",))
    add(date(year, 9, 20), "Weltkindertag", ("TH",) if year >= 2019 else ())
    add(date(year, 10, 3), "Tag der Deutschen Einheit")
    reformation = ("BB", "MV", "SN", "ST", "TH") + (("HB", "HH", "NI", "SH") if year >= 2018 else ())
    add(date(year, 10, 31), "Reformationstag", None if year == 2017 else reformation)   # 2017 einmalig bundesweit
    add(date(year, 11, 1), "Allerheiligen", ("BW", "BY", "NW", "RP", "SL"))
    nov22 = date(year, 11, 22)
    add(nov22 - timedelta(days=(nov22.weekday() - 2) % 7), "Buß- und Bettag", ("SN",))
    add(date(year, 12, 25), "1. Weihnachtstag")
    add(date(year, 12, 26), "2. Weihnachtstag")
    return sorted(out)
