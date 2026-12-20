"""Kleine Sofortantworten ohne Sprachmodell: Countdown, Kalenderwoche, Münze, Würfel, Zufallszahl, Weltuhr, Witze.

Alles deterministisch (bzw. echter Zufall) – das kleine lokale Modell rät hier sonst gern.
"""
from __future__ import annotations

import random
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

CITIES = {
    "new york": "America/New_York", "washington": "America/New_York", "miami": "America/New_York",
    "chicago": "America/Chicago", "los angeles": "America/Los_Angeles", "san francisco": "America/Los_Angeles",
    "las vegas": "America/Los_Angeles", "toronto": "America/Toronto", "mexiko": "America/Mexico_City",
    "rio": "America/Sao_Paulo", "london": "Europe/London", "dublin": "Europe/Dublin", "lissabon": "Europe/Lisbon",
    "paris": "Europe/Paris", "rom": "Europe/Rome", "madrid": "Europe/Madrid", "mallorca": "Europe/Madrid",
    "wien": "Europe/Vienna", "zürich": "Europe/Zurich", "athen": "Europe/Athens", "istanbul": "Europe/Istanbul",
    "moskau": "Europe/Moscow", "dubai": "Asia/Dubai", "kairo": "Africa/Cairo", "mumbai": "Asia/Kolkata",
    "indien": "Asia/Kolkata", "bangkok": "Asia/Bangkok", "peking": "Asia/Shanghai", "china": "Asia/Shanghai",
    "hongkong": "Asia/Hong_Kong", "singapur": "Asia/Singapore", "tokio": "Asia/Tokyo", "japan": "Asia/Tokyo",
    "seoul": "Asia/Seoul", "sydney": "Australia/Sydney", "melbourne": "Australia/Melbourne",
    "neuseeland": "Pacific/Auckland", "auckland": "Pacific/Auckland", "hawaii": "Pacific/Honolulu",
    "thailand": "Asia/Bangkok", "türkei": "Europe/Istanbul", "amerika": "America/New_York", "usa": "America/New_York",
}

JOKES = [
    "Treffen sich zwei Magneten. Sagt der eine: „Was soll ich heute bloß anziehen?“",
    "Warum können Seeräuber keinen Kreis berechnen? Weil sie Pi raten.",
    "Was macht ein Pirat am Computer? Er drückt die Enter-Taste.",
    "Wie nennt man einen Bumerang, der nicht zurückkommt? Stock.",
    "Was ist rot und schlecht für die Zähne? Ein Ziegelstein.",
    "Ich wollte einen Witz über Chemie erzählen – aber ich fürchte, es gäbe keine Reaktion.",
    "Warum ging der Pilz auf die Party? Weil er ein Champignon war.",
    "Was sagt ein Gen, wenn es ein anderes trifft? Halogen.",
    "Mein Arzt sagt, ich soll mehr Obst essen. Also nehme ich jetzt zwei Scheiben Ananas auf die Pizza.",
    "Warum sitzen Programmierer im Dunkeln? Weil sie das Licht nicht debuggen können.",
    "Was ist grün und klopft an die Tür? Ein Klopfsalat.",
    "Wie nennt man ein verschwundenes Rentier? Weg-Rentier.",
    "Ich habe meinem Toaster einen Witz erzählt. Er hat nur trocken gelacht.",
    "Treffen sich zwei Jäger. Beide tot.",
    "Ein Computer kommt zum Arzt. „Was fehlt Ihnen?“ – „Ich habe einen Virus und meine Festplatte macht Geräusche.“",
]
_joke_index = random.randrange(len(JOKES))


