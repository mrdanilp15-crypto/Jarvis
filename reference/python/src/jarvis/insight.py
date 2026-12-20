"""Lernen über den Tag hinaus: Vorlieben, nächtliches Nachdenken, Rückfragen, Korrekturen, Lernbericht, Prüfstand."""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# „Nein, ich meinte das Küchenlicht“, „Falsch, ich wollte Bayern 3“, „Nicht das, sondern …“
CORRECTION = re.compile(r"(?i)^(?:nein|falsch|quatsch|nee|ne|stopp)?[,.!]?\s*(?:ich (?:meinte|meine|wollte|will)|"
                        r"(?:nicht (?:das|so)|das nicht),? sondern|gemeint war|eigentlich)\s*[:,]?\s*(?P<what>.{3,120}?)[.!]*$")

# Befehlsartige Sätze, bei denen sich eine Rückfrage lohnt, statt das Sprachmodell raten zu lassen
COMMANDISH = re.compile(r"(?i)^(?:bitte |jarvis,? |kannst du |könntest du )?(?:mach|schalt|schalte|dreh|dreh|öffne|starte|spiel|"
                        r"stell|stelle|setz|dimm|zeig|sperr|lösch|schließ|beende|leg|mach's|machs)\b")
EXAMPLES = [
    "Mach das Licht an", "Mach das Licht aus", "Dimm das Licht auf 30 Prozent", "Spiel Radio", "Radio aus",
    "Nächster Sender", "Mach lauter", "Mach leiser", "Stell einen Timer auf 10 Minuten", "Stell den Wecker auf 7 Uhr",
    "Zeig meine Timer", "Wie wird das Wetter?", "Nachrichten", "Öffne Chrome", "Öffne YouTube", "Sperr den PC",
    "Minimiere alle Fenster", "Schließ dieses Fenster", "Mach einen Screenshot", "Zeig die Einkaufsliste",
    "Setz Milch auf die Einkaufsliste", "Spiel Musik", "Protokoll Gute Nacht", "Wie war mein Tag?", "Stell mir eine Quizfrage",
]
FIRST = re.compile(r"(?i)^(?:das |den |die )?(?:erste|ersten|erstes|1|a|eins)\b|^ja\b|^genau\b|^richtig\b|^ok(?:ay)?\b")
SECOND = re.compile(r"(?i)^(?:das |den |die )?(?:zweite|zweiten|zweites|2|b|zwei)\b|^(?:das )?andere\b")
NEITHER = re.compile(r"(?i)^(?:nein|keins|keines|keiner|weder|nichts davon|falsch)\b")


def clarify_candidates(text: str, extra: list[str]) -> list[str]:
    """Bis zu zwei ähnliche bekannte Befehle – nur bei befehlsartigen Sätzen und deutlicher, aber unsicherer Ähnlichkeit."""
    if not COMMANDISH.match(text.strip()):
        return []
    low = text.lower().strip(" .!?")
    scored = sorted(((SequenceMatcher(None, low, c.lower()).ratio(), c) for c in dict.fromkeys([*extra, *EXAMPLES])),
                    reverse=True)
    words = _content(low)
    good = [c for score, c in scored
            if score >= 0.72 and any(SequenceMatcher(None, w, v).ratio() >= 0.8 for w in words for v in _content(c.lower()))]
    numbers = re.findall(r"\d+", low)
    if numbers:  # „Timmer auf 15 Minuten“ -> „Timer auf 15 Minuten“, nicht die Zahl aus dem Beispiel
        good = [re.sub(r"\d+", lambda m, it=iter(numbers): next(it, m.group(0)), c) for c in good]
    return good[:2]


_STOP = {"mach", "mache", "machs", "schalt", "schalte", "dreh", "öffne", "starte", "spiel", "stell", "stelle", "setz", "dimm",
         "zeig", "sperr", "lösch", "schließ", "beende", "leg", "bitte", "jarvis", "das", "den", "die", "der", "dem", "ein",
         "eine", "einen", "auf", "mir", "mal", "es", "an", "aus", "und", "kannst", "du", "könntest", "zu"}


def _content(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-zäöüß0-9]+", text) if w not in _STOP and len(w) >= 3]


def clarify_choice(text: str, options: list[str]) -> str | None | bool:
    """Antwort auf „Meinten Sie A oder B?“: gewählter Satz, False = keins, None = keine Antwort darauf."""
    low = text.strip().lower()
    if NEITHER.match(low):
        return False
    if SECOND.match(low) and len(options) > 1:
        return options[1]
    if FIRST.match(low):
        return options[0]
    for option in options:
        if SequenceMatcher(None, low.strip(" .!?"), option.lower()).ratio() >= 0.8:
            return option
    return None


