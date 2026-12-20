"""Türklingel und Bewegung an der Tür (Home Assistant): „Jemand steht vor der Tür“ – mit Kamerabild, wenn vorhanden."""
from __future__ import annotations

import re
import time
from typing import Any

DOOR_WORDS = re.compile(r"(?i)tür|tuer|door|eingang|klingel|bell|haustür|front|einfahrt|hof")


class DoorWatch:
    COOLDOWN_S = 120.0

    def __init__(self, clock: Any = time.monotonic) -> None:
        self.clock = clock
        self._last: dict[str, float] = {}

    @staticmethod
    def _kind(entity: str, new: dict[str, Any], old: dict[str, Any] | None) -> str | None:
        attrs = new.get("attributes") or {}
        name = f"{entity} {attrs.get('friendly_name', '')}"
        device_class = attrs.get("device_class", "")
        domain = entity.split(".", 1)[0]
        if domain == "event" and (device_class == "doorbell" or re.search(r"(?i)klingel|bell", name)):
            return "bell" if old is not None and new.get("state") != old.get("state") else None
        if domain != "binary_sensor" or new.get("state") != "on" or (old or {}).get("state") == "on":
            return None
        if device_class == "doorbell" or re.search(r"(?i)klingel|doorbell", name):
            return "bell"
        if device_class in ("motion", "occupancy", "presence") and DOOR_WORDS.search(name):
            return "motion"
        return None

    def notice(self, data: dict[str, Any], cameras: list[str]) -> tuple[str, str | None] | None:
        entity, new = data.get("entity_id", ""), data.get("new_state") or {}
        kind = self._kind(entity, new, data.get("old_state"))
        if kind is None:
            return None
        now = self.clock()
        if now - self._last.get(entity, -1e9) < self.COOLDOWN_S:
            return None
        self._last[entity] = now
        words = set(re.findall(r"[a-zäöü]{3,}", entity.lower())) - {"binary", "sensor", "event", "motion"}
        camera = next((c for c in cameras if words & set(re.findall(r"[a-zäöü]{3,}", c.lower()))), cameras[0] if cameras else None)
        text = "Es hat geklingelt – jemand steht vor der Tür." if kind == "bell" else "Bewegung an der Tür."
        return text, camera
