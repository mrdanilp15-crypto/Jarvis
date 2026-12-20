"""Jarvis-Stil-Engine (Version 2): Jede Antwort geht durch den Formatter, bevor sie Nutzer oder Stimme erreicht.

Pipeline im Orchestrator::

    Intent-Erkennung  ->  Kontext-Interpretation  ->  Ausführung / LLM  ->  Formatter  ->  Ausgabe
    (Fast Path,           (Raum, Ort, Name aus          (Policy-Gate)        (diese Datei)   (Text, Stream,
     Gesprächs-Intents)    der Situation)                                                     Stimme)

- Deterministische Antworten (Aktionen, Status, Tagesplan, Gesprächs-Intents) kommen aus der Phrasenbank und
  sind damit exakt reproduzierbar.
- Freie LLM-Antworten laufen satzweise durch den Filter – auch beim Streaming: Umgangssprache, Duzen, Emojis,
  Ausrufezeichen und Floskeln werden in den Jarvis-Ton überführt, die Anrede höchstens einmal pro Antwort gesetzt.
- Der Formatter ändert Ton und Form, nie den Inhalt: Er behauptet keine Aktion, die nicht stattgefunden hat,
  und entschärft keine Warnung.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from .persona import Persona
from .voice.pipeline import SentenceSegmenter

STYLE_VERSION = "2.25.0"

WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
          "November", "Dezember"]

# Pflicht-Phrasen (Bausteine). {sir} -> ", Sir" bzw. leer, je nach Anrede.
PHRASES = {
    "of_course": "Selbstverständlich{sir}.",
    "analysis_done": "Analyse abgeschlossen.",
    "on_it": "Ich kümmere mich darum.",
    "systems_stable": "Die Systeme laufen stabil.",
    "as_you_wish": "Wie Sie wünschen.",
    "very_well": "Sehr wohl.",
    "monitoring": "Ich überwache die Situation.",
    "ready": "Natürlich{sir}. Ich stehe bereit.",
    "apology": "Verzeihung{sir}.",
    "at_service": "Stets zu Diensten{sir}.",
}

APP_LABELS = {
    "explorer": "Der Datei-Explorer ist", "browser": "Der Browser ist", "editor": "Der Editor ist",
    "rechner": "Der Rechner ist", "paint": "Paint ist", "einstellungen": "Die Einstellungen sind",
    "taskmanager": "Der Task-Manager ist", "spotify": "Spotify ist", "word": "Word ist", "excel": "Excel ist",
    "powerpoint": "PowerPoint ist", "outlook": "Outlook ist", "systemsteuerung": "Die Systemsteuerung ist",
    "kamera": "Die Kamera ist", "uhr": "Die Uhr ist", "store": "Der Microsoft Store ist",
    "snipping": "Das Ausschneidewerkzeug ist",
}
FOLDER_LABELS = {
    "downloads": "Downloads", "documents": "Dokumente", "desktop": "Desktop", "pictures": "Bilder",
    "music": "Musik", "videos": "Videos", "home": "Benutzerordner", "pc": "Dieser PC",
}
SEARCH_LABELS = {  # google: „Die Suche“
    "youtube": "YouTube", "amazon": "Amazon", "wikipedia": "Wikipedia", "ebay": "eBay", "spotify": "Spotify",
    "netflix": "Netflix", "twitch": "Twitch", "github": "GitHub", "reddit": "Reddit", "maps": "Google-Maps",
    "idealo": "Idealo", "chefkoch": "Chefkoch", "tiktok": "TikTok", "bing": "Bing", "soundcloud": "SoundCloud",
    "steam": "Steam", "zalando": "Zalando", "otto": "Otto", "mediamarkt": "MediaMarkt",
    "kleinanzeigen": "Kleinanzeigen", "pinterest": "Pinterest", "imdb": "IMDb", "duckduckgo": "DuckDuckGo",
}
KEY_REPLIES = {
    "play_pause": "Wiedergabe umgeschaltet.", "next_track": "Nächster Titel.", "previous_track": "Vorheriger Titel.",
    "stop_media": "Wiedergabe gestoppt.", "volume_up": "Etwas lauter.", "volume_down": "Etwas leiser.",
    "mute": "Ton umgeschaltet.", "copy": "Kopiert.", "paste": "Eingefügt.", "cut": "Ausgeschnitten.",
    "undo": "Rückgängig gemacht.", "redo": "Wiederhergestellt.", "select_all": "Alles markiert.",
    "save": "Speichern ist ausgelöst.", "new_tab": "Ein neuer Tab ist geöffnet.", "close_tab": "Der Tab ist geschlossen.",
    "reopen_tab": "Der letzte Tab ist wieder geöffnet.", "next_tab": "Nächster Tab.", "previous_tab": "Vorheriger Tab.",
    "back": "Eine Seite zurück.", "forward": "Eine Seite vor.", "refresh": "Die Seite wird neu geladen.",
    "fullscreen": "Vollbild umgeschaltet.", "zoom_in": "Vergrößert.", "zoom_out": "Verkleinert.",
    "page_down": "Nach unten geblättert.", "page_up": "Nach oben geblättert.", "switch_window": "Fenster gewechselt.",
    "close_window": "Das Fenster wird geschlossen.", "find": "Die Suche auf der Seite ist geöffnet.",
}
KEY_LABELS = {"enter": "Enter", "tab": "Tab", "escape": "Escape", "space": "Leertaste", "backspace": "Rücktaste",
              "delete": "Entfernen", "up": "Pfeil hoch", "down": "Pfeil runter", "left": "Pfeil links",
              "right": "Pfeil rechts", "home": "Pos1", "end": "Ende", "print": "Drucken"}
CLARIFY = {
    "search": "Wonach soll ich suchen{sir}?", "open": "Was soll ich öffnen{sir}?", "play": "Was soll ich abspielen{sir}?",
    "close": "Welches Programm soll ich schließen{sir}?", "type": "Was soll ich schreiben{sir}?",
    "when": "Wann soll ich Sie erinnern{sir}?", "when_event": "Wann ist der Termin{sir}?",
}
SITE_LABELS = {"youtube.com": "YouTube", "google.de": "Google", "google.com": "Google", "netflix.com": "Netflix",
               "amazon.de": "Amazon", "de.wikipedia.org": "Wikipedia", "mail.google.com": "Gmail",
               "twitch.tv": "Twitch", "ebay.de": "eBay", "web.whatsapp.com": "WhatsApp",
               "instagram.com": "Instagram", "facebook.com": "Facebook"}

# Gesprächsbausteine für Satzanfänge: umgangssprachlicher Auftakt -> Jarvis-Auftakt
_OPENERS = [
    (re.compile(r"^(?:okay|ok|alles klar|klar doch|na klar|klaro|jo|jep|yep|yes|jawohl)\b(?:[\s,]+klar\b)?[\s,.!]*",
                re.I), "Sehr wohl. "),
    (re.compile(r"^klar\s*[.!]?$", re.I), "Selbstverständlich."),
    (re.compile(r"^klar[,!]?\s+(?=(?:kann|mache?|helfe|gern|gerne|doch|wird)\b)", re.I), "Selbstverständlich "),
    (re.compile(r"^(?:super|toll|prima|perfekt|cool|nice|geil|mega|wow)\b[\s,.!]*", re.I), "Ausgezeichnet. "),
    (re.compile(r"^(?:hey|hi|hallo|servus|moin|yo)\b(?:\s+(?:du|da|jarvis))?[\s,.!]*", re.I), ""),
    (re.compile(r"^(?:gute frage|interessante frage)[\s,.!]*", re.I), ""),
    # Erfundene Dauerüberwachung („Ich überwache stets die Kommunikation“) – JARVIS hört nur nach „Jarvis“ zu
    (re.compile(r"^ich (?:überwache|beobachte|belausche|höre)\s+(?:stets|ständig|permanent|kontinuierlich|laufend|immer|"
                r"jederzeit|rund um die uhr|(?:die |alle |ihre )?(?:kommunikation|gespräche|umgebung|geräusche))\b.*$",
                re.I), ""),
    # „Als KI-Sprachmodell kann ich …“ -> „Ich kann …“ (keine Floskeln über das eigene KI-Sein)
    (re.compile(r"^als (?:ki-sprachmodell|ki|sprachmodell|künstliche intelligenz)\s*,?\s*(\w+)\s+ich\b", re.I),
     lambda m: f"Ich {m[1].lower()}"),
    (re.compile(r"^als (?:ki-sprachmodell|ki|sprachmodell|künstliche intelligenz)\s*,?\s*", re.I), ""),
]
# Wörter und Wendungen innerhalb des Satzes (Grundbestand; die Persona kann per lexicon.replace ergänzen)
_REPLACE = {
    r"kein problem": "selbstverständlich",
    r"sorry|sry": "Verzeihung",
    r"ups|oops|hoppla": "Verzeihung",
    r"leider kann ich das nicht": "bedauerlicherweise ist mir das nicht möglich",
    r"krass": "bemerkenswert",
    r"mega": "äußerst",
    r"cool|geil|nice": "ausgezeichnet",
    r"ein bisschen": "etwas",
    r"geklappt": "funktioniert",
    r"(?:das )?mach(?:e)? ich(?: gerne?)?(?: für (?:dich|sie))?|wird gemacht|geht klar": "",
    r"na ja|naja": "nun",
    r"lol|haha\w*|hehe\w*|xd": "",
    r"ich hoffe,? (?:das|dies) hilft(?: (?:dir|ihnen|weiter))?": "",
}
# Duzen -> Siezen (häufige Verbformen zuerst, dann Pronomen)
_DU_VERBS = {
    "hast": "haben", "bist": "sind", "kannst": "können", "willst": "möchten", "möchtest": "möchten",
    "musst": "müssen", "solltest": "sollten", "brauchst": "brauchen", "weißt": "wissen", "siehst": "sehen",
    "darfst": "dürfen", "wirst": "werden", "hättest": "hätten", "wärst": "wären", "würdest": "würden",
    "findest": "finden", "meinst": "meinen", "suchst": "suchen", "planst": "planen", "magst": "mögen",
}
# Befehlsform am Satzanfang: „Öffne …“ -> „Öffnen Sie …“
_IMPERATIVES = {
    "nutze": "Nutzen", "nutz": "Nutzen", "schau": "Schauen", "schaue": "Schauen", "klick": "Klicken",
    "klicke": "Klicken", "öffne": "Öffnen", "gib": "Geben", "denk": "Denken", "denke": "Denken",
    "probier": "Probieren", "probiere": "Probieren", "versuch": "Versuchen", "versuche": "Versuchen",
    "drück": "Drücken", "drücke": "Drücken", "geh": "Gehen", "gehe": "Gehen", "starte": "Starten",
    "prüf": "Prüfen", "prüfe": "Prüfen", "achte": "Achten", "lies": "Lesen", "sieh": "Sehen", "mach": "Machen",
    "mache": "Machen", "tipp": "Tippen", "tippe": "Tippen", "wähl": "Wählen", "wähle": "Wählen",
    "stell": "Stellen", "stelle": "Stellen", "sag": "Sagen", "sage": "Sagen", "schreib": "Schreiben",
    "schreibe": "Schreiben", "installier": "Installieren", "installiere": "Installieren", "melde": "Melden",
}
_IMPERATIVE = re.compile(rf"^({'|'.join(sorted(_IMPERATIVES, key=len, reverse=True))})\b(?!\s+(?:Sie|ich|wir)\b)",
                         re.I)
_DU_PRONOUNS = {"dir": "Ihnen", "dich": "Sie", "dein": "Ihr", "deine": "Ihre", "deinen": "Ihren",
                "deinem": "Ihrem", "deiner": "Ihrer", "deines": "Ihres", "du": "Sie"}
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF⬀-⯿️‍]")
_BOUNDARY = re.compile(r"(?<=[.?…])\s+(?=\S)")
_ABBREV = re.compile(r"(?:(?:^|\s)(?:[A-Za-zÄÖÜäöü]|bzw|ca|usw|etc|nr|dr|ggf|inkl|evtl|vgl|bspw|min|std)\.|"
                     r"(?:[A-Za-zÄÖÜäöü]\.){2,})$", re.I)  # auch Initialen wie „A.R.T.E.“
_LIST_ITEM = re.compile(r"^(\s*(?:[-*•]|\d+[.)])\s+)(.*)$")


def split_sentences(text: str) -> list[str]:
    """Satzgrenzen ohne Abkürzungen („z. B.“, „bzw.“) und ohne Punkte in Adressen („youtube.com“)."""
    sentences, start = [], 0
    for match in _BOUNDARY.finditer(text):
        head = text[start:match.start()]
        if _ABBREV.search(head):
            continue
        sentences.append(head.strip())
        start = match.end()
    sentences.append(text[start:].strip())
    return [s for s in sentences if s]


def _cap(text: str) -> str:
    if not text or re.match(r"^[a-z][A-Z]", text):  # iPhone, eBay
        return text
    return text[:1].upper() + text[1:]


def format_duration(seconds: int) -> str:
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    parts = []
    for value, one, many in ((hours, "Stunde", "Stunden"), (minutes, "Minute", "Minuten"),
                             (secs, "Sekunde", "Sekunden")):
        if value:
            parts.append(f"{value} {one if value == 1 else many}")
    return " und ".join(parts) or "0 Sekunden"


def format_number(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.1f}".rstrip("0").rstrip(".").replace(".", ",")
    return str(value)


def num_de(value: float, digits: int = 2) -> str:
    """Zahl mit deutschem Komma und höchstens ``digits`` Nachkommastellen: 43,26 · 1.250 · 7."""
    text = f"{value:,.{digits}f}".rstrip("0").rstrip(".")
    return text.replace(",", "§").replace(".", ",").replace("§", ".")


def _gb(value: Any) -> str:
    return format_number(float(value or 0))


def sysmon_text(data: dict[str, Any]) -> str:
    """Systemmonitor in Sätzen – je nach Frage nur der passende Teil („Wie warm ist die Grafikkarte?“)."""
    focus = data.get("focus", "all")
    gpus, temps, disks = data.get("gpus") or [], data.get("temperatures") or [], data.get("disks") or []
    cpu = f"Der Prozessor ist zu {data.get('cpu_percent', 0)} Prozent ausgelastet."
    memory = (f"Arbeitsspeicher: {_gb(data.get('memory_used_gb'))} von {_gb(data.get('memory_total_gb'))} GB belegt, "
              f"{_gb((data.get('memory_total_gb') or 0) - (data.get('memory_used_gb') or 0))} GB frei.")
    disk = " ".join(f"Laufwerk {d['name'].rstrip(':')}: {_gb(d['free_gb'])} von {_gb(d['total_gb'])} GB frei."
                    for d in disks[:3]) or "Zu den Laufwerken liegen keine Werte vor."
    gpu = " ".join(f"Grafikkarte {g['name']}: {g['percent']} Prozent Last, {g['celsius']} Grad, "
                   f"{_gb(g['memory_used_gb'])} von {_gb(g['memory_total_gb'])} GB Grafikspeicher." for g in gpus[:2])
    temperature = " ".join([*(f"{t['label']}: {t['celsius']} Grad." for t in temps[:3]),
                            *(f"Grafikkarte: {g['celsius']} Grad." for g in gpus[:2])])
    if not temperature:
        temperature = ("Temperaturen liefert dieser PC nicht – Windows gibt sie meist nur mit Administratorrechten "
                       "oder über Herstellerprogramme heraus.")
    network = (f"Netz: {format_number(float(data['net_down_mbit']))} Mbit/s herunter, "
               f"{format_number(float(data['net_up_mbit']))} Mbit/s hoch." if "net_down_mbit" in data
               else "Den Netzdurchsatz misst JARVIS nur auf dem eigenen Rechner.")
    if focus == "cpu":
        return f"{cpu} {gpu}".strip()
    if focus == "memory":
        return memory
    if focus == "disk":
        return disk
    if focus == "temperature":
        return temperature
    if focus == "gpu":
        return gpu or "Eine NVIDIA-Grafikkarte habe ich nicht gefunden."
    if focus == "network":
        return network
    if focus == "battery":
        battery = data.get("battery")
        if not battery:
            return "Einen Akku finde ich an diesem Rechner nicht – er hängt wohl am Netz."
        state = "lädt gerade" if battery.get("plugged") else "läuft auf Akku"
        return f"Der Akku steht bei {battery['percent']} Prozent und {state}."
    parts = [cpu, memory, disk.split(". ")[0].rstrip(".") + "."]
    if gpus:
        parts.append(f"Grafikkarte bei {gpus[0]['percent']} Prozent und {gpus[0]['celsius']} Grad.")
    elif temps:
        parts.append(f"{temps[0]['label']}: {temps[0]['celsius']} Grad.")
    if data.get("battery"):
        battery = data["battery"]
        parts.append(f"Akku {battery['percent']} Prozent{', lädt' if battery.get('plugged') else ''}.")
    return " ".join(parts)


def stock_text(data: dict[str, Any]) -> str:
    unit = {"USD": "Dollar", "EUR": "Euro", "Punkte": "Punkte"}.get(data.get("currency", ""), data.get("currency", ""))
    price = f"{data['close']:,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")
    change = data.get("change_pct", 0.0)
    trend = "unverändert" if abs(change) < 0.05 else \
        f"{format_number(abs(round(change, 1)))} Prozent {'höher' if change > 0 else 'tiefer'} als am Vortag"
    try:
        day = datetime.fromisoformat(data["date"])
        when = f"am {day.day}. {MONTHS[day.month - 1]}"
    except (KeyError, ValueError):
        when = ""
    low, high = (f"{data[k]:,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".") for k in ("low_4w", "high_4w"))
    return (f"{data['name']} schloss {when} bei {price} {unit} – {trend}. "
            f"Spanne der letzten vier Wochen: {low} bis {high}.").replace("  ", " ")


SYSTEM_ACTION_REPLIES = {
    "lock_screen": "Der Bildschirm ist gesperrt.", "sleep": "Der PC geht in den Energiesparmodus.",
    "open_task_manager": "Der Task-Manager ist geöffnet.", "check_updates": "Die Suche nach Windows-Updates ist geöffnet.",
    "empty_recycle_bin": "Der Papierkorb ist geleert.",
    "restart": "Der PC startet in einer Minute neu. „Brich das Neustarten ab“ hält ihn noch auf.",
    "shutdown": "Der PC fährt in einer Minute herunter. „Brich das Herunterfahren ab“ hält ihn noch auf.",
    "cancel_shutdown": "Abgebrochen – der PC bleibt an.",
}
SYSTEM_ACTION_QUESTIONS = {"restart": "Soll ich den PC neu starten?", "shutdown": "Soll ich den PC herunterfahren?",
                           "sleep": "Soll ich den PC in den Energiesparmodus schicken?",
                           "empty_recycle_bin": "Soll ich den Papierkorb leeren?",
                           "clean_temp": "Soll ich die temporären Dateien löschen?"}


FOLDER_SEGMENTS = {"Documents": "Dokumente", "Pictures": "Bilder", "Music": "Musik", "Videos": "Videos",
                   "Desktop": "Desktop", "Downloads": "Downloads"}


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _short(text: str | None, limit: int = 70) -> str:
    text = re.sub(r"[„“\"]+", "", text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _quoted(text: str, limit: int = 120) -> str:
    """Gehörtes wörtlich in Anführungszeichen – ohne zweites Satzzeichen nach „…?“."""
    said = _short(text, limit)
    return f"„{verbatim(said)}“" + ("" if re.search(r"[.?!…]$", said) else ".")


REVIEW_GROUPS = [("timer.", "Timer"), ("reminder.", "Erinnerungen und Wecker"), ("home.", "Haus-Befehle"),
                 ("media.", "Radio"), ("info.weather", "Wetter"), ("info.", "Auskünfte"), ("lists.", "Listen"),
                 ("pc.", "PC-Befehle"), ("calendar.", "Termine"), ("memory.", "Notizen"), ("knowledge.", "Auskünfte"),
                 ("web.", "Suchen"), ("message.", "Durchsagen"), ("system.", "Systemabfragen")]


_SECOND = [(r"\bich bin\b", "Sie sind"), (r"\bich mag\b", "Sie mögen"), (r"\bich weiß\b", "Sie wissen"), (r"\bich habe\b", "Sie haben"), (r"\bich heiße\b", "Sie heißen"),
           (r"\bich (\w+)e\b", r"Sie \1en"), (r"\bich\b", "Sie"), (r"\bmein\b", "Ihr"), (r"\bmeine\b", "Ihre"),
           (r"\bmeinen\b", "Ihren"), (r"\bmeinem\b", "Ihrem"), (r"\bmeiner\b", "Ihrer"), (r"\bmich\b", "sich"),
           (r"\bmir\b", "Ihnen")]


def second_person(text: str) -> str:
    """„Ich wohne in Memmingen“ -> „Sie wohnen in Memmingen“ (einfache Regeln, nur für die Bestätigung)."""
    out = text.rstrip(".")
    for pattern, repl in _SECOND:
        out = re.sub(pattern, repl, out, count=1 if pattern.startswith("\\bich") else 0, flags=re.I)
    out = re.sub(r"^ihr\b", "Ihr", out)
    return out[:1].upper() + out[1:]


def unit_de(unit: str) -> str:
    """„meilen“ → „Meilen“, „grad celsius“ → „Grad Celsius“; Kürzel („km“, „kg“) bleiben."""
    return " ".join(w[:1].upper() + w[1:] if len(w) > 3 and w.isalpha() else w for w in str(unit).split())


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + f" und {parts[-1]}"


def folder_label(folder: str | None) -> str:
    """„Documents\\Bewerbungen“ -> „Bewerbungen“, „Documents“ -> „Dokumente“ (vorlesbar, ohne Pfadzeichen)."""
    parts = [p for p in re.split(r"[\\/]+", folder or "") if p]
    if not parts:
        return "Benutzerordner"
    return parts[-1] if len(parts) > 1 else FOLDER_SEGMENTS.get(parts[0], parts[0])


def listing_text(capability: str, args: dict[str, Any], result: Any) -> str | None:
    """Trefferlisten (Dateien, Links) zum Vorlesen – mit Frage, welcher Eintrag geöffnet werden soll."""
    if not isinstance(result, dict):
        return None
    query = args.get("query", "")
    items = [i for i in result.get("results") or [] if isinstance(i, dict)]
    if capability == "web.search":
        if not items:
            return f"Zu „{query}“ habe ich keine Treffer gefunden."
        names = [f"„{_short(i.get('title'), 60)}“ auf {_host(str(i.get('url', '')))}" for i in items[:3]]
        return f"Die besten Treffer zu „{query}“: {_join(names)}. {_which(len(names), 'Welchen')}"
    if capability == "mail.list_unread":
        total = int(result.get("total") or len(items))
        if not items:
            return "Es liegen keine ungelesenen E-Mails vor."
        names = [f"von {verbatim(i.get('from'))}: „{verbatim(_short(i.get('subject'), 80))}“" for i in items[:3]]
        if total == 1:
            return f"Eine ungelesene E-Mail {names[0]}. Soll ich sie vorlesen?"
        return (f"Sie haben {total} ungelesene E-Mails. Die neuesten: {_join(names)}. "
                f"{_which(len(names), 'Welche', 'vorlesen')}")
    if capability == "pc.find_files":
        if not items:
            return f"In Ihren Dateien finde ich nichts zu „{query}“."
        total = int(result.get("total") or len(items))
        if total == 1:
            item = items[0]
            pronoun = "ihn" if item.get("kind") == "folder" else "sie"
            return f"Gefunden: „{item.get('name')}“ im Ordner {folder_label(item.get('folder'))}. Soll ich {pronoun} öffnen?"
        count = f"{total}" if total < 20 else "mindestens 20"
        names = [f"„{i.get('name')}“ in {folder_label(i.get('folder'))}" for i in items[:3]]
        return f"Ich habe {count} Treffer gefunden, die neuesten: {_join(names)}. {_which(len(names), 'Welchen')}"
    return None


def _which(count: int, word: str, verb: str = "öffnen") -> str:
    article = ("die erste oder die zweite", "die erste, zweite oder dritte") if word == "Welche" else (
        "den ersten oder den zweiten", "den ersten, zweiten oder dritten")
    options = {2: article[0], 3: article[1]}.get(count)
    return f"{word} soll ich {verb} – {options}?" if options else f"{word} soll ich {verb}?"


VERBATIM = "\u2063"  # unsichtbares Trennzeichen: Fremdtext dazwischen (Betreff, Mailtext) formatiert JARVIS nicht um


def verbatim(text: str | None) -> str:
    return f"{VERBATIM}{(text or '').replace(VERBATIM, '')}{VERBATIM}"


def clock(moment: datetime) -> str:
    return f"{moment.hour} Uhr" if moment.minute == 0 else f"{moment.hour}:{moment.minute:02d} Uhr"


def spoken_when(moment: datetime, now: datetime | None = None, *, all_day: bool = False) -> str:
    """„heute um 15:30 Uhr“, „morgen um 8 Uhr“, „am Freitag um 10 Uhr“, „am 3. Oktober“, „in 10 Minuten“.
    Gerechnet wird in der Ortszeit des Zeitpunkts (Wanduhr)."""
    local = moment.replace(tzinfo=None)
    now = (now or datetime.now(moment.tzinfo)).replace(tzinfo=None)
    seconds = (local - now).total_seconds()
    if not all_day and 0 < seconds < 3600:
        return f"in {format_duration(round(seconds / 60) * 60 or int(seconds))}"
    days = (local.date() - now.date()).days
    at = "" if all_day else f" um {clock(local)}"
    if days == 0:
        return f"heute{at}"
    if days == 1:
        return f"morgen{at}"
    if days == 2:
        return f"übermorgen{at}"
    if 2 < days < 7:
        return f"am {WEEKDAYS[local.weekday()]}{at}"
    return f"am {local.day}. {MONTHS[local.month - 1]}{at}"


def _parse_moment(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def _reference(result: Any) -> datetime:
    """Bezugszeit für „heute/morgen“: die Uhr des Dienstes (im Ergebnis), sonst jetzt."""
    now = _parse_moment(result.get("now")) if isinstance(result, dict) else None
    return (now or datetime.now().astimezone()).replace(tzinfo=None)


def calendar_text(args: dict[str, Any], result: Any) -> str:
    events = [e for e in (result or {}).get("events") or [] if isinstance(e, dict)]
    now = _reference(result)
    if args.get("upcoming"):
        if not events:
            return "Es stehen keine Termine an."
        event = events[0]
        moment = _parse_moment(f"{event['date']}T{event['time'] or '00:00'}")
        return f"Ihr nächster Termin: {verbatim(event['title'])}, {spoken_when(moment, now, all_day=not event['time'])}."
    first = _parse_moment((result or {}).get("from"))
    days = int((result or {}).get("days") or 1)
    label = "In diesem Zeitraum" if days > 1 else _cap(spoken_when(first, now, all_day=True)) if first else "Heute"
    if not events:
        return f"{label} sind keine Termine eingetragen."

    def entry(event: dict[str, Any]) -> str:
        when = f"um {clock(_parse_moment(event['date'] + 'T' + event['time']))}" if event.get("time") else "ganztägig"
        if days > 1:
            day = _parse_moment(event["date"])
            when = f"{WEEKDAYS[day.weekday()]} {when}" if day else when
        return f"{when} {verbatim(event['title'])}"

    count = "ein Termin" if len(events) == 1 else f"{len(events)} Termine"
    return f"{label} {'steht' if len(events) == 1 else 'stehen'} {count} an: {_join([entry(e) for e in events[:8]])}."


def entity_label(entity_id: str) -> str:
    name = entity_id.split(".", 1)[-1].replace("_", " ")
    for ascii_, umlaut in (("ae", "ä"), ("oe", "ö"), ("ue", "ü")):
        name = name.replace(ascii_, umlaut)
    return " ".join(_cap(word) for word in name.split())


class PlainStyle:
    """Neutraler Ton (Persona „neutral“ oder ausgeschaltet): kurze, sachliche Texte, gleicher Ablauf."""

    version = STYLE_VERSION
    name = "neutral"

    def __init__(self, address: str = "") -> None:
        self.address = address

    # -- Bausteine ---------------------------------------------------------------------------------------
    def phrase(self, key: str) -> str:
        sir = f", {self.address}" if self.address else ""
        return PHRASES[key].format(sir=sir)

    # -- Aktionen ----------------------------------------------------------------------------------------
    WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")

    def weather_text(self, result: dict[str, Any], slots: dict[str, Any] | None = None) -> str:
        """Wetter aus info.weather – knapp: jetzt/heute, morgen, übermorgen, die Woche oder nur „Schirm ja/nein“."""
        slots = slots or {}
        if result.get("error"):
            return ("Für welchen Ort darf ich nachsehen? Sagen Sie zum Beispiel „Wetter in Hamburg“ – oder tragen Sie "
                    "Ihren Ort im Zahnrad-Menü ein.") if "Kein Ort" in result["error"] else str(result["error"])
        place = str(result.get("location") or "Ihrer Region").split(",")[0]
        if slots.get("sun"):
            value = str((result.get("sun") or {}).get(slots["sun"]) or "")
            clock = value[11:16] if len(value) >= 16 else ""
            if not clock:
                return "Die Sonnenzeiten liefert der Wetterdienst gerade nicht."
            return f"Die Sonne geht heute in {place} um {clock} Uhr {'auf' if slots['sun'] == 'rise' else 'unter'}."
        week = result.get("week") or result.get("forecast") or []
        when = slots.get("when", "jetzt")
        index = {"morgen": 1, "übermorgen": 2}.get(when, 0)

        def rain(day: dict[str, Any]) -> tuple[str, int]:
            p = day.get("precipitation_probability_pct") or 0
            return (f", Regenwahrscheinlichkeit {p} Prozent" if p >= 20 else ""), p

        if when == "woche" and len(week) > 2:
            from datetime import date as _date

            def name(day: dict[str, Any]) -> str:
                return self.WEEKDAYS[_date.fromisoformat(day["date"]).weekday()]

            warm = max(week, key=lambda d: d.get("temp_max_c") or -99)
            wet = [name(d) for d in week[1:] if (d.get("precipitation_probability_pct") or 0) >= 60]
            lows = [d["temp_min_c"] for d in week if isinstance(d.get("temp_min_c"), int | float)]
            highs = [d["temp_max_c"] for d in week if isinstance(d.get("temp_max_c"), int | float)]
            text = (f"Die Aussichten für {place}: {format_number(min(lows))} bis {format_number(max(highs))} Grad, "
                    f"am wärmsten am {name(warm)}.") if lows and highs else f"Die Aussichten für {place}."
            days = " und ".join([", ".join(wet[:-1]), wet[-1]] if len(wet) > 1 else wet)
            text += f" Regen ist am {days} wahrscheinlich." if wet else " Größerer Regen ist nicht in Sicht."
            return text
        day = week[index] if index < len(week) else {}
        label = {1: "Morgen", 2: "Übermorgen"}.get(index, "Heute")
        rain_text, probability = rain(day) if day else ("", 0)
        if slots.get("rain"):
            if not day:
                return f"Dazu liegt mir für {place} keine Vorhersage vor."
            verdict = ("Ein Schirm wäre ratsam." if probability >= 50 else
                       "Den Schirm können Sie vermutlich zu Hause lassen." if probability < 25 else
                       "Ein kleiner Schirm schadet nicht.")
            return f"{label} in {place}: Regenwahrscheinlichkeit {probability} Prozent. {verdict}"
        parts = []
        current = result.get("current") or {}
        if index == 0 and isinstance(current.get("temperature_c"), int | float):
            parts.append(f"In {place} sind es {format_number(round(current['temperature_c']))} Grad, "
                         f"{current.get('conditions', '')}.".replace(", .", "."))
        if day and isinstance(day.get("temp_max_c"), int | float):
            span = f"{format_number(round(day['temp_min_c']))} bis {format_number(round(day['temp_max_c']))} Grad"
            if index:
                conditions = f"{day['conditions']}, " if day.get("conditions") else ""
                parts.append(f"{label} in {place}: {conditions}{span}{rain_text}.")
            else:
                parts.append(f"Heute {span}{rain_text}.")
            if probability >= 60:
                parts.append("Ein Schirm wäre ratsam.")
        return " ".join(parts) or f"Für {place} liegt mir gerade keine Vorhersage vor."

    def news_text(self, result: dict[str, Any]) -> str:
        items = [h for h in result.get("headlines") or [] if h.get("title")][:3]
        if not items:
            return "Gerade liegen mir keine Schlagzeilen vor."
        titles = " ".join(f"{verbatim(h['title'].strip().rstrip('.'))}." for h in items)
        return f"Die Schlagzeilen: {titles}"

    def action_reply(self, record: Any, slots: dict[str, Any] | None = None, *, via_confirmation: bool = False) -> str:
        status = record.status
        if status == "succeeded" and isinstance(record.result, dict):
            if record.capability == "info.weather":
                return self.weather_text(record.result, slots)
            if record.capability == "info.news":
                return self.news_text(record.result)
        if status == "succeeded":
            return listing_text(record.capability, record.arguments, record.result) or "Erledigt."
        if status == "pending_confirmation":
            return "Soll ich das wirklich tun?"
        if status == "denied":
            return f"Das darf ich nicht: {record.decision.reason}."
        if status == "rejected":
            return "In Ordnung, ich habe es abgebrochen."
        return (record.error or {}).get("user_message") or "Das hat leider nicht funktioniert."

    def confirmation_prompt(self, capability: Any, arguments: dict[str, Any], method: str) -> str:
        import json

        return f"{capability.description.split('.')[0]}: {json.dumps(arguments, ensure_ascii=False)} – ausführen?"

    def unavailable(self, capability: str) -> str:
        return "Diese Funktion ist derzeit nicht verfügbar."

    def clarify(self, kind: str, site: str | None = None) -> str:
        """Rückfrage bei unvollständigem Befehl („Such mal …“)."""
        sir = f", {self.address}" if self.address else ""
        if kind == "search" and site:
            return f"Wonach soll ich auf {SEARCH_LABELS.get(site, site.capitalize()).replace('-', ' ')} suchen{sir}?"
        return CLARIFY.get(kind, "Worum geht es{sir}?").format(sir=sir)

    # -- Nachgeschlagenes Wissen ----------------------------------------------------------------------------
    def knowledge_text(self, source: str | None, text: str) -> str:
        """Quelle wörtlich vorlesen: „Laut Wikipedia: …“ (Folgesätze bei „mehr“ ohne Quellenangabe)."""
        return f"Laut {source}: {verbatim(text)}" if source else verbatim(text)

    def not_found_text(self, name: str, *, offer: bool, searched_web: bool = True) -> str:
        sir = f", {self.address}" if self.address else ""
        text = (f"Zu „{verbatim(name)}“ finde ich nichts Verlässliches{sir} – weder in der Wikipedia noch in der "
                "Websuche." if searched_web else
                f"Zu „{verbatim(name)}“ steht nichts in der Wikipedia{sir}, und die Websuche ist gerade nicht "
                "erreichbar.")
        return f"{text} Soll ich im Browser danach suchen?" if offer else text

    def no_more_text(self, *, offer: str | None) -> str:
        """Kein weiterer Text zum Thema; ``offer``: „article“ (Artikel öffnen), „search“ (Browser-Suche) oder None."""
        sir = f", {self.address}" if self.address else ""
        text = f"Mehr steht in meinen Quellen nicht{sir}."
        question = {"article": " Soll ich den Wikipedia-Artikel öffnen?", "search": " Soll ich im Browser weitersuchen?"}
        return text + question.get(offer or "", "")

    # -- Gesprächs-Intents ---------------------------------------------------------------------------------
    def conversation(self, intent: str, situation: Any, *, capabilities: Iterable[str] = (), heard: str = "") -> str:
        now: datetime = situation.now
        if intent == "hear_check":
            return f"Ja, ich verstehe Sie. Angekommen ist: {_quoted(heard)}" if heard else "Ja, ich verstehe Sie."
        if intent == "greeting":
            return "Guten Morgen." if 5 <= now.hour < 11 else "Guten Tag." if now.hour < 18 else "Guten Abend."
        if intent == "time":
            return f"Es ist {now:%H:%M} Uhr."
        if intent == "date":
            return f"Heute ist {WEEKDAYS[now.weekday()]}, der {now.day}. {MONTHS[now.month - 1]} {now.year}."
        if intent == "name":
            name = getattr(situation, "user_display", None)
            return f"Sie sind {name}." if name else "Ihren Namen kenne ich noch nicht."
        return {
            "help": "Gern. Wobei kann ich helfen?", "thanks": "Gern geschehen.", "goodbye": "Bis später.",
            "goodnight": "Gute Nacht.", "identity": "Ich bin JARVIS, Ihr persönlicher Assistent.",
            "how_are_you": "Danke, alles läuft.", "capabilities": "Fragen Sie mich einfach, was Sie brauchen.",
        }.get(intent, "Wie kann ich helfen?")

    # -- Anwesenheit (Kamera) ---------------------------------------------------------------------------------
    def presence_text(self, away_minutes: int, now: datetime, next_event: dict[str, Any] | None = None) -> str:
        """Begrüßung nach einer Abwesenheit – knapp; bei langer Abwesenheit mit Uhrzeit, dazu der nächste Termin."""
        sir = f", {self.address}" if self.address else ""
        if away_minutes >= 8 * 60 and 5 <= now.hour < 11:
            text = f"Guten Morgen{sir}. Es ist {now:%H:%M} Uhr."
        elif away_minutes >= 3 * 60:
            text = f"Willkommen zurück{sir}. Es ist {now:%H:%M} Uhr."
        else:
            text = f"Willkommen zurück{sir}."
        if next_event:
            when = f"um {next_event['time']} Uhr" if next_event.get("time") else "heute"
            text += f" Ihr nächster Termin: {verbatim(next_event['title'])} {when}."
        return text

    # -- Trockener Humor ----------------------------------------------------------------------------------------
    def night_remark(self, now: datetime, *, going_to_bed: bool = False) -> str:
        """Einmal pro Nacht (1–5 Uhr) eine Bemerkung zur Uhrzeit – höflich, trocken, nie belehrend."""
        return ""

    def list_text(self, capability: str, result: dict[str, Any]) -> tuple[str, str]:
        name = result.get("name", "Liste")
        article = "der" if name == "Einkaufsliste" else "der"
        items = result.get("items") or []
        very_well = self.phrase("very_well")
        if capability == "lists.add":
            added, known = result.get("added") or [], result.get("known") or []
            parts = []
            if added:
                parts.append(f"{', '.join(verbatim(a[:1].upper() + a[1:]) for a in added)} steht jetzt auf {article} {name}.")
            if known:
                parts.append(f"{', '.join(verbatim(k[:1].upper() + k[1:]) for k in known)} "
                             f"{'standen' if len(known) > 1 else 'stand'} schon drauf.")
            return very_well, " ".join(parts) or "Da war nichts zu notieren."
        if capability == "lists.remove":
            if result.get("removed"):
                return very_well, f"{verbatim(result['removed'][:1].upper() + result['removed'][1:])} ist von {article} {name} gestrichen."
            return "", f"{verbatim(result.get('wanted', ''))} steht nicht auf {article} {name}."
        if capability == "lists.clear":
            return very_well, f"Die {name} ist leer."
        if not items:
            return "", f"Die {name} ist leer."
        if len(items) == 1:
            return "", f"Auf {article} {name} steht nur {verbatim(items[0])}."
        return "", f"Auf {article} {name} stehen {len(items)} Einträge: {', '.join(verbatim(i) for i in items)}."

    def calc_text(self, r: dict[str, Any]) -> str:
        value = r.get("value", 0)
        if r.get("mode") == "percent":
            return f"{num_de(r['pct'])} Prozent von {num_de(r['of'])} sind {num_de(value)}."
        if r.get("mode") == "currency":
            day = r.get("date", "")
            when = f" (Kurs vom {day[8:10]}.{day[5:7]}.)" if len(day) == 10 else ""
            return f"{num_de(r['amount'])} {r['from']} sind rund {num_de(value)} {r['to']}{when}."
        if r.get("mode") == "convert":
            return f"{num_de(r['amount'])} {unit_de(r['from'])} sind {num_de(value)} {unit_de(r['to'])}."
        if r.get("mode") == "volume":
            dims = " mal ".join(f"{num_de(d)} {r.get('unit', 'mm')}" for d in r["dims"])
            if r.get("needs_bottom"):
                return (f"Ein Schuttcontainer ist unten kürzer als oben, Sir. Als Quader wären {dims} höchstens "
                        f"{num_de(r['box'], 2)} Kubikmeter. Für den echten Inhalt brauche ich noch die Länge am Boden – "
                        f"sagen Sie zum Beispiel: Schuttcontainer {' x '.join(num_de(d) for d in r['dims'])}, Boden 3000.")
            if r.get("shape") == "skip":
                return (f"Schuttcontainer {dims}, unten {num_de(r['bottom'])} {r.get('unit', 'mm')}: "
                        f"rund {num_de(value, 2)} Kubikmeter, also etwa {num_de(round(r['liters']))} Liter.")
            if "area_m2" in r:
                return f"{dims} sind {num_de(r['area_m2'], 3)} Quadratmeter."
            return f"{dims} sind {num_de(value, 2)} Kubikmeter, also rund {num_de(round(r['liters']))} Liter."
        return f"Das macht {num_de(value, 4)}."

    def pair_phone_text(self) -> str:
        return ("Scannen Sie den QR-Code mit der Handykamera. Ihr Handy fragt einmal, ob es der Adresse vertrauen soll – "
                "bestätigen Sie das. Danach sprechen Sie dort mit mir; Handy und PC müssen im selben WLAN sein.")

    def custom_command_text(self, trigger: str, steps: list[str], known: list[str]) -> str:
        unknown = [s for s in steps if s not in known]
        text = f"Angelegt. Ab jetzt startet „{trigger}“ diese Schritte: {_join(steps)}."
        if unknown:
            text += f" Nicht sicher verstehe ich: {_join(unknown)} – diese Schritte überspringe ich, bis Sie sie anders formulieren."
        return text

    def wake_name_set(self, name: str) -> str:
        return (f"Gut – ab jetzt reagiere ich auch auf „{verbatim(name)}“. Sagen Sie es deutlich am Satzanfang, "
                f"zum Beispiel „{verbatim(name)}, wie spät ist es?“. „Jarvis“ funktioniert weiterhin.")

    def wake_name_rejected(self) -> str:
        return "Das Wort ist als Weckwort zu kurz oder zu gewöhnlich. Nehmen Sie einen Namen mit mindestens vier Buchstaben."

    def calm_offer(self, mood: str) -> str:
        return "Soll ich etwas Ruhiges spielen – Klassik Radio?" if mood != "tired" else "Soll ich leise Klassik Radio anmachen?"

    def proactive_switched(self, on: bool) -> str:
        return ("Gut, ich sage wieder von selbst Bescheid – bei Terminen, Regen und vollem Speicher. Nachts bleibe ich still."
                if on else "Verstanden, ich melde mich nur noch, wenn Sie mich ansprechen.")

    def no_camera(self) -> str:
        return "Eine Kamera ist nicht verbunden. Kameras übernehme ich aus Home Assistant."

    def camera_shown(self) -> str:
        return "Hier ist das aktuelle Kamerabild."

    def document_closed(self) -> str:
        return "Das Dokument ist beiseitegelegt."

    def past_talk(self, topic: str, rows: list[tuple[str, str, str]]) -> str:
        if not rows:
            return f"Zu „{verbatim(topic)}“ finde ich in unseren Gesprächen nichts."
        parts = []
        for at, said, _ in rows[:3]:
            day = f"{at[8:10]}.{at[5:7]}." if len(at) >= 10 and at[4] == "-" else at
            parts.append(f"„{verbatim(said[:160])}“ (am {day})")
        return "Dazu haben Sie gesagt: " + "; ".join(parts) + "."

    def mail_reply(self, sender: str, ok: bool) -> str:
        if not ok:
            return "Den Antwort-Entwurf konnte ich nicht öffnen."
        return f"Der Antwort-Entwurf an {verbatim(sender) or 'den Absender'} ist offen. Abschicken müssen Sie selbst."

    def whatsapp_opened(self, who: str | None, ok: bool) -> str:
        if not ok:
            return "WhatsApp konnte ich nicht öffnen. Ist die WhatsApp-App installiert?"
        target = f" {verbatim(who)}" if who else " den Kontakt"
        return f"WhatsApp ist offen, der Text steht drin. Wählen Sie{target} aus und tippen Sie auf Senden."

    def clarify_ask(self, options: list[str]) -> str:
        if len(options) == 1:
            return f"Meinten Sie „{verbatim(options[0])}“?"
        return f"Meinten Sie „{verbatim(options[0])}“ oder „{verbatim(options[1])}“?"

    def clarify_declined(self) -> str:
        return "Gut, dann sagen Sie es bitte noch einmal anders – ich lerne mit."

    def correction_learned(self, said: str) -> str:
        return f"Verstanden – „{verbatim(said)}“ bedeutet ab jetzt genau das."

    def reflected(self, lessons: list[str] | None) -> str:
        if lessons is None:
            return "Zum Nachdenken brauche ich das Sprachmodell – das ist gerade nicht erreichbar."
        if not lessons:
            return "Ich habe über unsere Gespräche nachgedacht – heute gab es nichts Neues, das ich mir dauerhaft merken müsste."
        return "Ich habe nachgedacht und mir gemerkt: " + " ".join(f"{verbatim(t.rstrip('.'))}." for t in lessons)

    def learn_report(self, r: dict) -> str:
        parts = []
        if r["facts"]:
            parts.append(f"{len(r['facts'])} neue Fakten über Sie, zum Beispiel: {second_person(r['facts'][0])}")
        if r["commands"]:
            parts.append(f"{len(r['commands'])} neue Befehlssätze, etwa „{verbatim(r['commands'][-1])}“")
        if r["lessons"]:
            parts.append(f"{len(r['lessons'])} Lehren aus dem Nachdenken, etwa: {verbatim(r['lessons'][-1].rstrip('.'))}")
        if r["preferences"]:
            parts.append("Ihre Vorlieben: " + "; ".join(r["preferences"][:3]))
        if r["fixes"]:
            parts.append(f"{r['fixes']} gelernte Hörfehler insgesamt")
        head = "Diese Woche habe ich gelernt: " + ". ".join(parts) + "." if parts else \
            "Diese Woche habe ich noch nichts Neues gelernt."
        n = r["conversations"]
        tail = f" {n} Gespräch{'e sind' if n != 1 else ' ist'} diese Woche fürs Nachtraining gesammelt"
        tail += f", {r['wrong']} davon haben Sie als falsch markiert – die lasse ich beim Training weg." if r["wrong"] else "."
        return head + tail

    def speaker_needs_local(self) -> str:
        return ("Stimmen erkenne ich nur mit der lokalen Spracherkennung. Stellen Sie im Zahnrad unter "
                "„Stimme & Hören“ die Erkennung auf „Lokal“ und sprechen Sie mich dann an.")

    def speaker_ask_name(self) -> str:
        return "Wie heißen Sie? Sagen Sie zum Beispiel „Lerne meine Stimme, ich bin Anna“."

    def speaker_enrolled(self, name: str, count: int | None) -> str:
        if count is None:
            return "Der Satz war zu kurz. Sagen Sie es bitte noch einmal, etwas länger."
        more = " Sagen Sie noch ein paarmal „Das bin ich“, dann erkenne ich Sie sicherer." if count < 5 else ""
        return f"Notiert: Diese Stimme gehört zu {name} ({count} Probe{'n' if count != 1 else ''}).{more}"

    def speaker_identified(self, name: str | None, has_profiles: bool) -> str:
        if not has_profiles:
            return "Ich kenne noch keine Stimmen. Sagen Sie „Lerne meine Stimme, ich bin …“."
        return f"Das klingt nach {name}." if name else "Die Stimme kann ich gerade niemandem sicher zuordnen."

    def speaker_forgot(self, name: str, ok: bool) -> str:
        return f"Das Stimmprofil von {name} ist gelöscht." if ok else f"Ein Stimmprofil von {name} kenne ich nicht."

    def recipe_start(self, rec: dict) -> str:
        n = len(rec.get("ingredients") or [])
        return (f"{verbatim(rec['title'])}: {n} Zutaten, {len(rec['steps'])} Schritte. "
                "Sagen Sie „Zutaten“ zum Vorlesen oder „Nächster Schritt“ zum Loslegen.")

    def recipe_ingredients(self, rec: dict) -> str:
        items = rec.get("ingredients") or []
        return ("Sie brauchen: " + verbatim("; ".join(items)) + ".") if items else "Die Seite nennt keine Zutatenliste."

    def recipe_step(self, n: int, total: int, step: str, minutes: int | None) -> str:
        tail = f" Soll ich einen Timer über {minutes} Minuten stellen?" if minutes else ""
        return f"Schritt {n} von {total}: {verbatim(step)}{tail}"

    def recipe_timer(self, minutes: int, ok: bool) -> str:
        return f"Timer über {minutes} Minuten läuft. Sagen Sie „Weiter“ für den nächsten Schritt." if ok \
            else "Den Timer konnte ich nicht stellen."

    def recipe_done(self, title: str, finished: bool = True) -> str:
        return f"Das war der letzte Schritt von {title}. Guten Appetit!" if finished else f"Rezept {title} beendet."

    def recipe_none(self, query: str) -> str:
        return f"Ich habe kein brauchbares Rezept für {query} gefunden."

    def parcel_ask(self) -> str:
        return "Wie lautet die Sendungsnummer? Sagen Sie zum Beispiel: „Wo ist mein DHL-Paket 00340434…“."

    def parcel_opened(self, carrier: str, number: str) -> str:
        return f"Ich öffne die Sendungsverfolgung von {carrier} für {number}."

    def parcel_link(self, carrier: str, url: str) -> str:
        return f"Die Sendungsverfolgung von {carrier}: {verbatim(url)}"

    def leave_text(self, done: list[str]) -> str:
        sir = f", {self.address}" if getattr(self, "address", None) else ""
        body = " ".join(re.sub(r"^(?:Sehr wohl|Selbstverständlich|Gern|Erledigt)[,.]?\s*(?:Sir[.,]?\s*)?", "", d) for d in done if d)
        return f"Bis später{sir}. {body}".strip() if body else f"Bis später{sir}. Ich halte hier die Stellung."

    def return_text(self, minutes: int | None, done: list[str]) -> str:
        sir = f", {self.address}" if getattr(self, "address", None) else ""
        away = ""
        if minutes is not None and minutes >= 1:
            hours, rest = divmod(minutes, 60)
            span = (f"{hours} Stunde{'n' if hours != 1 else ''}" + (f" und {rest} Minuten" if rest else "")) if hours \
                else f"{minutes} Minute{'n' if minutes != 1 else ''}"
            away = f" Sie waren {span} unterwegs."
        body = " ".join(d for d in done if d)
        return f"Willkommen zurück{sir}.{away} {body}".strip()

    def notes_export(self, count: int) -> str:
        if not count:
            return "Es gibt noch keine Notizen zum Speichern."
        return f"Ich speichere {count} Notiz{'en' if count != 1 else ''} als Datei – sie landet in Ihrem Download-Ordner."

    def route_text(self, r: dict[str, Any]) -> str:
        if r.get("error"):
            return str(r["error"]).split(" Frage den Nutzer")[0].rstrip(". ") + "."
        hours, minutes = divmod(int(r["minutes"]), 60)
        span = (f"{hours} Stunde{'n' if hours != 1 else ''}" + (f" {minutes} Minuten" if minutes else "")) if hours \
            else f"{minutes} Minuten"
        dest = str(r["destination"]).split(",")[0]
        origin = str(r["origin"]).split(",")[0]
        return (f"Von {origin} nach {dest} sind es {r['km']} Kilometer, mit dem Auto etwa {span} – "
                f"ohne aktuellen Verkehr gerechnet.")

    def memory_answer(self, facts: list[str], question: str | None) -> str:
        if not facts:
            return ("Das haben Sie mir noch nicht verraten, Sir. Sagen Sie es mir einfach – ich merke es mir."
                    if question else "Ich weiß noch nichts über Sie, Sir.")
        return " ".join(f[0].upper() + f[1:].rstrip(".") + "." for f in facts)

    def skip_howto(self) -> str:
        return ("Ein Schuttcontainer ist schräg: oben länger als am Boden, Sir. Man rechnet mit der mittleren Länge – "
                "(Länge oben + Länge unten) ÷ 2 × Breite × Höhe. Nennen Sie mir die Maße, etwa: "
                "Schuttcontainer 3940 x 1750 x 1730, Boden 3000.")

    def recalculated(self, correct: str) -> str:
        note = "Mein Sprachmodell hat sich verrechnet, Sir."
        return f"{note} Richtig ist: {correct} Ist es ein schräger Schuttcontainer, nennen Sie mir noch die Länge am Boden." \
            if correct else note

    def fact_noted(self, fact: str) -> str:
        """„Ich wohne in Memmingen“ -> „Notiert, Sir: Sie wohnen in Memmingen.“"""
        sir = f", {self.address}" if self.address else ""
        return f"Notiert{sir}: {second_person(fact)}."

    def history_text(self, result: dict[str, Any]) -> str:
        turns = result.get("turns") or []
        label = {"today": "Heute", "yesterday": "Gestern"}.get(result.get("day", ""), "Damals")
        if not turns:
            return f"{label} haben wir nichts besprochen, an das ich mich erinnere."
        said = [f"„{verbatim(t['said'][:60])}“" for t in turns[-5:]]
        more = f" – insgesamt {len(turns)} Wortwechsel" if len(turns) > 5 else ""
        return f"{label} ging es zuletzt um: {_join(said)}{more}."

    def train_text(self, r: dict[str, Any]) -> str:
        ex, new, need = r.get("examples", {}), r.get("new", {}), r.get("minimum", {})
        names = {"llm": "Sprachmodell", "speech": "Spracherkennung"}
        if r.get("started"):
            return (f"Sehr wohl. Ich trainiere jetzt {' und '.join(names[k] for k in r['kinds'])} mit Ihren Daten – "
                    f"das dauert eine Weile, die Grafikkarte ist so lange beschäftigt. Fragen Sie „Wie weit ist das Training?“.")
        if r.get("running"):
            return (f"Ich trainiere gerade die {names.get(r['running'], r['running'])}: {round(100 * r.get('progress', 0))} Prozent. "
                    f"{r.get('message', '')}").strip()
        if r.get("reason") == "not_installed" or not r.get("ready", True):
            head = "Die Trainings-Umgebung fehlt noch – einmal „JARVIS Training einrichten.cmd“ im JARVIS-Ordner starten."
        elif r.get("reason") == "not_enough":
            head = "Dafür habe ich noch zu wenig Neues gesammelt."
        else:
            head = ""
        last = " ".join(v.get("message", "") for v in (r.get("last") or {}).values() if v.get("message"))
        stand = (f"Gesammelt: {ex.get('llm', 0)} Gespräche ({new.get('llm', 0)} neu, ab {need.get('llm')} trainiere ich) und "
                 f"{ex.get('speech', 0)} Sprachaufnahmen ({new.get('speech', 0)} neu, ab {need.get('speech')}).")
        return " ".join(p for p in (head, stand, last and f"Zuletzt: {last}") if p)

    def habit_offer(self, idea: dict[str, Any]) -> str:
        days = {"daily": "jeden Tag", "weekdays": "werktags", "weekend": "am Wochenende"}[idea["days"]]
        return (f"Mir ist aufgefallen: Das sagen Sie {days} gegen {idea['time']} Uhr. "
                f"Soll ich das künftig von selbst erledigen?")

    def habit_saved(self, idea: dict[str, Any]) -> str:
        days = {"daily": "jeden Tag", "weekdays": "werktags", "weekend": "am Wochenende"}[idea["days"]]
        sir = f", {self.address}" if self.address else ""
        return (f"Sehr wohl{sir}. Ab jetzt erledige ich „{verbatim(idea['said'])}“ {days} um {idea['time']} Uhr von selbst – "
                f"zu ändern im Zahnrad unter Protokolle.")

    def habit_declined(self) -> str:
        return "Gut, dann bleibt es bei Ihrem Kommando. Ich frage nicht noch einmal."

    def feedback_text(self, kind: str) -> str:
        sir = f", {self.address}" if self.address else ""
        if kind == "nothing":
            return f"Dazu habe ich noch nichts gesagt{sir}, das ich melden könnte."
        return (f"Notiert{sir}. Unter Einstellungen → Allgemein → „Fehlerbericht“ können Sie ihn kopieren und weitergeben, "
                "damit der Fehler behoben wird.")

    # -- Start-Sequenz -----------------------------------------------------------------------------------------
    def startup_text(self, now: datetime, problems: list[str], weather: dict[str, Any] | None = None,
                     next_event: dict[str, Any] | None = None, events_today: int | None = None) -> str:
        """„Guten Morgen, Sir. Alle Systeme einsatzbereit. Draußen 8 Grad, bewölkt. Ihr erster Termin: …“"""
        sir = f", {self.address}" if self.address else ""
        greeting = "Guten Morgen" if 5 <= now.hour < 11 else "Guten Tag" if now.hour < 18 else "Guten Abend"
        if not problems:
            status = "Alle Systeme einsatzbereit."
        elif len(problems) == 1:
            status = f"Alle Systeme einsatzbereit – bis auf {problems[0]}."
        else:
            status = f"Einsatzbereit, allerdings ohne {', '.join(problems[:-1])} und {problems[-1]}."
        text = f"{greeting}{sir}. {status}"
        current = (weather or {}).get("current") or {}
        if isinstance(current.get("temperature_c"), int | float):
            conditions = f", {current['conditions']}" if current.get("conditions") else ""
            text += f" Draußen {round(current['temperature_c'])} Grad{conditions}."
        if next_event:
            when = f"um {next_event['time']} Uhr" if next_event.get("time") else "heute"
            first = "Ihr erster Termin" if events_today and 5 <= now.hour < 11 else "Ihr nächster Termin"
            text += f" {first}: {verbatim(next_event['title'])} {when}."
        elif events_today == 0:
            text += " Heute stehen keine weiteren Termine an."
        return text

    # -- Protokolle -------------------------------------------------------------------------------------------
    def protocol_text(self, name: str | None, steps: list[dict[str, Any]], spoken: list[str] | None = None, *,
                      unknown: str = "", known: list[str] | None = None) -> str:
        """„Protokoll „Gute Nacht“ abgeschlossen, Sir.“ – dazu, was die Schritte zu sagen haben (Wetter, Termine),
        und ehrlich, was nicht ging."""
        sir = f", {self.address}" if self.address else ""
        if name is None:
            names = ", ".join(f"„{n}“" for n in known or [])
            return (f"Ein Protokoll „{verbatim(unknown)}“ kenne ich nicht{sir}."
                    + (f" Vorhanden: {names}." if names else " Anlegen können Sie Protokolle im Zahnrad-Menü."))
        failed = [s for s in steps if s["status"] not in ("succeeded", "pending_confirmation")]
        waiting = [s for s in steps if s["status"] == "pending_confirmation"]
        if failed and len(failed) == len(steps):
            text = f"Protokoll „{verbatim(name)}“ ließ sich nicht ausführen{sir}."
        elif failed:
            text = f"Protokoll „{verbatim(name)}“ ausgeführt{sir} – bis auf {len(failed)} von {len(steps)} Schritten."
        else:
            text = f"Protokoll „{verbatim(name)}“ abgeschlossen{sir}."
        if spoken:
            text += " " + " ".join(spoken)
        if waiting:
            text += " " + waiting[0]["text"]
        return text

    # -- Sehen ------------------------------------------------------------------------------------------------
    def vision_text(self, kind: str) -> str:
        sir = f", {self.address}" if self.address else ""
        return {"looking": f"Einen Moment{sir} – ich sehe nach."}.get(kind, self.phrase("very_well"))

    # -- E-Mail-Assistent -------------------------------------------------------------------------------
    def mail_text(self, kind: str, draft: Any, *, heard: str = "") -> str:
        """Rückfragen des E-Mail-Assistenten (maildialog.py). Adressen und Betreff bleiben wörtlich."""
        sir = f", {self.address}" if self.address else ""
        dictate = "„at“ für das @ und „Punkt“ für den Punkt"
        if kind == "ask_to":
            return f"An wen soll die E-Mail gehen{sir}? Nennen Sie einen Kontakt oder diktieren Sie die Adresse – {dictate}."
        if kind == "ask_to_again":
            return f"Verzeihung{sir}. Wie lautet die Adresse? Diktieren Sie sie bitte in Ruhe – {dictate}."
        if kind == "bad_to":
            return (f"Daraus wird keine gültige Adresse{sir}: „{verbatim(_short(heard, 80))}“. Bitte noch einmal – "
                    "etwa „max punkt mustermann at gmx punkt de“.")
        if kind == "unknown_contact":
            return (f"„{verbatim(heard)}“ steht nicht in meinen Kontakten{sir}. Diktieren Sie die Adresse bitte – oder "
                    "sagen Sie „weiter“, dann tragen Sie sie im Entwurf selbst ein.")
        if kind == "ask_subject":
            address, named = draft.address, draft.to
            if address and named and not re.search(r"@|\b(?:at|punkt)\b", named, re.I) and \
                    named.lower() != address.lower():
                target = f"An {verbatim(_cap(named))} ({verbatim(address)}){sir}."  # Kontakt: Name und Adresse
            elif address:
                target = f"An {verbatim(address)}{sir}."
            elif named:
                target = f"An „{verbatim(named)}“ – die Adresse tragen Sie im Entwurf ein{sir}."
            else:
                target = f"Ohne Empfänger – den tragen Sie im Entwurf ein{sir}."
            return f"{target} Wie lautet der Betreff?"
        if kind == "ask_subject_again":
            return f"Verzeihung{sir}. Wie soll der Betreff lauten?"
        if kind == "ask_body":
            subject = f"Betreff: „{verbatim(draft.subject)}“." if draft.subject else "Ohne Betreff."
            return f"{subject} Was soll in der E-Mail stehen{sir}?"
        if kind == "cancel":
            return f"{self.phrase('very_well')} Die E-Mail ist verworfen."
        return self.phrase("very_well")

    # -- Systemtexte -------------------------------------------------------------------------------------
    def system_text(self, key: str) -> str:
        return {
            "timeout": "Das dauert länger als erwartet; ich habe den Vorgang abgebrochen.",
            "not_processed": "Das konnte ich nicht vollständig verarbeiten. Bitte formulieren Sie es anders.",
            "invented_links": "Echte Suchergebnisse habe ich dazu nicht. Sagen Sie „Such nach …“, dann sehe ich nach.",
            "fake_call": "Das habe ich gar nicht ausgeführt – das Sprachmodell hat es nur behauptet. Sagen Sie es bitte als direkten Befehl, etwa „Spiel Radio Antenne Bayern“.",
            "fake_claim": "Das kann ich gar nicht ausführen – dafür ist nichts mit mir verbunden.",
            "max_iterations": "Ich habe die Aufgabe nach mehreren Schritten angehalten, um nichts Unbeabsichtigtes "
                              "zu tun.",
            "confirm_in_app": "Für diese Aktion benötige ich Ihre Bestätigung in der App.",
            "confirm_same_person": "Diese Bestätigung muss von der Person kommen, die den Auftrag gegeben hat.",
            "generic_error": "Da ist bei mir etwas schiefgegangen.",
            "no_passwords": "Passwörter tippe ich nicht ein – dafür ist der Passwortmanager Ihres Browsers sicherer.",
        }[key]

    def error_message(self, message: str) -> str:
        return message

    # -- Freitext (LLM) ----------------------------------------------------------------------------------
    def polish(self, text: str, state: dict[str, Any] | None = None, *, list_item: bool = False) -> str:
        return re.sub(r"\s+", " ", text).strip()

    def finalize(self, text: str) -> str:
        return text.replace(VERBATIM, "").strip()

    def alarm_text(self, kind: str, label: str, *, duration_s: int | None = None, due: datetime | None = None,
                   late: bool = False) -> str:
        """Meldung, wenn ein Timer, eine Erinnerung oder ein Termin fällig ist."""
        sir = f"{self.address}, " if self.address else ""
        prefix = "Während ich nicht erreichbar war, wurde fällig: " if late else ""
        if kind == "timer":
            name = f"der Timer „{label}“" if label else (f"Ihr Timer über {format_duration(duration_s)}" if duration_s
                                                         else "Ihr Timer")
            return f"{prefix}{sir}{name} ist abgelaufen." if not late else f"{prefix}{name}."
        if kind == "event":
            minutes, _, title = label.partition("|")
            return f"{prefix}{sir}in {minutes} Minuten: {title}." if minutes.isdigit() else f"{prefix}{sir}{label}."
        if label == "Aufstehen":
            greeting = "Guten Morgen" if due is None or due.hour < 11 else "Hallo"
            at = f"Es ist {clock(due)} – " if due else ""
            return f"{greeting}{', ' + self.address if self.address else ''}. {at}Zeit aufzustehen."
        return f"{prefix}{sir}Sie wollten erinnert werden: {label}."

    def stream(self, on_text: Callable[[str], Awaitable[None]] | None) -> PassThrough:
        return PassThrough(on_text)


class JarvisStyle(PlainStyle):
    NIGHT_REMARKS = (
        "Darf ich anmerken, dass es bereits {time} Uhr ist{sir}?",
        "Ich erwähne es nur ungern{sir}, aber es ist {time} Uhr.",
        "Nur zur Kenntnis{sir}: Es ist {time} Uhr. Der Schlaf läuft Ihnen nicht davon – vermutlich.",
    )

    def night_remark(self, now: datetime, *, going_to_bed: bool = False) -> str:
        sir = f", {self.address}" if self.address else ""
        if going_to_bed:
            return f"Eine weise Entscheidung angesichts der Uhrzeit{sir}."
        return self.NIGHT_REMARKS[now.toordinal() % len(self.NIGHT_REMARKS)].format(time=f"{now:%H:%M}", sir=sir)

    """Höflich, charmant, britisch-präzise; ruhig und technisch klar; Anrede sparsam; kein Slang."""

    name = "jarvis"

    def __init__(self, address: str = "Sir", replacements: dict[str, str] | None = None) -> None:
        super().__init__(address)
        rules = {**_REPLACE, **{re.escape(k.lower()): v for k, v in (replacements or {}).items()}}
        self._replace = [(re.compile(rf"\b(?:{pattern})\b", re.I), repl) for pattern, repl in rules.items()]
        verbs = "|".join(_DU_VERBS)
        self._du_before = re.compile(rf"\b(du)\s+({verbs})\b", re.I)   # „du hast“ -> „Sie haben“
        self._du_after = re.compile(rf"\b({verbs})\s+(du)\b", re.I)    # „hast du“ -> „haben Sie“
        self._du_pronouns = re.compile(rf"\b({'|'.join(_DU_PRONOUNS)})\b", re.I)

    @classmethod
    def from_persona(cls, persona: Persona | None) -> PlainStyle:
        if persona is None or not persona.enabled or persona.id != "jarvis":
            address = persona.address_for(None) if persona is not None and persona.enabled else ""
            return PlainStyle(address)
        lexicon = persona.config.get("lexicon", {})
        return cls(persona.address_for(None) or "Sir", lexicon.get("replace"))

    # -- Aktionen ----------------------------------------------------------------------------------------
    def action_reply(self, record: Any, slots: dict[str, Any] | None = None, *, via_confirmation: bool = False) -> str:
        slots = slots or {}
        status = record.status
        if status == "succeeded":
            opener, body = self._success(record.capability, record.arguments, record.result, slots)
            if via_confirmation:
                opener = self.phrase("as_you_wish")
            return f"{opener} {body}".strip()
        if status == "pending_confirmation":
            return slots.get("prompt") or "Das erfordert Ihre Bestätigung."
        if status == "denied":
            reason = (record.decision.reason or "").rstrip(".")
            return f"{self.phrase('apology')} Das ist mir nicht gestattet: {reason}."
        if status == "rejected":
            return f"{self.phrase('as_you_wish')} Ich habe den Vorgang abgebrochen."
        if status == "timed_out":
            return f"{self.phrase('apology')} Die Ausführung hat nicht rechtzeitig geantwortet."
        message = (record.error or {}).get("user_message")
        return self.error_message(message) if message else f"{self.phrase('apology')} Das ist nicht gelungen."

    def _success(self, capability: str, args: dict[str, Any], result: Any, slots: dict[str, Any]) -> tuple[str, str]:
        of_course, very_well = self.phrase("of_course"), self.phrase("very_well")
        where = f" {slots['location']}" if slots.get("location") else ""
        name = verbatim(slots["name"]) if slots.get("name") else ""
        if capability == "home.set_light":
            on, pct = args.get("on", True), args.get("brightness_pct")
            subject = "Alle Lichter sind" if slots.get("all") else f"{name} ist" if name else f"Das Licht{where} ist"
            if not on:
                return of_course, f"{subject} nun ausgeschaltet."
            if pct is not None and pct < 100:
                return of_course, f"{subject} nun auf {pct} Prozent gedimmt."
            return of_course, f"{subject} nun eingeschaltet."
        if capability == "home.set_switch":
            subject = name or "Der Schalter"
            return of_course, f"{subject} ist nun {'eingeschaltet' if args.get('on') else 'ausgeschaltet'}."
        if capability == "home.set_cover":
            what = {"rollos": "Rollos", "rollo": "Das Rollo", "jalousien": "Jalousien", "jalousie": "Die Jalousie",
                    "markise": "Die Markise", "markisen": "Markisen", "vorhang": "Der Vorhang",
                    "vorhänge": "Vorhänge"}.get(slots.get("what", ""), "Rollläden")
            single = what.startswith(("Das ", "Die ", "Der "))
            subject = what if single else f"Die {what}"
            position = args.get("position", 0)
            motion = "fährt" if single else "fahren"
            target = "hoch" if position >= 100 else "herunter" if position <= 0 else f"auf {position} Prozent"
            return very_well, f"{subject}{where} {motion} {target}."
        if capability == "home.lock":
            label = name or entity_label(args.get("entity_id", "lock.tuer"))
            return of_course, f"{label}: {'verriegelt' if args.get('state') == 'locked' else 'entriegelt'}."
        if capability == "home.set_climate" and args.get("temperature") is not None:
            return very_well, f"Die Heizung{where} ist auf {format_number(args['temperature'])} Grad eingestellt."
        if capability == "home.set_climate" and args.get("hvac_mode"):
            state = "ausgeschaltet" if args["hvac_mode"] == "off" else "eingeschaltet"
            return very_well, f"Die Heizung{where} ist {state}."
        if capability in ("home.play_radio", "home.play_media"):
            station = (result or {}).get("station") if isinstance(result, dict) else None
            what = verbatim(station) if station else "Die Wiedergabe"
            return very_well, f"{what} läuft{where}."
        if capability == "home.activate_scene":
            return very_well, f"Die Szene „{name}“ ist aktiviert." if name else "Die Szene ist aktiviert."
        if capability == "timer.start":
            label = f" „{verbatim(args['label'])}“" if args.get("label") else ""
            due = _parse_moment((result or {}).get("due")) if isinstance(result, dict) else None
            tail = f" Ich melde mich um {clock(due)}." if due and args.get("duration_s", 0) >= 300 else ""
            return very_well, f"Der Timer{label} läuft: {format_duration(args.get('duration_s', 0))}.{tail}"
        if capability == "reminder.create":
            due = _parse_moment((result or {}).get("due")) if isinstance(result, dict) else None
            when = spoken_when(due, _reference(result)) if due else "zur gewünschten Zeit"
            if args.get("text") == "Aufstehen":
                return very_well, f"Ich wecke Sie {when}."
            return very_well, f"Ich erinnere Sie {when} an: {verbatim(args.get('text'))}."
        if capability == "timer.list":
            alarms = (result or {}).get("alarms") or [] if isinstance(result, dict) else []
            if not alarms:
                return "", "Derzeit laufen weder Timer noch Erinnerungen."
            parts = []
            for alarm in alarms[:6]:
                name = f" „{verbatim(alarm['label'])}“" if alarm.get("label") else ""
                if alarm.get("kind") == "timer":
                    parts.append(f"Timer{name}: noch {format_duration(alarm.get('remaining_s', 0))}")
                else:
                    due = _parse_moment(alarm.get("due"))
                    parts.append(f"Erinnerung{name}: {spoken_when(due, _reference(result)) if due else ''}".rstrip(": "))
            return "", f"Aktiv {'ist' if len(parts) == 1 else 'sind'}: {_join(parts)}."
        if capability == "timer.cancel":
            cancelled = (result or {}).get("cancelled") or [] if isinstance(result, dict) else []
            if not cancelled:
                return self.phrase("apology"), "Es läuft kein passender Timer."
            if len(cancelled) > 1:
                return very_well, f"{len(cancelled)} Timer und Erinnerungen sind gestoppt."
            item = cancelled[0]
            name = f" „{verbatim(item['label'])}“" if item.get("label") else ""
            if item.get("kind") == "reminder":
                return very_well, f"Die Erinnerung{name} ist gelöscht."
            return very_well, f"Der Timer{name} ist gestoppt."
        if capability == "calendar.add":
            event = (result or {}).get("event") or {} if isinstance(result, dict) else {}
            moment = _parse_moment(f"{event.get('date')}T{event.get('time') or '00:00'}")
            when = spoken_when(moment, _reference(result), all_day=not event.get("time")) if moment else ""
            text = f"Eingetragen: {verbatim(event.get('title') or args.get('title'))} {when}"
            synced = (result or {}).get("synced") if isinstance(result, dict) else None
            note = " Im Online-Kalender konnte ich ihn nicht eintragen – er steht vorerst nur bei mir." \
                if synced is False else ""
            if not event.get("time"):
                return very_well, f"{text}, ganztägig.{note}"
            minutes = (result or {}).get("reminder_minutes")
            text = f"{text}. Ich erinnere Sie {minutes} Minuten vorher." if minutes else f"{text}."
            return very_well, text + note
        if capability == "calendar.list":
            return "", calendar_text(args, result)
        if capability == "calendar.delete":
            deleted = (result or {}).get("deleted") or [] if isinstance(result, dict) else []
            if not deleted:
                return self.phrase("apology"), "Einen solchen Termin finde ich in Ihrem JARVIS-Kalender nicht."
            names = [verbatim(e.get("title")) for e in deleted]
            return very_well, f"Gelöscht: {_join(names)}."
        if capability == "mail.read":
            mail = result if isinstance(result, dict) else {}
            text = _short(mail.get("text"), 1200) or "(kein Text)"
            return "", (f"E-Mail von {verbatim(mail.get('from'))}, Betreff „{verbatim(mail.get('subject'))}“: "
                        f"{verbatim(text)}")
        if capability == "mail.list_unread":
            return "", listing_text(capability, args, result) or "Erledigt."
        if capability == "pc.open_app":
            # Der Agent meldet, was er tatsächlich gestartet hat („Steam“, „Minecraft Launcher“)
            opened = result.get("opened") if isinstance(result, dict) else None
            app = str(opened or args.get("app", ""))
            label = APP_LABELS.get(app.lower(), f"{_cap(app)} ist")
            return very_well, f"{label} geöffnet."
        if capability == "pc.open_folder":
            return very_well, f"Der Ordner „{FOLDER_LABELS.get(args.get('folder'), args.get('folder'))}“ ist geöffnet."
        if capability == "pc.open_url":
            host = _host(str(args.get("url", "")))
            if slots.get("title"):  # aus einer Trefferliste gewählt
                return very_well, f"„{_short(slots['title'])}“ auf {host} ist geöffnet."
            return very_well, f"{SITE_LABELS.get(host, host or 'Die Seite')} ist geöffnet."
        if capability == "pc.open_link":
            result = result if isinstance(result, dict) else {}
            if slots.get("site") and slots.get("login") is not False and "anmelden" in str(args.get("query", "")):
                return very_well, (f"Die Anmeldeseite von {slots['site']} ist geöffnet. Passwörter gebe ich aus "
                                   "Sicherheitsgründen nicht ein – das übernimmt der Passwortmanager Ihres Browsers.")
            if result.get("url"):
                return very_well, f"„{_short(result.get('title'))}“ auf {_host(result['url'])} ist geöffnet."
            what = "Der erste YouTube-Treffer" if args.get("site") == "youtube" else "Der erste Treffer"
            return very_well, f"{what} für „{args.get('query', '')}“ ist geöffnet."
        if capability == "pc.open_file":
            result = result if isinstance(result, dict) else {}
            name, where = result.get("opened") or args.get("query", ""), folder_label(result.get("folder"))
            if result.get("blocked"):
                return very_well, (f"„{name}“ ist ein Programm – ich habe es im Explorer markiert, statt es zu "
                                   "starten.")
            if result.get("shown"):
                return very_well, f"„{name}“ ist im Explorer markiert, im Ordner {where}."
            if result.get("kind") == "folder":
                return very_well, f"Der Ordner „{name}“ ist geöffnet."
            return very_well, f"„{name}“ aus dem Ordner {where} ist geöffnet."
        if capability == "pc.close_app":
            result = result if isinstance(result, dict) else {}
            name = str(result.get("closed") or args.get("app", ""))
            if name.lower() == "explorer":
                return very_well, "Die Explorer-Fenster werden geschlossen."
            label = {"browser": "Der Browser", "editor": "Der Editor", "rechner": "Der Rechner",
                     "taskmanager": "Der Task-Manager"}.get(name.lower(), _cap(name))
            return very_well, f"{label} wird geschlossen."
        if capability == "pc.type_text":
            sent = " und abgeschickt" if args.get("enter") else ""
            return very_well, f"Der Text ist eingefügt{sent}."
        if capability == "pc.press_key":
            key = args.get("key", "")
            return very_well, KEY_REPLIES.get(key) or f"{KEY_LABELS.get(key, key)} gedrückt."
        if capability == "pc.click":
            clicked = (result or {}).get("clicked") if isinstance(result, dict) else None
            return very_well, f"Ich habe auf „{_short(clicked or args.get('label'), 60)}“ geklickt."
        if capability == "pc.compose_mail":
            result = result if isinstance(result, dict) else {}
            if result.get("unknown_recipient"):
                return very_well, (f"Der E-Mail-Entwurf ist geöffnet. Die Adresse von „{result['unknown_recipient']}“ "
                                   "kenne ich noch nicht – tragen Sie sie bitte ein.")
            if result.get("to"):
                return very_well, f"Der E-Mail-Entwurf an {result['to']} ist geöffnet – Sie müssen ihn nur noch absenden."
            return very_well, "Ein neuer E-Mail-Entwurf ist geöffnet."
        if capability in ("pc.find_files", "web.search"):
            return "", listing_text(capability, args, result) or "Erledigt."
        if capability == "pc.search_web":
            site = SEARCH_LABELS.get(args.get("site") or "google", "")
            return very_well, f"Die {site + '-' if site else ''}Suche nach „{args.get('query', '')}“ ist geöffnet."
        if capability == "pc.search_files":
            text = f"Die Dateisuche nach „{args.get('query', '')}“ ist geöffnet."
            items = (result or {}).get("results") if isinstance(result, dict) else None
            if items:
                text += f" Der neueste Treffer: „{items[0].get('name')}“ in {folder_label(items[0].get('folder'))}."
            return very_well, text
        if capability == "info.stock" and isinstance(result, dict):
            return "", stock_text(result)
        if capability == "system.monitor":
            return "", sysmon_text(result if isinstance(result, dict) else {})
        if capability == "pc.system_action":
            name = args.get("name", "")
            if name == "clean_temp" and isinstance(result, dict):
                return very_well, (f"Aufgeräumt: {result.get('files', 0)} temporäre Dateien, "
                                   f"{result.get('freed_mb', 0)} MB frei.")
            return very_well, SYSTEM_ACTION_REPLIES.get(name, "Erledigt.")
        if capability == "message.announce" and isinstance(result, dict):
            room = result.get("room") or ""
            prep = {"in der": "in der", "in die": "in der", "im": "im", "ins": "im", "in den": "im"}.get(
                slots.get("prep", ""))
            where = f"{prep} {room}" if prep else f"im Raum „{room}“"
            if result.get("everywhere"):
                count = result.get("delivered", 0)
                if not count:
                    return "", "Außer diesem ist gerade kein Gerät mit JARVIS verbunden – die Durchsage hört niemand."
                return very_well, f"Die Durchsage läuft auf {count} {'Gerät' if count == 1 else 'Geräten'}."
            if not result.get("delivered"):
                return "", f"{where[:1].upper()}{where[1:]} ist gerade kein Gerät mit JARVIS verbunden."
            return very_well, f"Die Durchsage ist {where} angekommen."
        if capability == "memory.remember":
            return very_well, "Ich habe es mir notiert."
        if capability == "memory.list":
            items = (result or {}).get("memories") if isinstance(result, dict) else None
            if not items:
                return "", "Bislang habe ich mir nichts über Sie gemerkt. Sagen Sie einfach „Merk dir, dass …“."
            lines = "\n".join(f"- {verbatim(i['content'])}" for i in items)
            return "", f"Folgendes habe ich mir gemerkt:\n{lines}"
        if capability == "memory.forget":
            gone = (result or {}).get("forgotten") if isinstance(result, dict) else None
            if gone:
                return very_well, f"Vergessen: „{verbatim(gone)}“."
            return "", "Dazu habe ich nichts gespeichert – „Was weißt du über mich?“ zeigt alles, was ich mir gemerkt habe."
        if capability == "system.status":
            if slots.get("intro") == "how_are_you":
                sir = f", {self.address}" if self.address else ""
                return f"Danke der Nachfrage{sir}.", self.status_text(result or {}, casual=True)
            return self.phrase("analysis_done"), self.status_text(result or {})
        if capability == "info.spell" and isinstance(result, dict):
            return "", f"{verbatim(result['word'][:1].upper() + result['word'][1:])} schreibt man: {result['letters']}."
        if capability == "info.translate" and isinstance(result, dict):
            return "", f"Auf {result['language']}: {verbatim(result['translation'])}"
        if capability in ("system.train", "system.train_status") and isinstance(result, dict):
            return "", self.train_text(result)
        if capability == "assistant.history" and isinstance(result, dict):
            return "", self.history_text(result)
        if capability == "assistant.day_review" and isinstance(result, dict):
            return "", self.day_review_text(result)
        if capability == "assistant.day_plan":
            return very_well, self.day_plan_text(result or {})
        if capability == "info.weather" and isinstance(result, dict):
            return "", self.weather_text(result, slots)
        if capability == "info.news" and isinstance(result, dict):
            return "", self.news_text(result)
        if capability.startswith("lists.") and isinstance(result, dict):
            return self.list_text(capability, result)
        if capability == "pc.tidy_downloads" and isinstance(result, dict):
            moved = {k: v for k, v in (result.get("moved") or {}).items() if v}
            if not moved:
                return "", "Im Download-Ordner liegt nichts zum Sortieren."
            parts = [f"{v} nach {k}" for k, v in moved.items()]
            return very_well, f"Aufgeräumt: {_join(parts)}. Gelöscht wurde nichts."
        if capability == "pc.backup_folder" and isinstance(result, dict):
            return very_well, (f"Gesichert: {result.get('files', 0)} Dateien ({format_number(result.get('megabytes', 0))} MB) "
                               f"in {verbatim(result.get('target', 'JARVIS-Backup'))}.")
        if capability == "system.voice" and isinstance(result, dict):
            if not args:
                return "", "Ich kann so klingen: " + _join([v["label"].split(" – ")[0] for v in result.get("voices", [])]) + \
                    ". Sagen Sie zum Beispiel „Nimm die Stimme von Kerstin“ oder „Sprich langsamer“."
            pace = "normal" if abs(result["speed"] - 1) < 0.05 else ("schneller" if result["speed"] < 1 else "langsamer")
            return very_well, f"Ab jetzt spreche ich als {result['label'].split(' – ')[0]}, Tempo {pace}."
        if capability == "assistant.week_review" and isinstance(result, dict):
            return "", self.week_review_text(result)
        if capability == "info.route" and isinstance(result, dict):
            return "", self.route_text(result)
        if capability == "info.calc" and isinstance(result, dict):
            return "", self.calc_text(result)
        if capability == "media.radio_favorite" and isinstance(result, dict):
            favorites = [verbatim(f) for f in result.get("favorites") or []]
            if result.get("action") == "list":
                return "", (f"Ihre Lieblingssender: {_join(favorites)}." if favorites else
                            "Noch keine Lieblingssender. Sagen Sie beim Hören „Merk dir diesen Sender“.")
            if result.get("action") == "add":
                return very_well, (f"{verbatim(result['station'])} ist jetzt ein Lieblingssender." if result.get("new")
                                   else f"{verbatim(result['station'])} steht schon bei den Lieblingssendern.")
            return (very_well, f"{verbatim(result['station'])} ist kein Lieblingssender mehr.") if result.get("station") \
                else ("", "Diesen Sender habe ich nicht bei den Lieblingssendern gefunden.")
        if capability in ("media.radio", "media.radio_next") and isinstance(result, dict):
            return very_well, f"Ich spiele {verbatim(result.get('station', 'das Radio'))}."
        if capability == "media.radio_stop":
            return very_well, "Das Radio ist aus."
        if capability == "system.model_compare" and isinstance(result, dict):
            rows = result.get("models") or []
            if not rows:
                return "", "Ich finde keine installierten Modelle zum Vergleichen."
            best = rows[0]
            speed = f" bei {num_de(best['seconds'], 1)} Sekunden je Antwort" if best.get("seconds") is not None else ""
            return "", (f"Am besten schneidet {verbatim(best['model'])} ab: {best['correct']} von {best['total']} Aufgaben "
                        f"richtig{speed}. Die Tabelle zeigt alle.")
        if capability == "system.selftest" and isinstance(result, dict):
            from .selftest import summary_text

            return "", summary_text(result.get("checks") or [], self.address)
        if capability == "system.backup" and isinstance(result, dict):
            return very_well, f"Gesichert: {result.get('files', 0)} Dateien in {result.get('path', '')}."
        if capability == "assistant.set_address" and isinstance(result, dict):
            return very_well, f"Ab jetzt nenne ich Sie {verbatim(result.get('name', ''))}."
        if capability == "automation.protocol_create" and isinstance(result, dict):
            text = f"Protokoll „{verbatim(result.get('name', ''))}“ mit {result.get('steps', 0)} Schritten ist angelegt."
            if result.get("skipped"):
                text += " Nicht verstanden und weggelassen: " + "; ".join(f"„{verbatim(s)}“" for s in result["skipped"]) + "."
            return very_well, text + f" Sagen Sie „Protokoll {verbatim(result.get('name', ''))}“, um es zu starten."
        if capability == "knowledge.search" and isinstance(result, dict):
            hits = result.get("hits") or []
            if not result.get("files"):
                return "", f"In Ihrem Wissensordner liegt noch nichts. Legen Sie Notizen, Word- oder PDF-Dateien in {result.get('folder')}."
            if not hits:
                return "", f"Dazu finde ich in Ihren {result['files']} Dateien nichts."
            first = hits[0]
            more = f" Weitere Treffer stehen in {', '.join(sorted({h['file'] for h in hits[1:]}))}." if len(hits) > 1 else ""
            return "", f"In „{verbatim(first['file'])}“ steht: {verbatim(first['text'])}{more}"
        if capability in ("automation.rule_add",) and isinstance(result, dict):
            return very_well, f"Ich melde mich, sobald {result.get('describe', 'es soweit ist')}."
        if capability == "automation.rule_list" and isinstance(result, dict):
            items = result.get("rules") or []
            return "", ("Ich melde mich, sobald " + "; sobald ".join(items) + ".") if items else "Es gibt keine Regeln."
        if capability == "automation.rule_cancel" and isinstance(result, dict):
            n = result.get("cancelled", 0)
            return very_well, f"{n} Regeln gelöscht." if n else "Es gab keine Regeln."
        if capability == "pc.clipboard_read" and isinstance(result, dict):
            text = (result.get("text") or "").strip()
            return "", f"In der Zwischenablage steht: {verbatim(text)}" if text else "Die Zwischenablage ist leer."
        if capability == "pc.theme" and isinstance(result, dict):
            return very_well, "Der Dunkelmodus ist an." if result.get("theme") == "dark" else "Der Hellmodus ist an."
        if capability == "automation.watch" and isinstance(result, dict):
            return very_well, f"Ich sage Bescheid, sobald {result.get('describe', 'es soweit ist')}."
        if capability == "automation.watch_list" and isinstance(result, dict):
            items = result.get("watches") or []
            if not items:
                return "", "Im Moment beobachte ich nichts."
            return "", "Ich achte darauf, ob " + "; ob ".join(items) + "."
        if capability == "automation.watch_cancel" and isinstance(result, dict):
            n = result.get("cancelled", 0)
            return very_well, f"{n} Beobachter beendet." if n else "Es lief kein Beobachter."
        return very_well, "Erledigt."

    # -- Status und Tagesplan -------------------------------------------------------------------------
    STATUS_ISSUES = {
        ("sprachmodell", "loading"): "Das Sprachmodell wird noch geladen.",
        ("sprachmodell", "missing"): "Das Sprachmodell fehlt noch – bitte führen Sie ./deploy/start.sh aus.",
        ("sprachmodell", "unavailable"): "Das Sprachmodell ist derzeit nicht erreichbar.",
        ("pc_steuerung", "disconnected"): "Die PC-Steuerung ist nicht verbunden.",
        ("smart_home", "disconnected"): "Home Assistant ist gerade nicht erreichbar.",
    }
    ESSENTIAL = {"sprachmodell"}

    def status_text(self, result: dict[str, Any], *, casual: bool = False) -> str:
        components: dict[str, str] = result.get("components", {})
        issues = [(name, self.STATUS_ISSUES[(name, state)]) for name, state in components.items()
                  if (name, state) in self.STATUS_ISSUES]
        if not issues:
            return self.phrase("systems_stable") if casual else "Alle Systeme laufen stabil."
        essential = [text for name, text in issues if name in self.ESSENTIAL]
        optional = [text for name, text in issues if name not in self.ESSENTIAL]
        if essential:
            return " ".join(essential + optional + [self.phrase("monitoring")])
        return f"Die Kernsysteme laufen stabil. Hinweis: {' '.join(optional)}"

    def day_plan_text(self, result: dict[str, Any]) -> str:
        day = "morgen" if result.get("day") == "tomorrow" else "heute"
        parts = []
        events = result.get("events")
        if events is None:
            parts.append(f"Für {day} liegen mir keine Termine vor – ein Kalender ist noch nicht verbunden.")
        elif not events:
            parts.append(f"Für {day} sind keine Termine eingetragen.")
        else:
            parts.append(f"Für {day} stehen {len(events)} Termine an: " + "; ".join(events) + ".")
        forecast = result.get("forecast")
        if forecast:
            weather = (f"Das Wetter in {result.get('location', 'Ihrer Region')}: {forecast['conditions']}, "
                       f"{format_number(forecast['temp_min_c'])} bis {format_number(forecast['temp_max_c'])} Grad")
            probability = forecast.get("precipitation_probability_pct")
            if probability:
                weather += f", Regenwahrscheinlichkeit {probability} Prozent"
            parts.append(weather + ".")
            if (probability or 0) >= 60:
                parts.append("Ein Schirm wäre ratsam.")
        elif result.get("weather_note"):
            parts.append(result["weather_note"])
        return " ".join(parts)

    def week_review_text(self, result: dict[str, Any]) -> str:
        """„Diese Woche: 23 Befehle – am meisten Radio (9×). Der fleißigste Tag war Mittwoch.“ – nur Gezähltes."""
        days = result.get("days") or {}
        groups: dict[str, int] = {}
        per_day: dict[str, int] = {}
        for day, counts in days.items():
            per_day[day] = sum(counts.values())
            for capability, count in counts.items():
                label = next((name for prefix, name in REVIEW_GROUPS if capability.startswith(prefix)), "sonstige Befehle")
                groups[label] = groups.get(label, 0) + count
        total = sum(per_day.values())
        if not total:
            return "Diese Woche habe ich noch nichts für Sie erledigt – gezählt wird seit Version 2.16."
        top = sorted(groups.items(), key=lambda g: -g[1])[:4]
        busiest = max(per_day.items(), key=lambda d: d[1])[0]
        weekday = WEEKDAYS[datetime.fromisoformat(busiest).weekday()]
        return (f"In den letzten 7 Tagen habe ich {total} Aufträge für Sie erledigt: "
                f"{_join([f'{count} × {label}' for label, count in top])}. Am meisten los war am {weekday}.")

    def day_review_text(self, result: dict[str, Any]) -> str:
        """„Heute: 3 Timer, 2 Haus-Befehle, Radio gehört. Morgen: …“ – nur Gezähltes, nichts erfunden."""
        groups: dict[str, int] = {}
        for capability, count in (result.get("today") or {}).items():
            label = next((name for prefix, name in REVIEW_GROUPS if capability.startswith(prefix)), "sonstige Befehle")
            groups[label] = groups.get(label, 0) + count
        if groups:
            done = _join([f"{count} × {label}" for label, count in sorted(groups.items(), key=lambda g: -g[1])[:5]])
            text = f"Heute habe ich für Sie erledigt: {done}."
        else:
            text = "Heute habe ich noch nichts für Sie erledigt – ein ruhiger Tag."
        tomorrow = result.get("tomorrow")
        return f"{text} {self.day_plan_text(tomorrow)}" if tomorrow else text

    # -- Bestätigungen und Hinweise ---------------------------------------------------------------------
    def confirmation_prompt(self, capability: Any, arguments: dict[str, Any], method: str) -> str:
        name = capability.name
        if name == "home.lock":
            verb = "verriegeln" if arguments.get("state") == "locked" else "entriegeln"
            question = f"Soll ich {entity_label(arguments.get('entity_id', 'lock.tuer'))} {verb}?"
        elif name == "home.set_climate" and arguments.get("temperature") is not None:
            question = f"Soll ich die Heizung auf {format_number(arguments['temperature'])} Grad stellen?"
        elif name == "pc.tidy_downloads":
            question = "Soll ich den Download-Ordner aufräumen? Ich verschiebe die Dateien nur in Unterordner, gelöscht wird nichts."
        elif name == "pc.open_url":
            host = (urlsplit(str(arguments.get("url", ""))).hostname or "die Seite").removeprefix("www.")
            question = f"Soll ich {host} öffnen?"
        elif name == "pc.system_action" and arguments.get("name") in SYSTEM_ACTION_QUESTIONS:
            question = SYSTEM_ACTION_QUESTIONS[arguments["name"]]
        elif name in ("home.set_switch", "home.set_light"):
            label = ", ".join(entity_label(e) for e in arguments.get("entity_ids", [])) or "das Gerät"
            question = f"Soll ich {label} {'einschalten' if arguments.get('on') else 'ausschalten'}?"
        else:
            question = f"Soll ich „{capability.description.split('.')[0]}“ ausführen?"
        if method in ("app", "app_biometric", "pin"):
            return f"{question} Dafür benötige ich Ihre Bestätigung in der App{', ' + self.address if self.address else ''}."
        return f"{question} Ein Ja genügt{', ' + self.address if self.address else ''}."

    def unavailable(self, capability: str) -> str:
        domain = capability.split(".", 1)[0]
        detail = {
            "home": "Das Smart Home ist noch nicht verbunden. Im Zahnrad-Menü unter „Smart Home“ suche ich Home "
                    "Assistant und verbinde mich mit einem Klick.",
            "pc": "Die PC-Steuerung ist nicht eingerichtet.",
            "timer": "Timer stehen mir derzeit nicht zur Verfügung.",
        }.get(domain, "Diese Funktion steht mir derzeit nicht zur Verfügung.")
        return f"{self.phrase('apology')} {detail}"

    # -- Gesprächs-Intents ---------------------------------------------------------------------------------
    def conversation(self, intent: str, situation: Any, *, capabilities: Iterable[str] = (), heard: str = "") -> str:
        sir = f", {self.address}" if self.address else ""
        now: datetime = situation.now
        if intent == "hear_check":
            # Ehrlich statt „Ich überwache die Kommunikation“: zeigen, was die Spracherkennung geliefert hat
            if not heard:
                return f"Laut und deutlich{sir}."
            return f"Laut und deutlich{sir}. Bei mir angekommen ist: {_quoted(heard)}"
        if intent == "crisis":
            return (f"Das klingt sehr schwer{sir}, und ich möchte, dass Sie damit nicht allein bleiben. Die Telefonseelsorge "
                    "ist rund um die Uhr kostenlos erreichbar: 0800 111 0 111. Bei akuter Gefahr wählen Sie bitte sofort die 112.")
        if intent == "emergency":
            return (f"Das klingt nach einem medizinischen Notfall{sir}. Bitte wählen Sie sofort die 112 – ich kann hier "
                    "nicht helfen, aber der Notruf kann es.")
        if intent == "unwell":
            return (f"Das tut mir leid{sir}. Ruhen Sie sich aus, wenn es geht, und trinken Sie etwas. Soll ich das Licht "
                    "dimmen, ruhige Musik spielen oder Sie später an etwas erinnern? Bei starken Beschwerden erreichen Sie "
                    "den ärztlichen Bereitschaftsdienst unter 116117, im Notfall die 112.")
        if intent == "help":
            return self.phrase("ready")
        if intent == "thanks":
            return self.phrase("at_service")
        if intent == "greeting":
            hour = now.hour
            greeting = "Guten Morgen" if 5 <= hour < 11 else "Guten Tag" if hour < 18 else "Guten Abend"
            return f"{greeting}{sir}. Womit kann ich dienen?"
        if intent == "identity":
            return f"Ich bin J.A.R.V.I.S., Ihr persönlicher Assistent. {self.phrase('at_service')}"
        if intent == "name":
            name = getattr(situation, "user_display", None)
            if name:
                return f"Sie sind {name}{sir}."
            return (f"Ihren Namen kenne ich noch nicht{sir}. Hinterlegen Sie ihn bitte als JARVIS_USER_NAME "
                    "in deploy/.env.")
        if intent == "time":
            return f"Es ist {now:%H:%M} Uhr{sir}."
        if intent == "date":
            return f"Heute ist {WEEKDAYS[now.weekday()]}, der {now.day}. {MONTHS[now.month - 1]} {now.year}."
        if intent == "goodbye":
            return f"{self.phrase('very_well')} Ich bleibe in Bereitschaft."
        if intent == "goodnight":
            return f"Gute Nacht{sir}."
        if intent == "capabilities":
            return self._capabilities(set(capabilities))
        return self.phrase("ready")

    def _capabilities(self, names: set[str]) -> str:
        skills = []
        domains = {name.split(".", 1)[0] for name in names}
        if "pc" in domains:
            skills.append("Programme und Spiele auf Ihrem PC starten und schließen")
            skills.append("Links, Dateien und Ordner heraussuchen und öffnen")
            skills.append("tippen, klicken, Tasten und Musik steuern")
        if "home" in domains:
            skills.append("Licht, Heizung und Geräte im Haus steuern")
        if domains & {"info"}:
            skills.append("Wetter, Nachrichten und Wissen nachschlagen")
        if "timer" in domains:
            skills.append("Timer und Erinnerungen stellen")
        if "calendar" in domains:
            skills.append("Termine eintragen und nennen")
        if "mail" in domains:
            skills.append("E-Mails vorlesen")
        if "memory" in domains:
            skills.append("mir Wichtiges merken")
        skills.append("Ihnen den Systemstatus melden")
        listing = ", ".join(skills[:-1]) + f" und {skills[-1]}" if len(skills) > 1 else skills[0]
        return f"Ich kann {listing}. Sagen Sie einfach, was Sie benötigen{', ' + self.address if self.address else ''}."

    # -- Systemtexte -------------------------------------------------------------------------------------
    def system_text(self, key: str) -> str:
        apology = self.phrase("apology")
        return {
            "timeout": f"{apology} Das dauert länger als vorgesehen – ich habe den Vorgang angehalten.",
            "not_processed": f"{apology} Das konnte ich nicht vollständig verarbeiten. Formulieren Sie es bitte "
                             "anders.",
            "max_iterations": "Ich habe die Aufgabe nach mehreren Schritten angehalten, um nichts Unbeabsichtigtes "
                              "zu veranlassen.",
            "confirm_in_app": f"Für diese Aktion benötige ich Ihre Bestätigung in der App{', ' + self.address if self.address else ''}.",
            "confirm_same_person": "Diese Bestätigung muss von der Person kommen, die den Auftrag erteilt hat.",
            "generic_error": f"{apology} Dabei ist ein Fehler aufgetreten.",
            "fake_call": (f"Das habe ich gar nicht ausgeführt{', ' + self.address if self.address else ''} – mein Sprachmodell hat es "
                          "nur behauptet. Sagen Sie es bitte als direkten Befehl, etwa „Spiel Radio Antenne Bayern“."),
            "fake_claim": (f"Verzeihung{', ' + self.address if self.address else ''} – das kann ich gar nicht ausführen, dafür ist "
                           "nichts mit mir verbunden. Mein Sprachmodell hat sich das ausgedacht."),
            "invented_links": (f"Echte Suchergebnisse habe ich dazu nicht{', ' + self.address if self.address else ''} – und "
                               "Links erfinde ich nicht. Sagen Sie „Such nach …“, dann sehe ich im Web nach."),
            "no_passwords": (f"Passwörter tippe ich aus Sicherheitsgründen nicht ein{', ' + self.address if self.address else ''} "
                             "– sie liefen dabei durch Spracherkennung und Protokoll. Der Passwortmanager Ihres "
                             "Browsers erledigt das sicherer."),
        }[key]

    def stream(self, on_text: Callable[[str], Awaitable[None]] | None) -> StyledStream:
        return StyledStream(self, on_text)

    def error_message(self, message: str) -> str:
        text = self.polish(message)
        if not text:
            return self.system_text("generic_error")
        return text if text.startswith(("Verzeihung", "Bedauerlicherweise")) else f"{self.phrase('apology')} {text}"

    # -- Freitext (LLM) ----------------------------------------------------------------------------------
    def polish(self, text: str, state: dict[str, Any] | None = None, *, list_item: bool = False) -> str:
        """Satzweiser Filter: Slang, Duzen, Emojis, Ausrufezeichen, Floskeln; Anrede höchstens einmal."""
        state = state if state is not None else {}
        code: list[str] = []
        text = re.sub(r"`[^`]+`", lambda m: code.append(m.group(0)) or f"\x00{len(code) - 1}\x00", text)
        text = re.sub(rf"(?:{_EMOJI.pattern})+(?=\s+[A-ZÄÖÜ])", ".", text)  # Emoji als Satzende
        text = _EMOJI.sub("", text)
        for pattern, repl in self._replace:
            text = pattern.sub(repl, text)
        text = self._du_before.sub(lambda m: f"Sie {_DU_VERBS[m[2].lower()]}", text)
        text = self._du_after.sub(lambda m: f"{_DU_VERBS[m[1].lower()]} Sie", text)
        text = self._du_pronouns.sub(lambda m: _DU_PRONOUNS[m[1].lower()], text)
        text = re.sub(r"[!?]*\?[!?]*", "?", text)          # „?!“ -> „?“
        text = re.sub(r"!+", ".", text)                    # ruhig: keine Ausrufezeichen
        text = re.sub(r"\.{3,}", "…", text)
        text = re.sub(r"\s+([,.;:?…])(?=\s|$)", r"\1", text)  # nicht „mit ./deploy/start.sh“
        text = re.sub(r"([,;?])(?=[A-Za-zÄÖÜäöüß])", r"\1 ", text)
        text = re.sub(r"([,;])\s*(?=[.?])", "", text)      # Reste entfernter Wörter („Okay, .“)
        text = re.sub(r"\.(?:\s*\.)+", ".", text)
        sentences = []
        for sentence in split_sentences(re.sub(r"\s+", " ", text).strip()):
            for pattern, repl in _OPENERS:
                sentence = pattern.sub(repl, sentence, count=1)
            sentence = _IMPERATIVE.sub(lambda m: f"{_IMPERATIVES[m[1].lower()]} Sie", sentence, count=1)
            for part in split_sentences(sentence):
                part = part.strip(" ,;")
                if not re.search(r"[\wÄÖÜäöüß]", part.replace("\x00", "")):
                    continue
                if not list_item and not re.search(r"[.?…:;\"“»)\x00\x01]$", part):
                    part += "."
                if self.address:
                    part = self._one_address(part, state)
                sentences.append(_cap(part))
        result = " ".join(s for s in sentences if s)
        return re.sub(r"\x00(\d+)\x00", lambda m: code[int(m[1])], result)

    def finalize(self, text: str) -> str:
        """Ganze Antwort: Code-Blöcke bleiben unberührt, Zeilen und Listen bleiben erhalten."""
        state: dict[str, Any] = {}
        # Fremdtext (Mailtext, Betreff, Termintitel) bleibt wörtlich: Platzhalter statt Text, am Ende zurück
        kept: list[str] = []
        text = re.sub(f"{VERBATIM}([^{VERBATIM}]*){VERBATIM}",
                      lambda m: kept.append(m[1]) or f"\x01{len(kept) - 1}\x01", text)
        blocks = []
        for block in re.split(r"(```[\s\S]*?```)", text):
            if block.startswith("```"):
                blocks.append(block)
                continue
            lines = []
            for line in block.split("\n"):
                item = _LIST_ITEM.match(line)
                prefix, body = (item[1], item[2]) if item else ("", line)
                lines.append(prefix + self.polish(body, state, list_item=bool(item)) if body.strip() else "")
            blocks.append("\n".join(lines))
        result = re.sub(r"\n{3,}", "\n\n", "".join(blocks)).strip()
        result = re.sub(r"\x01(\d+)\x01", lambda m: kept[int(m[1])], result).replace(VERBATIM, "")
        return result or self.phrase("very_well")  # nur Floskeln – nie ungefiltert zurückgeben

    def _one_address(self, sentence: str, state: dict[str, Any]) -> str:
        pattern = re.compile(rf",?\s*\b{re.escape(self.address)}\b(?=[\s,.!?]|$)")
        if state.get("addressed"):
            return re.sub(r"\s+([.,?])(?=\s|$)", r"\1", pattern.sub("", sentence)).strip()
        if pattern.search(sentence):
            state["addressed"] = True
            first = True

            def keep_first(match: re.Match[str]) -> str:
                nonlocal first
                if first:
                    first = False
                    return match.group(0)
                return ""

            return pattern.sub(keep_first, sentence)
        return sentence


class PassThrough:
    """Neutraler Stil: Deltas unverändert weiterreichen."""

    def __init__(self, on_text: Callable[[str], Awaitable[None]] | None) -> None:
        self.on_text = on_text

    async def __call__(self, delta: str) -> None:
        if self.on_text is not None:
            await self.on_text(delta)

    async def flush(self) -> None:
        return None


class StyledStream:
    """Streaming-Formatter: puffert Deltas zu Sätzen, schickt jeden Satz gefiltert weiter (Text und Stimme)."""

    def __init__(self, style: PlainStyle, on_text: Callable[[str], Awaitable[None]] | None) -> None:
        self.style, self.on_text = style, on_text
        self.segmenter = SentenceSegmenter()
        self.state: dict[str, Any] = {}
        self.raw = False  # sobald Code kommt: unverändert weiterreichen (die Endfassung formatiert korrekt)

    async def __call__(self, delta: str) -> None:
        if not self.raw and "`" in delta:
            self.raw = True
            for sentence in self.segmenter.flush():
                await self._emit(sentence)
        if self.raw:
            if self.on_text is not None:
                await self.on_text(delta)
            return
        for sentence in self.segmenter.feed(delta):
            await self._emit(sentence)

    async def flush(self) -> None:
        for sentence in self.segmenter.flush():
            await self._emit(sentence)

    async def _emit(self, sentence: str) -> None:
        styled = self.style.polish(sentence, self.state)
        if styled and self.on_text is not None:
            await self.on_text(styled + " ")


def examples() -> list[tuple[str, str]]:
    """Beispiel-Outputs des Freitext-Filters (für Doku und Tests)."""
    style = JarvisStyle()
    samples = [
        "Okay, mach ich! Kein Problem 😊",
        "Hey! Klar kann ich dir helfen. Was brauchst du?",
        "Sorry, das hat nicht geklappt. Hast du das Kabel geprüft?",
        "Super!!! Das Wetter wird mega gut, Sir. Genießen Sie es, Sir!",
        "Als KI-Sprachmodell kann ich das nicht fühlen. Ich hoffe, das hilft dir.",
    ]
    return [(sample, style.finalize(sample)) for sample in samples]


if __name__ == "__main__":  # python -m jarvis.style
    for before, after in examples():
        print(f"{before}\n  -> {after}\n")