MOODS = [
    ("stressed", re.compile(r"(?i)\b(?:gestresst|stress|überfordert|hektisch|keine zeit|unter druck|nervt mich|genervt|"
                            r"am ende|zu viel)\b")),
    ("tired", re.compile(r"(?i)\b(?:müde|kaputt|erschöpft|fertig mit der welt|platt|k\.?o\.?|übermüdet|schlecht geschlafen)\b")),
    ("sad", re.compile(r"(?i)\b(?:traurig|schlecht drauf|mies drauf|deprimiert|einsam|niedergeschlagen|geht mir (?:nicht so |)schlecht)\b")),
    ("angry", re.compile(r"(?i)\b(?:wütend|sauer|scheiße|scheiss|verdammt|kotzt mich an|mist)\b")),
    ("happy", re.compile(r"(?i)\b(?:super gelaunt|gut drauf|freue mich|glücklich|geschafft|juhu|endlich wochenende)\b")),
]
MOOD_HINTS = {
    "stressed": "(Stimmung) Der Nutzer wirkt gestresst: antworte besonders kurz, ruhig und ohne Rückfragen.",
    "tired": "(Stimmung) Der Nutzer wirkt müde: antworte kurz und sanft.",
    "sad": "(Stimmung) Der Nutzer wirkt niedergeschlagen: antworte freundlich und behutsam, ohne Ratschläge aufzudrängen.",
    "angry": "(Stimmung) Der Nutzer ist verärgert: bleib sachlich, kurz und lösungsorientiert, ohne Floskeln.",
    "happy": "(Stimmung) Der Nutzer ist gut gelaunt: du darfst etwas lockerer antworten.",
}


def detect_mood(text: str) -> str | None:
    """Grobe Stimmung aus der Wortwahl (nicht aus dem Tonfall) – nur bei Aussagen über sich selbst."""
    low = text.lower()
    if not re.search(r"\b(?:ich|mir|mich|bin|hab|habe)\b", low) and not re.search(r"(?i)\b(?:scheiße|verdammt|mist)\b", low):
        return None
    if re.search(r"\b(?:nicht|kein|keine)\s+(?:mehr\s+)?(?:gestresst|müde|traurig|sauer|wütend)\b", low):
        return None
    return next((mood for mood, pattern in MOODS if pattern.search(low)), None)


def daypart(at: datetime) -> str:
    h = at.hour
    return "morgens" if 5 <= h < 11 else "mittags" if h < 14 else "nachmittags" if h < 18 else "abends" if h < 23 else "nachts"


class Preferences:
    """Merkt sich, was bei offenen Befehlen gewählt wird (Sender, Helligkeit) – je Tageszeit – und füllt es später ein."""

    TRACKED = {"media.radio": "station", "home.set_light": "brightness_pct"}
    MIN_USES, SHARE = 3, 0.6

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.data: dict[str, dict[str, int]] = {}
        if path is not None and path.exists():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.data = {}

    def _save(self) -> None:
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")

    def record(self, capability: str, arguments: dict[str, Any], at: datetime) -> None:
        key = self.TRACKED.get(capability)
        if key is None or arguments.get(key) in (None, "") or (capability == "home.set_light" and not arguments.get("on", True)):
            return
        slot = self.data.setdefault(f"{capability}|{daypart(at)}", {})
        value = json.dumps(arguments[key], ensure_ascii=False)
        slot[value] = slot.get(value, 0) + 1
        self._save()

    def preferred(self, capability: str, at: datetime) -> Any:
        slot = self.data.get(f"{capability}|{daypart(at)}") or {}
        total = sum(slot.values())
        if not slot or total < self.MIN_USES:
            return None
        value, count = max(slot.items(), key=lambda kv: kv[1])
        return json.loads(value) if count / total >= self.SHARE else None

    def fill(self, capability: str, arguments: dict[str, Any], at: datetime) -> tuple[dict[str, Any], Any]:
        """Fehlt die Angabe, die sonst fast immer gleich ist, wird sie ergänzt. Gibt (Argumente, ergänzter Wert) zurück."""
        key = self.TRACKED.get(capability)
        if key is None or arguments.get(key) not in (None, ""):
            return arguments, None
        if capability == "home.set_light" and not arguments.get("on"):
            return arguments, None
        value = self.preferred(capability, at)
        return ({**arguments, key: value}, value) if value is not None else (arguments, None)

    def summary(self) -> list[str]:
        out = []
        names = {"media.radio": "Sender", "home.set_light": "Licht-Helligkeit"}
        for slot in self.data:
            capability, part = slot.split("|")
            if (value := self.preferred(capability, datetime(2000, 1, 1, {"morgens": 8, "mittags": 12, "nachmittags": 15,
                                                                            "abends": 20, "nachts": 23}[part]))) is not None:
                out.append(f"{names[capability]} {part}: {value}{' %' if capability == 'home.set_light' else ''}")
        return out


