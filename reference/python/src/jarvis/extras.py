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


_F = r"(\d+(?:[.,]\d+)?)"
MINUS_PCT = re.compile(rf"^(?:was|wie ?viel) (?:sind|ist|macht) {_F} ?(?P<u>euro|€)? ?(?P<op>minus|plus|weniger|abzüglich|zuzüglich) {_F} ?(?:prozent|%)(?: rabatt| mehrwertsteuer| mwst)?$")
FRACTION = re.compile(rf"^(?:was|wie ?viel) (?:ist|sind) (?:die )?(?:(?P<n>ein|eine|einen|zwei|drei|vier|fünf|\d+) )?(?P<d>hälfte|halb|drittel|viertel|dreiviertel|fünftel|achtel|zehntel) (?:von|aus) {_F} ?(?P<u>[a-zäöüß]+)?$")
_PARTS = {"hälfte": (1, 2), "halb": (1, 2), "drittel": (1, 3), "viertel": (1, 4), "dreiviertel": (3, 4), "fünftel": (1, 5),
          "achtel": (1, 8), "zehntel": (1, 10)}
ROOM_AREA = re.compile(rf"^wie ?(?:viele?|groß)?(?: quadratmeter| qm)?(?: hat| sind| ist) (?:ein |der |das |mein )?(?:raum|zimmer|fläche|boden|wand|garten|terrasse)"
                       rf"(?: (?:mit|von))? {_F} ?(?:m|metern?)? ?(?:mal|x|×) ?{_F} ?(?:m|metern?)?$")
CYLINDER = re.compile(rf"^(?:(?:was ist|berechne|wie groß ist) )?(?:das )?volumen (?:von |bei )?(?:einem |eines |einer )?(?:zylinders?|rohrs?|tonne|fass|runden \w+)"
                      rf"(?: mit)? (?P<k>durchmesser|radius) {_F} ?(?P<u1>mm|cm|m|millimetern?|zentimetern?|metern?) (?:und )?(?:höhe|länge) {_F} ?(?P<u2>mm|cm|m|millimetern?|zentimetern?|metern?)$")
WEEKDAY = re.compile(r"^(?:welcher|was für ein) (?:wochentag|tag) (?:ist|war|wird) (?:der |am )?(?P<d>\d{1,2})\. ?(?P<m>[a-zäöü]+|\d{1,2}\.?) ?(?P<y>\d{4})?$")
AGE = re.compile(r"^wie alt (?:bin ich|ist (?:man|jemand|er|sie)|wäre (?:ich|er|sie)),? wenn (?:ich|man|er|sie|jemand) (?P<y>(?:19|20)\d\d) geboren (?:bin|ist|wurde)$")
# Schüttgewichte (t je m³), übliche Richtwerte: von–bis
WEIGHTS = {"beton": (2.3, 2.5), "stahlbeton": (2.4, 2.6), "bauschutt": (1.2, 1.6), "sand": (1.4, 1.8), "kies": (1.6, 1.9), "schotter": (1.5, 1.8),
           "erde": (1.3, 1.8), "erdaushub": (1.5, 1.8), "mutterboden": (1.2, 1.6), "wasser": (1.0, 1.0), "holz": (0.4, 0.8),
           "asphalt": (2.2, 2.4), "stahl": (7.85, 7.85), "ziegel": (1.2, 1.8), "sperrmüll": (0.1, 0.3), "grünschnitt": (0.15, 0.4)}
WEIGHT = re.compile(rf"^wie ?(?:viel wiegt|viel wiegen|schwer (?:ist|sind)) (?:(?P<one>ein|einen)|{_F}) (?:kubikmeter|kubik|m³|m3) (?P<w>[a-zäöüß]+)$")


def _f(text: str) -> float:
    return float(text.replace(",", "."))


def _de(value: float, digits: int = 2) -> str:
    text = f"{value:,.{digits}f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return text.rstrip("0").rstrip(",") if "," in text else text


