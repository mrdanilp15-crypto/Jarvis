"""Radiosender finden – über das freie Verzeichnis radio-browser.info (ohne Schlüssel, Community-gepflegt)."""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from .errors import JarvisError

log = logging.getLogger(__name__)

SERVERS = ("https://de1.api.radio-browser.info", "https://fi1.api.radio-browser.info",
           "https://nl1.api.radio-browser.info")


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9äöüß]+", "", text.lower())


async def find_station(name: str, *, client: Any = None) -> dict[str, Any]:
    """„Radio Bob“ -> {"name": "RADIO BOB!", "url": "https://…"} – bevorzugt deutsche Sender mit vielen Stimmen."""
    import httpx

    wanted = re.sub(r"^(?:den sender|sender|das radio|radio)\s+(?=\S)", "", name.strip(), flags=re.I) or name
    http = client or httpx.AsyncClient(timeout=8.0, headers={"User-Agent": "JARVIS/2.8"})
    last: Exception | None = None
    try:
        for server in SERVERS:  # Spiegel nacheinander, falls einer ausfällt
            try:
                response = await http.get(f"{server}/json/stations/search", params={
                    "name": wanted, "limit": 15, "hidebroken": "true", "order": "votes", "reverse": "true"})
                response.raise_for_status()
                stations = response.json()
                break
            except (httpx.HTTPError, ValueError) as exc:
                last = exc
        else:
            raise JarvisError("JRV-INT-001", f"Radio-Verzeichnis nicht erreichbar: {last}",
                              user_message="Das Radio-Verzeichnis ist gerade nicht erreichbar.")
    finally:
        if client is None:
            await http.aclose()
    candidates = [s for s in stations if s.get("url_resolved") or s.get("url")]
    if not candidates:
        raise JarvisError("JRV-NFD-001", f"Kein Sender {wanted}",
                          user_message=f"Einen Sender namens „{wanted}“ finde ich nicht.")

    def playable(station: dict[str, Any]) -> bool:
        # Chromium spielt kein HLS (m3u8) und keine Playlisten (m3u/pls) – nur direkte MP3/AAC/OGG-Ströme
        url = str(station.get("url_resolved") or station.get("url") or "").lower().split("?")[0]
        return not station.get("hls") and not url.endswith((".m3u8", ".m3u", ".pls", ".asx"))

    def rank(station: dict[str, Any]) -> tuple[int, int, int, int, int]:
        exact = _norm(station.get("name", "")) == _norm(wanted)
        url = str(station.get("url_resolved") or station.get("url"))
        german = station.get("countrycode") == "DE"
        return (int(playable(station)), int(exact), int(url.startswith("https:")), int(german), int(station.get("votes") or 0))

    ranked = sorted(candidates, key=rank, reverse=True)
    best = ranked[0]
    urls = [str(s.get("url_resolved") or s["url"]) for s in ranked if playable(s)]
    first = str(best.get("url_resolved") or best["url"])
    alternatives = [u for u in dict.fromkeys(urls) if u != first][:4]
    return {"name": str(best.get("name") or wanted).strip(), "url": first, "alternatives": alternatives}  # type: ignore[dict-item]


# Für „Nächster Sender“, wenn noch keine zwei Favoriten gespeichert sind
POPULAR = ["Antenne Bayern", "Bayern 3", "1LIVE", "SWR3", "NDR 2", "Radio Bob", "Deutschlandfunk", "Sunshine Live"]


