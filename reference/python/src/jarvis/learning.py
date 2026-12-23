"""Selbst dazulernen – lokal, ohne Training:

- ``extract_fact``: persönliche Aussagen („Ich wohne in Memmingen“, „Mein Hund heißt Bello“) merkt JARVIS von selbst.
- ``History``: jeder Wortwechsel bleibt (data/history.db) – auch nach einem Neustart weiß JARVIS, worüber gesprochen wurde.
- ``LearnedCommands``: Hat das Sprachmodell einen Satz in genau einen sicheren Befehl übersetzt, kennt JARVIS den Satz
  danach selbst – beim nächsten Mal sofort und ohne Modell. „Das war falsch“ verlernt ihn wieder.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

# --------------------------------------------------------------------------------------------------- Fakten
_NAME = r"[A-ZÄÖÜa-zäöüß][\wäöüß.'-]*(?:\s+[A-ZÄÖÜ][\wäöüß.'-]*){0,3}"
_PEOPLE = (r"frau|mann|freundin|freund|partner|partnerin|sohn|tochter|bruder|schwester|mutter|mama|vater|papa|oma|opa|"
           r"hund|katze|kater|chef|chefin|auto|kind|baby|nachbar|nachbarin|kollege|kollegin")
FACTS = [re.compile(p, re.I) for p in (
    r"^(?:ich heiße|mein name ist|nenn mich|du kannst mich \w+ nennen) " + _NAME + r"$",
    r"^ich (?:wohne|lebe) (?:in|im|bei|auf) .{2,60}$",
    r"^ich komme (?:aus|von) .{2,60}$",
    r"^ich (?:arbeite|jobbe) (?:als|bei|in|im) .{2,60}$|^ich bin (?:von beruf )?\w{4,}(?:in|er|ent|ant|ist|eur|ker|ler|or) von beruf$|"
    r"^ich bin von beruf \w{4,}$",
    r"^ich (?:mag|liebe|hasse|esse gern|esse gerne|trinke gern|trinke gerne|höre gern|höre gerne|spiele gern|spiele gerne) .{2,80}$",
    r"^ich (?:trinke|esse) (?:meinen |meine |mein )?\w+ (?:immer |am liebsten |nur )?(?:schwarz|mit \w+|ohne \w+|am liebsten)$",
    r"^ich mag (?:kein|keine|keinen) .{2,60}$|^ich (?:bin|lebe) (?:vegetarier|vegetarierin|veganer|veganerin|vegan)$",
    r"^(?:mein|meine) lieblings\w+ (?:ist|sind|heißt) .{2,60}$",
    r"^(?:mein|meine) (?:" + _PEOPLE + r") (?:heißt|ist|wird|hat) .{2,60}$",
    r"^ich habe (?:einen|eine|ein|zwei|drei|vier|\d) (?:" + _PEOPLE + r"|kinder|hunde|katzen|haustiere?)\b.{0,60}$",
    r"^(?:mein geburtstag ist|ich habe am .{3,25} geburtstag|ich bin am .{3,25} geboren|ich bin \d{1,3} jahre alt).*$",
    r"^ich (?:fahre|habe) (?:einen|eine|ein) .{2,40}$",
    r"^ich (?:stehe|gehe) (?:normalerweise |meistens |immer |unter der woche )?(?:um|gegen) .{1,20} (?:auf|ins bett|schlafen)$",
    r"^ich spreche .{2,40}$|^ich bin (?:verheiratet|single|ledig|geschieden|verlobt)$",
)]
SENSITIVE = re.compile(r"passwort|kennwort|\bpin\b|iban|konto|kreditkarte|krank|krankheit|diagnose|medikament|tabletten|"
                       r"depression|therapie|schwanger|religion|partei|wähle|sexuell|vorstrafe|schulden", re.I)
_NOT_FACTS = re.compile(r"^ich (?:mag|liebe|hasse) (?:dich|sie|euch|es|das|ihn|jarvis)$|\b(?:hunger|durst|lust|keine zeit|kopfschmerzen|angst|langeweile|frage|idee|problem)\b|\?$", re.I)


def extract_fact(text: str) -> str | None:
    """Persönliche Aussage als Satz zum Merken („Ich wohne in Memmingen“) – sonst None."""
    clean = re.sub(r"^(?:(?:hey |ok |okay )?jarvis[,:]?\s+|übrigens,?\s+|also,?\s+|weißt du,?\s+)", "", text.strip(), flags=re.I)
    clean = re.sub(r"[.!]+$", "", clean).strip()
    if not 2 < len(clean) <= 120 or SENSITIVE.search(clean) or _NOT_FACTS.search(clean):
        return None
    if not any(p.match(clean) for p in FACTS):
        return None
    clean = re.sub(r"^nenn mich |^du kannst mich (\w+) nennen", lambda m: "Ich heiße " if m.group(0).lower().startswith("nenn")
                   else f"Ich heiße {m.group(1)}", clean, flags=re.I)
    return clean[0].upper() + clean[1:]


_UNIQUE = re.compile(r"^(?:ich (?:wohne|lebe|heiße)|mein name ist|(?:mein|meine) lieblings\w+ (?:ist|sind|heißt)|mein geburtstag ist)\b", re.I)
_CHANGED = re.compile(r"^((?:mein|meine) [\wäöüß]+ (?:heißt|ist|wird|hat)|ich (?:arbeite|fahre|habe|mag|trinke|esse)) "
                      r"(?:jetzt|inzwischen|mittlerweile|nun|neuerdings)\b", re.I)


def fact_subject(fact: str) -> str | None:
    """Satzanfang, der nur einmal gelten kann („ich wohne“) oder ausdrücklich geändert wurde („mein hund heißt jetzt …“)."""
    m = _CHANGED.match(fact)
    if m:
        return m[1].lower() + " "
    m = _UNIQUE.match(fact)
    return m[0].lower() + " " if m else None


# --------------------------------------------------------------------------------------------------- Verlauf
class History:
    def __init__(self, path: Path | None = None, *, keep_days: int | None = None) -> None:
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path) if path else ":memory:", check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS turns (at TEXT NOT NULL, actor TEXT NOT NULL, said TEXT NOT NULL, "
                         "reply TEXT NOT NULL)")
        self._db.execute("CREATE INDEX IF NOT EXISTS turns_at ON turns (actor, at)")
        if keep_days:  # Standard: alles behalten
            self._db.execute("DELETE FROM turns WHERE at < ?", ((datetime.now() - timedelta(days=keep_days)).isoformat(),))
        self._db.commit()

    def add(self, actor: str, said: str, reply: str, at: datetime | None = None) -> None:
        with self._lock:
            self._db.execute("INSERT INTO turns VALUES (?, ?, ?, ?)",
                             ((at or datetime.now()).isoformat(), actor, said[:1000], reply[:2000]))
            self._db.commit()

    def recent(self, actor: str, limit: int = 6) -> list[tuple[str, str]]:
        with self._lock:
            rows = self._db.execute("SELECT said, reply FROM turns WHERE actor = ? ORDER BY at DESC LIMIT ?",
                                    (actor, limit)).fetchall()
        return [(s, r) for s, r in reversed(rows)]

    def on(self, actor: str, day: date) -> list[tuple[str, str, str]]:
        start, end = datetime.combine(day, datetime.min.time()), datetime.combine(day + timedelta(days=1), datetime.min.time())
        with self._lock:
            rows = self._db.execute("SELECT at, said, reply FROM turns WHERE actor = ? AND at >= ? AND at < ? ORDER BY at",
                                    (actor, start.isoformat(), end.isoformat())).fetchall()
        return [(a[11:16], s, r) for a, s, r in rows]

    def day_all(self, day: date) -> list[tuple[str, str, str]]:
        """Alle Wortwechsel eines Tages (alle Nutzer) – fürs nächtliche Nachdenken."""
        start, end = datetime.combine(day, datetime.min.time()), datetime.combine(day + timedelta(days=1), datetime.min.time())
        with self._lock:
            rows = self._db.execute("SELECT at, said, reply FROM turns WHERE at >= ? AND at < ? ORDER BY at",
                                    (start.isoformat(), end.isoformat())).fetchall()
        return [(a[11:16], s, r) for a, s, r in rows]

    def search(self, actor: str, words: str, limit: int = 8) -> list[tuple[str, str, str]]:
        terms = [w for w in re.findall(r"[\wäöüß]{3,}", words.lower())][:5]
        if not terms:
            return []
        where = " AND ".join("(lower(said) LIKE ? OR lower(reply) LIKE ?)" for _ in terms)
        params: list[Any] = [actor]
        for t in terms:
            params += [f"%{t}%", f"%{t}%"]
        with self._lock:
            rows = self._db.execute(f"SELECT at, said, reply FROM turns WHERE actor = ? AND {where} ORDER BY at DESC LIMIT ?",
                                    (*params, limit)).fetchall()
        return [(a[:16].replace("T", " "), s, r) for a, s, r in rows]

    async def semantic(self, actor: str, query: str, embed: Any, *, limit: int = 3, scan: int = 3000,
                       max_new: int = 256, min_score: float = 0.5) -> list[tuple[str, str, str]]:
        """Verlauf nach Bedeutung durchsuchen („Was hatte ich über das Auto erzählt?“ findet „Der Golf muss zum TÜV“).
        Vektoren werden einmal berechnet und gespeichert; pro Anfrage höchstens max_new neue."""
        with self._lock:
            self._db.execute("CREATE TABLE IF NOT EXISTS emb (id INTEGER PRIMARY KEY, vec TEXT NOT NULL)")
            rows = self._db.execute("SELECT t.rowid, t.at, t.said, t.reply, e.vec FROM turns t LEFT JOIN emb e ON e.id = t.rowid "
                                    "WHERE t.actor = ? ORDER BY t.at DESC LIMIT ?", (actor, scan)).fetchall()
        missing = [r for r in rows if r[4] is None][:max_new]
        for start in range(0, len(missing), 64):
            part = missing[start:start + 64]
            vectors = await embed([f"{r[2]} {r[3][:300]}" for r in part])
            with self._lock:
                self._db.executemany("INSERT OR REPLACE INTO emb (id, vec) VALUES (?, ?)",
                                     [(r[0], json.dumps([round(v, 5) for v in vec])) for r, vec in zip(part, vectors)])
                self._db.commit()
        [qvec] = await embed([query])
        with self._lock:
            known = dict(self._db.execute("SELECT id, vec FROM emb").fetchall())

        def cos(a: list[float], b: list[float]) -> float:
            dot = sum(x * y for x, y in zip(a, b))
            na, nb = sum(x * x for x in a) ** 0.5, sum(y * y for y in b) ** 0.5
            return dot / (na * nb) if na and nb else 0.0

        scored = [(cos(qvec, json.loads(known[r[0]])), r) for r in rows if r[0] in known]
        scored.sort(key=lambda t: t[0], reverse=True)
        return [(r[1][:16].replace("T", " "), r[2], r[3]) for score, r in scored[:limit] if score >= min_score]

    def close(self) -> None:
        self._db.close()


def register_learning_capabilities(registry: Any, history: History, embed: Any = None) -> None:
    from .tools import Capability, InvocationContext

    async def recall(args: dict[str, Any], ctx: InvocationContext) -> Any:
        if args.get("query"):
            found = history.search(ctx.actor, args["query"])
            if not found and embed is not None:
                try:
                    found = await history.semantic(ctx.actor, args["query"], embed)
                except Exception:  # Embedding-Modell nicht erreichbar: bei der Wortsuche bleiben
                    found = []
            return {"query": args["query"], "turns": [{"at": a, "said": s, "reply": r} for a, s, r in found]}
        day = args.get("day", "today")
        target = date.today() - timedelta(days=1 if day == "yesterday" else 0)
        return {"day": day, "turns": [{"at": a, "said": s, "reply": r} for a, s, r in history.on(ctx.actor, target)]}

    registry.register(Capability(
        name="assistant.history", domain="assistant", risk_class="R0",
        description="Früheres Gespräch nachlesen: was heute/gestern besprochen wurde, oder Stichwortsuche im Verlauf "
                    "(„Was hatte ich über den Urlaub gesagt?“).",
        input_schema={"type": "object", "additionalProperties": False, "properties": {
            "day": {"enum": ["today", "yesterday"]}, "query": {"type": "string", "minLength": 3, "maxLength": 80}}},
        handler=recall))


# --------------------------------------------------------------------------------------------------- Befehle
# Nur Befehle, deren Argumente nicht von Uhrzeit, Datum oder freiem Text abhängen
LEARNABLE = ("home.set_light", "home.set_climate", "home.set_cover", "home.activate_scene", "media.", "pc.open_app",
             "pc.window", "pc.press_key", "pc.media_key", "pc.open_folder", "pc.system_action", "system.monitor",
             "system.status", "lists.show", "info.news", "assistant.day_plan", "assistant.day_review")


def learnable(capability: str) -> bool:
    return any(capability == c or (c.endswith(".") and capability.startswith(c)) for c in LEARNABLE)


def _key(text: str) -> str:
    from .fastpath import normalize_utterance

    return normalize_utterance(text)


class LearnedCommands:
    def __init__(self, path: Path | None = None, *, limit: int = 500) -> None:
        self.path, self.limit = path, limit
        self.items: dict[str, dict[str, Any]] = {}
        try:
            if path and path.exists():
                self.items = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.items = {}

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def learn(self, text: str, capability: str, arguments: dict[str, Any]) -> bool:
        key = _key(text)
        if not learnable(capability) or not 2 <= len(key.split()) <= 12 or "?" in text:
            return False
        self.items[key] = {"capability": capability, "arguments": arguments, "learned": date.today().isoformat(),
                           "said": text.strip()}
        if len(self.items) > self.limit:
            self.items.pop(next(iter(self.items)))
        self._save()
        return True

    def match(self, text: str) -> dict[str, Any] | None:
        return self.items.get(_key(text))

    def forget(self, text: str) -> bool:
        if self.items.pop(_key(text), None) is None:
            return False
        self._save()
        return True


class _JsonStore:
    def __init__(self, path: Path | None, default: Any) -> None:
        self.path = path
        try:
            self.data = json.loads(path.read_text(encoding="utf-8")) if path and path.exists() else default
        except (OSError, ValueError):
            self.data = default

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)


# --------------------------------------------------------------------------------------------------- Aussprache
class SpeechFixes(_JsonStore):
    """Hörfehler lernen: Ging ein Satz daneben und sagt man kurz darauf fast dasselbe als erkannten Befehl,
    ersetzt JARVIS den falsch gehörten Satz künftig selbst („spiel bay endrei“ -> „spiel bayern 3“)."""

    def __init__(self, path: Path | None = None) -> None:
        super().__init__(path, {})

    def learn(self, wrong: str, right: str) -> bool:
        from difflib import SequenceMatcher

        a, b = _key(wrong), _key(right)
        if not a or a == b or len(a) < 6 or SequenceMatcher(None, a, b).ratio() < 0.6:
            return False
        self.data[a] = right.strip()
        self.save()
        return True

    def apply(self, text: str) -> str:
        return self.data.get(_key(text), text)

    def forget(self, text: str) -> bool:
        if self.data.pop(_key(text), None) is None:
            return False
        self.save()
        return True


# --------------------------------------------------------------------------------------------------- Gewohnheiten
class Habits(_JsonStore):
    """Wiederkehrende Befehle zur gleichen Zeit („Spiel Bayern 3“ jeden Morgen um 7) – JARVIS schlägt dann einmal vor,
    das von selbst zu erledigen (als Protokoll mit Uhrzeit)."""

    MIN_DAYS, WINDOW_MIN, LOOKBACK_DAYS = 3, 45, 21

    def __init__(self, path: Path | None = None) -> None:
        super().__init__(path, {"uses": [], "asked": []})

    def record(self, actor: str, said: str, at: datetime) -> None:
        key = _key(said)
        if not key:
            return
        cutoff = (at - timedelta(days=self.LOOKBACK_DAYS)).isoformat()
        self.data["uses"] = [u for u in self.data["uses"] if u["at"] >= cutoff][-2000:]
        self.data["uses"].append({"actor": actor, "key": key, "said": said.strip(), "at": at.isoformat()})
        self.save()

    def suggestion(self, actor: str, said: str) -> dict[str, Any] | None:
        key = _key(said)
        if key in self.data["asked"]:
            return None
        uses = [u for u in self.data["uses"] if u["actor"] == actor and u["key"] == key]
        times = {}
        for u in uses:
            at = datetime.fromisoformat(u["at"])
            times[at.date()] = at.hour * 60 + at.minute
        if len(times) < self.MIN_DAYS:
            return None
        minutes = sorted(times.values())
        if minutes[-1] - minutes[0] > self.WINDOW_MIN:
            return None
        median = minutes[len(minutes) // 2]
        median = int(round(median / 5) * 5) % (24 * 60)
        weekdays = {d.weekday() for d in times}
        days = "weekdays" if weekdays <= {0, 1, 2, 3, 4} else "weekend" if weekdays <= {5, 6} else "daily"
        return {"key": key, "said": uses[-1]["said"], "time": f"{median // 60:02d}:{median % 60:02d}", "days": days}

    def asked(self, key: str) -> None:
        if key not in self.data["asked"]:
            self.data["asked"].append(key)
            self.save()


# --------------------------------------------------------------------------------------------------- Training
class TrainingLog:
    """Sammelt Wortwechsel als Trainingsdaten (data/training.jsonl) für ein späteres Nachtrainieren des lokalen Modells.
    „Das war falsch“ markiert den letzten Eintrag als schlecht."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._lock = threading.Lock()

    def _write(self, entry: dict[str, Any]) -> None:
        if self.path is None:
            return
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def add(self, said: str, reply: str, route: str, tools: list[dict[str, Any]]) -> None:
        self._write({"at": datetime.now().isoformat(timespec="seconds"), "said": said, "reply": reply, "route": route,
                     "tools": tools})

    def mark_wrong(self, said: str) -> None:
        self._write({"at": datetime.now().isoformat(timespec="seconds"), "wrong": said})

    def count(self) -> int:
        if self.path is None or not self.path.exists():
            return 0
        with self.path.open(encoding="utf-8") as f:
            return sum(1 for line in f if '"said"' in line)


def learned_vocabulary(fixes: Any, learned: Any, limit: int = 40) -> list[str]:
    """Wörter, die Whisper kennen soll: aus korrigierten Hörfehlern und gelernten Sätzen (Namen, Sender, Räume)."""
    texts = list((fixes.data.values() if fixes is not None else [])) + \
        [v.get("said", "") for v in (learned.items.values() if learned is not None else [])]
    words: list[str] = []
    for text in texts:
        for word in re.findall(r"\b[A-ZÄÖÜ][\wäöüß-]{2,}|\b\w*\d\w*\b", text):
            if word not in words and word.lower() not in ("jarvis", "mach", "spiel", "schalte", "bitte"):
                words.append(word)
    return words[-limit:]