class Lessons:
    """Was JARVIS beim nächtlichen Nachdenken über den Nutzer und eigene Fehler gelernt hat (fließt in jede Antwort ein)."""

    LIMIT = 40

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.items: list[dict[str, str]] = []
        self.last_run: str | None = None
        if path is not None and path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                self.items, self.last_run = data.get("items", []), data.get("last_run")
            except (OSError, ValueError):
                pass

    def _save(self) -> None:
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"items": self.items, "last_run": self.last_run}, ensure_ascii=False, indent=1),
                                 encoding="utf-8")

    def add(self, texts: list[str], day: date) -> list[str]:
        new = []
        for text in texts:
            text = re.sub(r"\s+", " ", text).strip(" -•*")[:200]
            if len(text) < 8 or any(SequenceMatcher(None, text.lower(), i["text"].lower()).ratio() > 0.8 for i in self.items):
                continue
            self.items.append({"text": text, "learned": day.isoformat()})
            new.append(text)
        self.items = self.items[-self.LIMIT:]
        self.last_run = day.isoformat()
        self._save()
        return new

    def forget(self, text: str) -> bool:
        before = len(self.items)
        self.items = [i for i in self.items if i["text"] != text]
        self._save()
        return len(self.items) != before

    def texts(self) -> list[str]:
        return [i["text"] for i in self.items]


REFLECT_PROMPT = (
    "Du bist JARVIS und gehst die Gespräche des Tages mit deinem Nutzer durch. Schreibe höchstens 5 kurze, dauerhaft "
    "nützliche Lehren für die Zukunft – je eine Zeile, beginnend mit „- “. Gut sind: Vorlieben und Gewohnheiten des "
    "Nutzers, wie er etwas meint (Wortwahl), was ihn gestört hat, und Fehler von dir mit der richtigen Lösung. "
    "Keine Einmal-Ereignisse, keine Passwörter oder Gesundheitsdaten, nichts erfinden. Gibt es nichts, schreibe nur „- nichts“.")


def reflection_input(rows: list[tuple[str, str, str]], wrong: list[str], known: list[str]) -> str:
    lines = [f"[{at[:5]}] Nutzer: {said}\nJARVIS: {reply[:300]}" for at, said, reply in rows[-60:]]
    parts = ["Gespräche heute:", *lines]
    if wrong:
        parts += ["Vom Nutzer als falsch markiert:", *(f"- {w}" for w in wrong[-10:])]
    if known:
        parts += ["Schon bekannte Lehren (nicht wiederholen):", *(f"- {k}" for k in known[-20:])]
    return "\n".join(parts)


def parse_lessons(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith(("-", "•", "*")):
            line = line.lstrip("-•* ").strip()
            if line and not re.match(r"(?i)^nichts\b", line):
                out.append(line)
    return out[:5]


def training_entries(path: Path | None) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Trainingsdaten: Wortwechsel und als falsch markierte Sätze (Satz -> Zeitpunkt)."""
    if path is None or not path.exists():
        return [], {}
    entries: list[dict[str, Any]] = []
    wrong: dict[str, str] = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if "wrong" in entry:
                wrong[entry["wrong"]] = entry.get("at", "")
            elif "said" in entry:
                entries.append(entry)
    return entries, wrong


def personal_tests(path: Path | None, limit: int = 20) -> list[tuple[str, set[str]]]:
    """Prüfstand aus echten, nicht als falsch markierten Befehlen des Nutzers: Satz -> erwartetes Werkzeug."""
    entries, wrong = training_entries(path)
    seen: set[str] = set()
    tests: list[tuple[str, set[str]]] = []
    chat = 0
    for entry in reversed(entries):
        said = entry["said"].strip()
        key = said.lower()
        if key in seen or said in wrong or not 2 <= len(said.split()) <= 20:
            continue
        tools = [t.get("capability", "") for t in entry.get("tools") or []]
        if tools and len(tools) == 1:
            seen.add(key)
            tests.append((said, {tools[0].replace(".", "__")}))
        elif not tools and entry.get("route", "").startswith("llm") and chat < limit // 5:
            seen.add(key)
            chat += 1
            tests.append((said, set()))
        if len(tests) >= limit:
            break
    return tests


def week_learning(*, today: date, learned: Any, fixes: Any, lessons: Lessons | None, memories: list[Any],
                  training_path: Path | None, prefs: Preferences | None) -> dict[str, Any]:
    since = today - timedelta(days=6)

    def recent(value: str | None) -> bool:
        try:
            return value is not None and date.fromisoformat(value[:10]) >= since
        except ValueError:
            return False

    entries, wrong = training_entries(training_path)
    week_entries = [e for e in entries if recent(e.get("at"))]
    return {
        "commands": [v.get("said", k) for k, v in (learned.items.items() if learned is not None else []) if recent(v.get("learned"))],
        "fixes": len(fixes.data) if fixes is not None else 0,
        "facts": [m.content for m in memories if recent(m.created_at.isoformat())],
        "lessons": [i["text"] for i in (lessons.items if lessons is not None else []) if recent(i["learned"])],
        "conversations": len(week_entries),
        "wrong": sum(1 for at in wrong.values() if recent(at)),
        "preferences": prefs.summary() if prefs is not None else [],
    }
