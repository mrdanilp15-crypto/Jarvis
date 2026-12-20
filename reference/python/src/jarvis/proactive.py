"""Von sich aus Bescheid sagen: anstehende Termine, Regen in Kürze, volle Festplatte – mit Ruhezeit und An/Aus."""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


class Proactive:
    def __init__(self, path: Path | None, tell: Callable[[str], Awaitable[None]], *, clock: Callable[[], datetime],
                 events: Callable[[datetime, datetime], Awaitable[list[Any]]] | None = None,
                 weather: Callable[[], Awaitable[dict[str, Any] | None]] | None = None,
                 disks: Callable[[], list[dict[str, Any]]] | None = None, interval_s: float = 300.0) -> None:
        self.path, self.tell, self.clock = path, tell, clock
        self.events, self.weather, self.disks, self.interval_s = events, weather, disks, interval_s
        self.enabled, self.quiet = True, (22, 7)
        self.sent: dict[str, str] = {}  # Schlüssel -> Datum (jede Meldung nur einmal)
        if path is not None and path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                self.enabled = data.get("enabled", True)
                self.sent = data.get("sent", {})
            except (OSError, ValueError):
                pass

    def _save(self) -> None:
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"enabled": self.enabled, "sent": self.sent}, ensure_ascii=False), encoding="utf-8")

    def set_enabled(self, on: bool) -> None:
        self.enabled = on
        self._save()

    def quiet_now(self, now: datetime) -> bool:
        start, end = self.quiet
        return now.hour >= start or now.hour < end

    async def _say(self, key: str, text: str, now: datetime) -> bool:
        if key in self.sent:
            return False
        self.sent[key] = now.date().isoformat()
        cutoff = (now - timedelta(days=3)).date().isoformat()
        self.sent = {k: v for k, v in self.sent.items() if v >= cutoff}
        self._save()
        await self.tell(text)
        return True

    async def check(self) -> list[str]:
        now = self.clock()
        if not self.enabled or self.quiet_now(now):
            return []
        said: list[str] = []
        if self.events is not None:
            try:
                for event in await self.events(now + timedelta(minutes=20), now + timedelta(minutes=40)):
                    if getattr(event, "all_day", False):
                        continue
                    minutes = max(1, round((event.start - now).total_seconds() / 60))
                    where = f" ({event.location})" if getattr(event, "location", "") else ""
                    text = f"In {minutes} Minuten: {event.title}{where}. Denken Sie an den Weg."
                    if await self._say(f"event|{event.title}|{event.start.isoformat()}", text, now):
                        said.append(text)
            except Exception:
                log.warning("Termin-Hinweis fehlgeschlagen", exc_info=True)
        if self.weather is not None:
            try:
                data = await self.weather() or {}
                hours = data.get("hourly") or []
                now_rain = (hours[0].get("rain_pct") or 0) if hours else 0
                soon = next((h for h in hours[1:3] if (h.get("rain_pct") or 0) >= 70), None)
                if soon is not None and now_rain < 40:
                    text = f"Gegen {soon['time']} Uhr wird es wahrscheinlich regnen ({soon['rain_pct']} %). Schirm nicht vergessen."
                    if await self._say(f"rain|{now.date()}|{soon['time'][:2]}", text, now):
                        said.append(text)
            except Exception:
                log.warning("Regen-Hinweis fehlgeschlagen", exc_info=True)
        if self.disks is not None:
            try:
                for disk in self.disks():
                    total, free = disk.get("total_gb") or 0, disk.get("free_gb") or 0
                    if total and free / total < 0.05:
                        text = f"Auf {disk['name']} sind nur noch {free:.0f} GB frei. Sagen Sie „Räum meinen Download-Ordner auf“ oder „Temp-Dateien löschen“."
                        if await self._say(f"disk|{disk['name']}|{now.date()}", text, now):
                            said.append(text)
            except Exception:
                log.warning("Speicher-Hinweis fehlgeschlagen", exc_info=True)
        return said

    async def run(self) -> None:
        while True:
            await asyncio.sleep(self.interval_s)
            await self.check()