def _numbers_answer(t: str, today: date) -> str | None:
    """Alltagsrechnungen in Worten – exakt statt vom Sprachmodell geschätzt."""
    from .when import MONTHS

    if m := MINUS_PCT.match(t):
        base, pct = _f(m[1]), _f(m[4])
        less = m["op"] in ("minus", "weniger", "abzüglich")
        value = base * (1 - pct / 100 if less else 1 + pct / 100)
        euro = " Euro" if m["u"] else ""
        return f"{_de(base)}{euro} {'minus' if less else 'plus'} {_de(pct)} Prozent sind {_de(value)}{euro}."
    if m := FRACTION.match(t):
        top, bottom = _PARTS[m["d"]]
        n = m["n"] or "1"
        count = int(n) if n.isdigit() else {"zwei": 2, "drei": 3, "vier": 4, "fünf": 5}.get(n, 1)
        unit = f" {m['u'].capitalize()}" if m["u"] else ""
        return f"Das sind {_de(_f(m[3]) * top * count / bottom)}{unit}."
    if m := ROOM_AREA.match(t):
        a, b = _f(m[1]), _f(m[2])
        return f"{_de(a)} mal {_de(b)} Meter sind {_de(a * b)} Quadratmeter."
    if m := CYLINDER.match(t):
        def metres(value: str, unit: str) -> float:
            return _f(value) * (0.001 if unit.startswith("mi") or unit == "mm" else 0.01 if unit.startswith(("z", "c")) else 1)
        r = metres(m[2], m["u1"]) / (2 if m["k"] == "durchmesser" else 1)
        volume = 3.141592653589793 * r * r * metres(m[4], m["u2"])
        return f"Der Zylinder fasst rund {_de(volume, 3)} Kubikmeter, also etwa {_de(volume * 1000, 0)} Liter."
    if (m := WEIGHT.match(t)) and m["w"] in WEIGHTS:
        amount = 1.0 if m["one"] else _f(m[2])
        low, high = (w * amount for w in WEIGHTS[m["w"]])
        span = f"{_de(low)} Tonnen" if low == high else f"{_de(low)} bis {_de(high)} Tonnen"
        return f"{_de(amount)} Kubikmeter {m['w'].capitalize()} {'wiegt' if amount == 1 else 'wiegen'} etwa {span} (Richtwert)."
    if m := WEEKDAY.match(t):
        month = int(m["m"].rstrip(".")) if m["m"].rstrip(".").isdigit() else MONTHS.get(m["m"], 0)
        try:
            day = date(int(m["y"] or today.year), month, int(m["d"]))
        except ValueError:
            return None
        names = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
        return f"Der {day.day}.{day.month}.{day.year} {'war' if day < today else 'ist'} ein {names[day.weekday()]}."
    if (m := AGE.match(t)) and int(m["y"]) < today.year:
        years = today.year - int(m["y"])
        return f"{years} – oder noch {years - 1}, falls der Geburtstag dieses Jahr noch kommt."
    return None


def extra_answer(text: str, now: datetime) -> str | None:
    """Antwort für einfache Sofortfragen – sonst None (dann übernimmt der normale Weg)."""
    global _joke_index
    t = re.sub(r"\s+", " ", text.lower().strip(" !.?")).replace("’", "'")
    t = re.sub(r"^(?:jarvis,? |hey jarvis,? |bitte |sag mal,? )+", "", t)
    today = now.date()
    if number := _numbers_answer(t, today):
        return number
    if m := COUNTDOWN.match(t):
        if hit := _holiday(m["what"], today):
            label, when = hit
            days = (when - today).days
            if days == 0:
                return f"{label} ist heute, Sir."
            weeks = f" – gut {days // 7} Wochen" if days >= 14 else ""
            return f"Bis {label} {'ist' if days == 1 else 'sind'} es noch {days} {'Tag' if days == 1 else 'Tage'}{weeks}."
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