class RadioMemory:
    """Lieblingssender und zuletzt gehörter Sender (data/radio.json) – für „Spiel Musik“, „Nächster Sender“."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.favorites: list[str] = []
        self.last: str | None = None
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path and path.exists() else {}
            self.favorites = [str(f) for f in data.get("favorites", []) if str(f).strip()][:20]
            self.last = data.get("last") or None
        except (OSError, ValueError, AttributeError):
            pass

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"favorites": self.favorites, "last": self.last}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def played(self, name: str) -> None:
        self.last = name
        self._save()

    def default(self) -> str | None:
        return self.last or (self.favorites[0] if self.favorites else None)

    def next(self) -> str:
        ring = self.favorites if len(self.favorites) >= 2 else [*self.favorites, *(p for p in POPULAR
                                                                                   if _norm(p) not in {_norm(f) for f in self.favorites})]
        names = [_norm(n) for n in ring]
        current = _norm(self.last or "")
        index = next((i for i, n in enumerate(names) if n and (n in current or current in n)), -1) if current else -1
        return ring[(index + 1) % len(ring)]

    def add(self, name: str) -> bool:
        if any(_norm(f) == _norm(name) for f in self.favorites):
            return False
        self.favorites.append(name)
        self._save()
        return True

    def remove(self, name: str | None) -> str | None:
        target = name or self.last
        for fav in self.favorites:
            if target and (_norm(fav) == _norm(target) or _norm(target) in _norm(fav)):
                self.favorites.remove(fav)
                self._save()
                return fav
        return None


def register_radio_capabilities(registry: Any, *, client: Any = None, memory: RadioMemory | None = None) -> None:
    """Radio direkt im Browser abspielen (ohne Smart Home): die Oberfläche spielt die Adresse ab."""
    from .tools import Capability, InvocationContext

    memory = memory or RadioMemory()

    async def start(name: str) -> dict[str, Any]:
        station = await find_station(name, client=client)
        memory.played(station["name"])
        return {"station": station["name"], "url": station["url"], "alternatives": station.get("alternatives", [])}

    async def play(args: dict[str, Any], ctx: InvocationContext) -> Any:
        name = (args.get("station") or "").strip() or memory.default()
        if not name:
            raise JarvisError("JRV-VAL-001", "Kein Sender bekannt",
                              user_message="Welchen Sender darf ich spielen? Sagen Sie zum Beispiel „Spiel Bayern 3“.")
        return await start(name)

    async def next_station(args: dict[str, Any], ctx: InvocationContext) -> Any:
        return await start(memory.next())

    async def favorite(args: dict[str, Any], ctx: InvocationContext) -> Any:
        action = args["action"]
        if action == "list":
            return {"action": "list", "favorites": list(memory.favorites)}
        if action == "add":
            name = (args.get("station") or "").strip() or memory.last
            if not name:
                raise JarvisError("JRV-VAL-001", "Kein Sender", user_message="Es läuft gerade kein Sender, den ich mir merken könnte.")
            return {"action": "add", "station": name, "new": memory.add(name), "favorites": list(memory.favorites)}
        removed = memory.remove((args.get("station") or "").strip() or None)
        return {"action": "remove", "station": removed, "favorites": list(memory.favorites)}

    async def stop(args: dict[str, Any], ctx: InvocationContext) -> Any:
        return {"stopped": True}

    registry.register(Capability(
        name="media.radio", domain="media", risk_class="R0", side_effects="reversible", timeout_s=20.0,
        description="Spielt einen Radiosender (z. B. „Radio Bob“, „1Live“) direkt im Browser auf diesem Gerät. "
                    "Ohne station: der zuletzt gehörte bzw. Lieblingssender.",
        input_schema={"type": "object", "additionalProperties": False, "properties": {
            "station": {"type": "string", "maxLength": 80}}}, handler=play))
    registry.register(Capability(
        name="media.radio_next", domain="media", risk_class="R0", side_effects="reversible", timeout_s=20.0,
        description="Wechselt zum nächsten Lieblingssender (oder einem bekannten deutschen Sender).",
        input_schema={"type": "object", "additionalProperties": False, "properties": {}}, handler=next_station))
    registry.register(Capability(
        name="media.radio_favorite", domain="media", risk_class="R0", side_effects="reversible",
        description="Lieblingssender: merken (add, ohne station: der laufende), entfernen (remove) oder auflisten (list).",
        input_schema={"type": "object", "additionalProperties": False, "required": ["action"], "properties": {
            "action": {"enum": ["add", "remove", "list"]}, "station": {"type": "string", "maxLength": 80}}},
        handler=favorite))
    registry.register(Capability(
        name="media.radio_stop", domain="media", risk_class="R0", side_effects="reversible",
        description="Beendet das Radio im Browser.", input_schema={"type": "object", "additionalProperties": False,
                                                                    "properties": {}}, handler=stop))
