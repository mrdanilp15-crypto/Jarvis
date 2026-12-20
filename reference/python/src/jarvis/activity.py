"""Was JARVIS heute erledigt hat – für den Tagesrückblick („Wie war mein Tag?“).

Zählt nur erfolgreiche Aktionen je Fähigkeit und Tag (data/activity.json, 14 Tage). Keine Inhalte, keine Texte.
"""

from __future__ import annotations

import json
import os
from datetime import date, timedelta
from pathlib import Path


class ActivityLog:
    def __init__(self, path: Path | None = None, *, keep_days: int = 14) -> None:
        self.path, self.keep_days = path, keep_days
        self.days: dict[str, dict[str, int]] = {}
        try:
            if path and path.exists():
                self.days = {d: {k: int(v) for k, v in c.items()} for d, c in json.loads(path.read_text(encoding="utf-8")).items()}
        except (OSError, ValueError, AttributeError):
            self.days = {}

    def record(self, capability: str, day: date | None = None) -> None:
        key = (day or date.today()).isoformat()
        counts = self.days.setdefault(key, {})
        counts[capability] = counts.get(capability, 0) + 1
        oldest = ((day or date.today()) - timedelta(days=self.keep_days)).isoformat()
        self.days = {d: c for d, c in self.days.items() if d > oldest}
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.days), encoding="utf-8")
            os.replace(tmp, self.path)

    def week(self, today: date | None = None) -> dict[str, dict[str, int]]:
        """Die letzten 7 Tage (heute eingeschlossen): Tag -> {Fähigkeit: Anzahl}."""
        today = today or date.today()
        return {(today - timedelta(days=i)).isoformat(): dict(self.days.get((today - timedelta(days=i)).isoformat(), {}))
                for i in range(6, -1, -1)}

    def on(self, day: date | None = None) -> dict[str, int]:
        return dict(self.days.get((day or date.today()).isoformat(), {}))
