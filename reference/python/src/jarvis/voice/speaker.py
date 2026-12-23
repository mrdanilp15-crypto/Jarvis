"""Stimmprofile: erkennt grob, wer spricht (Spektral-Fingerabdruck, Kosinus-Ähnlichkeit).

Bewusst einfach und lokal – zum Personalisieren („Hallo Anna“), nicht als Sicherheitsmerkmal:
ähnliche Stimmen und Aufnahmen kann es verwechseln."""
from __future__ import annotations

import json
import math
from pathlib import Path

RATE = 16000
BANDS = 32
THRESHOLD = 0.93


def fingerprint(pcm: bytes) -> list[float] | None:
    try:
        import numpy as np
    except ImportError:  # ohne lokale Spracherkennung (Whisper) gibt es auch kein numpy
        return None
    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    frame, hop = 512, 256
    if len(audio) < RATE // 2:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(audio, frame)[::hop] * np.hanning(frame)
    energy = (frames ** 2).mean(axis=1)
    voiced = frames[energy > max(energy.mean() * 0.5, 1e-6)]
    if len(voiced) < 10:
        return None
    spectrum = np.abs(np.fft.rfft(voiced, axis=1)) ** 2
    freqs = np.fft.rfftfreq(frame, 1 / RATE)
    edges = 700 * (10 ** (np.linspace(2595 * np.log10(1 + 80 / 700), 2595 * np.log10(1 + 7600 / 700), BANDS + 1) / 2595) - 1)
    bands = np.stack([spectrum[:, (freqs >= lo) & (freqs < hi)].sum(axis=1) for lo, hi in zip(edges[:-1], edges[1:])], axis=1)
    logs = np.log(bands + 1e-9)
    cep = logs - logs.mean(axis=1, keepdims=True)  # Lautstärke herausrechnen
    vec = np.concatenate([cep.mean(axis=0), cep.std(axis=0)])
    vec = vec - vec.mean()
    norm = float(np.linalg.norm(vec)) or 1.0
    return [float(x) / norm for x in vec]


def similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    return dot / ((math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))) or 1.0)


class SpeakerBook:
    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.profiles: dict[str, dict] = {}
        self.source = lambda: None  # liefert das PCM des letzten gesprochenen Satzes (lokale Erkennung)
        if path is not None and path.exists():
            try:
                self.profiles = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.profiles = {}

    def _save(self) -> None:
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.profiles, ensure_ascii=False), encoding="utf-8")

    def enroll(self, name: str, pcm: bytes | None) -> int | None:
        """Fügt eine Probe hinzu; gibt die Zahl der Proben zurück oder None (zu kurz/keine Aufnahme)."""
        vec = fingerprint(pcm) if pcm else None
        if vec is None:
            return None
        entry = self.profiles.setdefault(name, {"vec": [0.0] * len(vec), "n": 0})
        n = entry["n"]
        entry["vec"] = [(old * n + new) / (n + 1) for old, new in zip(entry["vec"], vec)]
        entry["n"] = n + 1
        self._save()
        return entry["n"]

    def identify(self, pcm: bytes | None) -> tuple[str | None, float]:
        vec = fingerprint(pcm) if pcm else None
        if vec is None or not self.profiles:
            return None, 0.0
        name, score = max(((n, similarity(vec, p["vec"])) for n, p in self.profiles.items()), key=lambda t: t[1])
        return (name if score >= THRESHOLD else None), score

    def forget(self, name: str) -> bool:
        hit = next((n for n in self.profiles if n.lower() == name.lower()), None)
        if hit is None:
            return False
        del self.profiles[hit]
        self._save()
        return True