def _easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (h + m - 7 * ((a + 11 * h + 22 * m) // 451) + 114)
    return date(year, n // 31, n % 31 + 1)


def _holiday(name: str, today: date) -> tuple[str, date] | None:
    fixed = {"weihnachten": ("Weihnachten", 12, 24), "heiligabend": ("Heiligabend", 12, 24),
             "silvester": ("Silvester", 12, 31), "neujahr": ("Neujahr", 1, 1), "halloween": ("Halloween", 10, 31),
             "nikolaus": ("Nikolaus", 12, 6), "valentinstag": ("Valentinstag", 2, 14),
             "tag der deutschen einheit": ("Tag der Deutschen Einheit", 10, 3)}
    for key, (label, month, day) in fixed.items():
        if key in name:
            when = date(today.year, month, day)
            return label, when if when >= today else date(today.year + 1, month, day)
    if "ostern" in name:
        when = _easter(today.year)
        return "Ostern", when if when >= today else _easter(today.year + 1)
    if m := re.search(r"(\d{1,2})\.\s?(\d{1,2})\.?(\d{2,4})?", name):
        year = int(m[3]) + (2000 if m[3] and len(m[3]) == 2 else 0) if m[3] else today.year
        try:
            when = date(year, int(m[2]), int(m[1]))
        except ValueError:
            return None
        if when < today and not m[3]:
            when = date(year + 1, when.month, when.day)
        return f"zum {when.day}.{when.month}.", when
    return None


COUNTDOWN = re.compile(r"^(?:wie (?:viele|viel) (?:tage|wochen)|wie lange|wann ist)(?: (?:ist es|sind es|dauert es))?(?: noch)? "
                       r"(?:bis )?(?:zu |zum |zur )?(?P<what>.+?)\??$")
WEEK = re.compile(r"^(?:welche|was für eine|in welcher) (?:kalenderwoche|kw|woche)(?: haben wir| ist (?:heute|gerade)| sind wir)?\??$")
COIN = re.compile(r"^(?:wirf|werf|wirfst du) (?:mal )?(?:eine |ne )?münze|^(?:kopf oder zahl)\??$|^münzwurf$")
DICE = re.compile(r"^(?:würfle|würfel|wirf (?:einen |zwei |drei |\d )?würfel|würfel mal)(?: (?:mit )?(?P<n>einem|zwei|drei|vier|fünf|\d) würfeln?)?$")
RANDOM = re.compile(r"^(?:nenn|gib|sag)(?: mir)? (?:eine )?zufall(?:s)?zahl(?: zwischen (?P<a>-?\d+) und (?P<b>-?\d+)| von (?P<c>-?\d+) bis (?P<d>-?\d+))?\??$")
WORLD = re.compile(r"^(?:wie spät|wie viel uhr|wieviel uhr) ist es (?:gerade |jetzt )?in (?P<city>[a-zäöüß ]+?)\??$")
JOKE = re.compile(r"^(?:erzähl|sag|kennst du)(?: mir| uns)? (?:mal )?(?:noch )?(?:einen|nen|'nen) (?:guten )?witz\??$|^(?:noch )?(?:einen|ein) witz(?: bitte)?$|^mach (?:mal )?(?:einen|nen) witz$")
_NUM = {"einem": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5}


def extra_answer(text: str, now: datetime) -> str | None:
    """Antwort für einfache Sofortfragen – sonst None (dann übernimmt der normale Weg)."""
    global _joke_index
    t = re.sub(r"\s+", " ", text.lower().strip(" !.?")).replace("’", "'")
    t = re.sub(r"^(?:jarvis,? |hey jarvis,? |bitte |sag mal,? )+", "", t)
    today = now.date()
    if m := COUNTDOWN.match(t):
        if hit := _holiday(m["what"], today):
            label, when = hit
            days = (when - today).days
            if days == 0:
                return f"{label} ist heute, Sir."
            weeks = f" – gut {days // 7} Wochen" if days >= 14 else ""
            return f"Bis {label} sind es noch {days} {'Tag' if days == 1 else 'Tage'}{weeks}."
    if WEEK.match(t):
        return f"Wir haben Kalenderwoche {today.isocalendar().week}."
    if COIN.match(t):
        return f"Die Münze sagt: {random.choice(['Kopf', 'Zahl'])}."
    if m := DICE.match(t):
        n = _NUM.get(m["n"] or "", int(m["n"]) if (m["n"] or "").isdigit() else 1)
        rolls = [random.randint(1, 6) for _ in range(max(1, min(n, 6)))]
        return f"Gewürfelt: {rolls[0]}." if len(rolls) == 1 else \
            f"Gewürfelt: {', '.join(map(str, rolls))} – zusammen {sum(rolls)}."
    if m := RANDOM.match(t):
        a, b = int(m["a"] or m["c"] or 1), int(m["b"] or m["d"] or 100)
        a, b = min(a, b), max(a, b)
        return f"Ihre Zufallszahl zwischen {a} und {b}: {random.randint(a, b)}."
    if m := WORLD.match(t):
        zone = CITIES.get(m["city"].strip())
        if zone:
            there = (now if now.tzinfo else now.replace(tzinfo=ZoneInfo("Europe/Berlin"))).astimezone(ZoneInfo(zone))
            diff = round((there.utcoffset() - (now.utcoffset() if now.tzinfo else there.utcoffset())).total_seconds() / 3600) \
                if now.tzinfo else 0
            shift = "" if not diff else f" – {abs(diff)} Stunde{'n' if abs(diff) != 1 else ''} {'später' if diff > 0 else 'früher'} als hier"
            day = "" if there.date() == today else (" (dort schon morgen)" if there.date() > today else " (dort noch gestern)")
            return f"In {m['city'].strip().title()} ist es {there:%H:%M} Uhr{day}{shift}."
    if JOKE.match(t):
        _joke_index = (_joke_index + 1) % len(JOKES)
        return JOKES[_joke_index]
    return None


__all__ = ["extra_answer", "timedelta"]


# -- Pakete: Sendungsnummer erkennen und die Seite des Paketdiensts öffnen ------------------------------------
CARRIERS = {
    "dhl": ("DHL", "https://www.dhl.de/de/privatkunden/pakete-empfangen/verfolgen.html?piececode={n}"),
    "hermes": ("Hermes", "https://www.myhermes.de/empfangen/sendungsverfolgung/sendungsinformation#{n}"),
    "dpd": ("DPD", "https://tracking.dpd.de/status/de_DE/parcel/{n}"),
    "gls": ("GLS", "https://gls-group.com/DE/de/paketverfolgung?match={n}"),
    "ups": ("UPS", "https://www.ups.com/track?loc=de_DE&tracknum={n}"),
    "amazon": ("Amazon", "https://track.amazon.de/tracking/{n}"),
}
PARCEL = re.compile(r"^(?:wo ist|verfolg(?:e)?|zeig(?:e)?(?: mir)?|status(?: von)?|sendungsverfolgung(?: für)?|wann kommt)"
                    r"(?: mein| das| meine| die)?(?: (?P<carrier>dhl|hermes|dpd|gls|ups|amazon))?[- ]?"
                    r"(?:paket|sendung|lieferung|bestellung)(?: (?:von|bei|mit) (?P<carrier2>dhl|hermes|dpd|gls|ups|amazon))?"
                    r"(?:(?: mit)?(?: der)?(?: (?:sendungs|tracking)?nummer)? (?P<number>[a-z0-9 ]{8,40}))?$")


def carrier_for(number: str, named: str | None = None) -> str:
    n = number.upper()
    if named:
        return named
    if n.startswith("1Z"):
        return "ups"
    if n.startswith("TBA"):
        return "amazon"
    if n.startswith(("JJD", "JVGL", "00340")) or (n.isdigit() and len(n) in (12, 20)):
        return "dhl"
    if n.startswith("H") or (n.isdigit() and len(n) == 14 and not n.startswith("0")):
        return "hermes"
    if n.isdigit() and len(n) == 14:
        return "dpd"
    if n.isdigit() and len(n) in (11, 12):
        return "gls"
    return "dhl"


def parcel_request(text: str) -> tuple[str | None, str | None] | None:
    """(Nummer, Paketdienst) aus „Wo ist mein DHL-Paket 00340434…?“ – None, wenn es nicht um ein Paket geht."""
    t = re.sub(r"\s+", " ", text.lower().strip(" .!?"))
    m = PARCEL.match(t)
    if not m:
        return None
    number = re.sub(r"\s+", "", m["number"] or "").upper() or None
    if number and not re.search(r"\d", number):
        number = None
    return number, (m["carrier"] or m["carrier2"])


def tracking_url(number: str, carrier: str) -> tuple[str, str]:
    name, template = CARRIERS[carrier]
    return name, template.format(n=number)
