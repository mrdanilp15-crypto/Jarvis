"""JARVIS trainiert sich selbst – lokal auf dem eigenen PC, ohne Cloud.

Zwei Trainings, beide nur mit Ihren eigenen Daten und nur, wenn genug Neues da ist:

- **Sprachmodell** (LoRA auf Llama 3.1 8B): aus data/training.jsonl – Ihre Sätze, JARVIS' Antworten und Werkzeuge.
  „Das war falsch“-Einträge fliegen raus. Ergebnis: ein Ollama-Modell „jarvis-eigen-…“ (Basis + Adapter).
- **Spracherkennung** (Whisper small): aus den aufgenommenen Sätzen (data/voice) mit dem Text, der zum Befehl
  geführt hat – gelernte Hörfehler korrigieren die Beschriftung. Ergebnis: data/models/whisper-jarvis.

Übernommen wird ein neues Modell nur, wenn es im Test mindestens so gut ist wie das bisherige. Das Training selbst
läuft in einer eigenen Python-Umgebung mit PyTorch/CUDA („JARVIS Training einrichten.cmd“) als eigener Prozess
(training_jobs.py) – der JARVIS-Server bleibt dabei bedienbar.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import wave
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("jarvis.selftrain")

BASE_HF = "unsloth/Meta-Llama-3.1-8B-Instruct-bnb-4bit"  # passt zum Ollama-Modell llama3.1:8b (Adapter-Format)
BASE_OLLAMA = "llama3.1:8b"
MIN_LLM_EXAMPLES = 200
MIN_SPEECH_CLIPS = 80
SYSTEM = "Du bist JARVIS, ein höflicher, knapper Assistent. Du sprichst Deutsch und siezt den Nutzer."


# ----------------------------------------------------------------------------------------------- Aufnahmen
class ClipStore:
    """Gesprochene Sätze der lokalen Spracherkennung (16 kHz, mono) mit erkanntem Text – fürs Whisper-Training."""

    def __init__(self, root: Path | None, *, enabled: bool = True, limit: int = 5000) -> None:
        self.root, self.enabled, self.limit = root, enabled and root is not None, limit

    def add(self, pcm: bytes, text: str, rate: int = 16000) -> str | None:
        if not self.enabled or not text.strip() or not 0.5 <= len(pcm) / 2 / rate <= 20:
            return None
        assert self.root is not None
        self.root.mkdir(parents=True, exist_ok=True)
        name = datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".wav"
        with wave.open(str(self.root / name), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(rate)
            f.writeframes(pcm)
        with (self.root / "index.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"file": name, "text": text.strip()}, ensure_ascii=False) + "\n")
        return name

    def entries(self) -> list[dict[str, str]]:
        index = self.root / "index.jsonl" if self.root else None
        if index is None or not index.exists():
            return []
        rows = []
        for line in index.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if (self.root / row.get("file", "")).exists():
                rows.append(row)
        return rows[-self.limit:]


# ----------------------------------------------------------------------------------------------- Datensätze
def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _norm(text: str) -> str:
    return re.sub(r"[^\wäöüß ]+", "", text.lower()).strip()


def build_llm_dataset(training: Path, out: Path) -> int:
    """Chat-Beispiele (Hugging-Face-Format, auch mit Werkzeugaufrufen) – ohne als falsch markierte und doppelte."""
    rows = _read_jsonl(training)
    wrong = {_norm(r["wrong"]) for r in rows if "wrong" in r}
    seen: set[str] = set()
    examples = []
    for r in rows:
        said, reply = (r.get("said") or "").strip(), (r.get("reply") or "").strip()
        key = _norm(said)
        if not said or not reply or key in wrong or key in seen or re.match(r"^das (?:war|ist) falsch", key):
            continue
        if "zurückgezogen" in reply or "nicht ausgeführt" in reply:
            continue
        seen.add(key)
        messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": said}]
        tools = [t for t in r.get("tools") or [] if t.get("capability")]
        if tools:
            messages.append({"role": "assistant", "content": "", "tool_calls": [
                {"type": "function", "function": {"name": t["capability"], "arguments": t.get("arguments") or {}}}
                for t in tools]})
            messages.append({"role": "tool", "content": "ok"})
        messages.append({"role": "assistant", "content": reply})
        examples.append({"messages": messages})
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in examples), encoding="utf-8")
    return len(examples)


def build_speech_dataset(clips: ClipStore, training: Path, fixes: dict[str, str], out: Path) -> int:
    """Aufnahme + richtiger Text: gelernter Hörfehler -> korrigierter Satz; sonst nur Sätze, die JARVIS verstanden
    hat (Befehl ausgeführt bzw. nicht als falsch markiert)."""
    rows = _read_jsonl(training)
    wrong = {_norm(r["wrong"]) for r in rows if "wrong" in r}
    understood = {_norm(r["said"]) for r in rows if r.get("said") and (r.get("tools") or r.get("route") == "fast_path")}
    fixed = {_norm(k): v for k, v in fixes.items()}
    data = []
    for clip in clips.entries():
        wake = re.match(r"^(?:(?:hey|ok|okay)\W+)?jarvis\W*", clip["text"], re.I)
        spoken = clip["text"][wake.end():] if wake else clip["text"]
        heard = _norm(spoken)
        if heard in fixed:
            text = ("Jarvis, " if wake else "") + fixed[heard]
        elif heard in understood and heard not in wrong:
            text = clip["text"]
        else:
            continue
        data.append({"audio": str(clips.root / clip["file"]), "text": text})
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(d, ensure_ascii=False) + "\n" for d in data), encoding="utf-8")
    return len(data)


# ----------------------------------------------------------------------------------------------- Ablauf
def train_python() -> Path | None:
    """Python der Trainings-Umgebung (PyTorch + CUDA) – None, solange sie nicht eingerichtet ist."""
    if env := os.environ.get("JARVIS_TRAIN_PYTHON"):
        return Path(env) if Path(env).exists() else None
    home = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share")) / "JARVIS" / "train-venv"
    for candidate in (home / "Scripts" / "python.exe", home / "bin" / "python"):
        if candidate.exists():
            return candidate
    return None


class SelfTrainer:
    def __init__(self, data_dir: Path, *, clips: ClipStore, fixes: Callable[[], dict[str, str]],
                 evaluate: Callable[[list[str]], Awaitable[dict[str, int]]] | None = None,
                 activate_llm: Callable[[str], Awaitable[None]] | None = None,
                 activate_whisper: Callable[[Path], None] | None = None,
                 current_llm: Callable[[], str] | None = None, current_whisper: Callable[[], str] | None = None,
                 python: Callable[[], Path | None] = train_python) -> None:
        self.dir = data_dir / "selftrain"
        self.data_dir, self.clips, self.fixes = data_dir, clips, fixes
        self.evaluate, self.activate_llm, self.activate_whisper, self.python = evaluate, activate_llm, activate_whisper, python
        self.current_llm, self.current_whisper = current_llm, current_whisper
        self.state_path = self.dir / "state.json"
        self.state: dict[str, Any] = {"running": None, "progress": 0.0, "message": "", "last": {}, "trained_on": {}}
        try:
            if self.state_path.exists():
                self.state.update(json.loads(self.state_path.read_text(encoding="utf-8")))
                self.state["running"] = None  # nach einem Neustart läuft nichts mehr
        except (OSError, ValueError):
            pass
        self._task: asyncio.Task | None = None

    def _save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")

    def counts(self) -> dict[str, int]:
        training = self.data_dir / "training.jsonl"
        return {"llm": sum(1 for r in _read_jsonl(training) if r.get("said")), "speech": len(self.clips.entries())}

    def snapshot(self) -> dict[str, Any]:
        counts = self.counts()
        trained = self.state.get("trained_on", {})
        return {**{k: v for k, v in self.state.items() if k != "trained_on"}, "ready": self.python() is not None,
                "examples": counts, "new": {k: counts[k] - int(trained.get(k, 0)) for k in counts},
                "minimum": {"llm": MIN_LLM_EXAMPLES, "speech": MIN_SPEECH_CLIPS}}

    def due(self) -> list[str]:
        snap = self.snapshot()
        return [k for k in ("llm", "speech") if snap["new"][k] >= snap["minimum"][k]]

    def start(self, kinds: list[str], *, force: bool = False) -> dict[str, Any]:
        if self.state["running"]:
            return {"started": False, "reason": "running", **self.snapshot()}
        if self.python() is None:
            return {"started": False, "reason": "not_installed", **self.snapshot()}
        kinds = [k for k in kinds if force or k in self.due()]
        if not kinds:
            return {"started": False, "reason": "not_enough", **self.snapshot()}
        self.state.update(running=kinds[0], progress=0.0, message="Bereite die Daten vor …")
        self._save()
        self._task = asyncio.create_task(self._run(kinds))
        return {"started": True, "kinds": kinds, **self.snapshot()}

    async def _run(self, kinds: list[str]) -> None:
        for kind in kinds:
            self.state.update(running=kind, progress=0.0)
            try:
                outcome = await (self._llm() if kind == "llm" else self._speech())
            except Exception as exc:  # Training darf JARVIS nie stören
                log.exception("Selbsttraining %s fehlgeschlagen", kind)
                outcome = {"ok": False, "message": f"Fehlgeschlagen: {exc}"}
            outcome["at"] = datetime.now().isoformat(timespec="minutes")
            self.state["last"][kind] = outcome
            if outcome.get("ok") is not None:
                self.state["trained_on"][kind] = self.counts()[kind]
            self._save()
        self.state.update(running=None, progress=1.0, message="")
        self._save()

    async def _job(self, *args: str) -> dict[str, Any]:
        """training_jobs.py als eigener Prozess; liest PROGRESS/MESSAGE/RESULT-Zeilen."""
        python = self.python()
        assert python is not None
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1]), "PYTHONIOENCODING": "utf-8"}
        proc = await asyncio.create_subprocess_exec(str(python), "-m", "jarvis.training_jobs", *args, env=env,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        result: dict[str, Any] = {}
        logfile = self.dir / "log.txt"
        assert proc.stdout is not None
        with logfile.open("a", encoding="utf-8") as logf:
            async for raw in proc.stdout:
                line = raw.decode("utf-8", "replace").rstrip()
                logf.write(line + "\n")
                if line.startswith("PROGRESS "):
                    self.state["progress"] = min(1.0, float(line.split()[1]))
                elif line.startswith("MESSAGE "):
                    self.state["message"] = line[8:]
                elif line.startswith("RESULT "):
                    result = json.loads(line[7:])
        code = await proc.wait()
        if code != 0 and not result:
            result = {"error": f"Trainingsprozess endete mit Code {code} – Details in data/selftrain/log.txt"}
        return result

    async def _llm(self) -> dict[str, Any]:
        dataset = self.dir / "llm.jsonl"
        if build_llm_dataset(self.data_dir / "training.jsonl", dataset) < 20:
            return {"ok": None, "message": "Zu wenige brauchbare Gespräche."}
        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        out = self.dir / f"llm-{stamp}"
        result = await self._job("llm", "--data", str(dataset), "--out", str(out), "--base", BASE_HF)
        if result.get("error"):
            return {"ok": False, "message": result["error"]}
        name = f"jarvis-eigen-{stamp.lower()}"
        self.state["message"] = "Baue das Ollama-Modell …"
        out.mkdir(parents=True, exist_ok=True)
        (out / "Modelfile").write_text(f"FROM {BASE_OLLAMA}\nADAPTER {out / 'adapter'}\n", encoding="utf-8")
        for command in (["ollama", "pull", BASE_OLLAMA], ["ollama", "create", name, "-f", str(out / "Modelfile")]):
            proc = await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.DEVNULL,
                                                        stderr=asyncio.subprocess.PIPE)
            _, err = await proc.communicate()
            if proc.returncode != 0:
                return {"ok": False, "message": f"Ollama: {err.decode(errors='replace')[:200]}"}
        if self.evaluate is None or self.activate_llm is None:
            return {"ok": True, "model": name, "active": False, "message": f"{name} ist fertig."}
        self.state["message"] = "Teste das neue Modell gegen das bisherige …"
        current = self.current_llm() if self.current_llm else BASE_OLLAMA
        scores = await self.evaluate([current, name])
        better = scores.get(name, -1) >= scores.get(current, 0)
        if better:
            await self.activate_llm(name)
        return {"ok": True, "model": name, "active": better, "scores": scores,
                "message": (f"{name} ist jetzt aktiv ({scores.get(name)} statt {scores.get(current)} Testaufgaben richtig)."
                            if better else f"{name} war im Test schlechter – das bisherige Modell bleibt.")}

    async def _speech(self) -> dict[str, Any]:
        dataset = self.dir / "speech.jsonl"
        if build_speech_dataset(self.clips, self.data_dir / "training.jsonl", self.fixes(), dataset) < 30:
            return {"ok": None, "message": "Zu wenige verstandene Aufnahmen."}
        out = self.data_dir / "models" / "whisper-jarvis-neu"
        current = self.current_whisper() if self.current_whisper else "medium"
        result = await self._job("speech", "--data", str(dataset), "--out", str(out), "--current", current)
        if result.get("error"):
            return {"ok": False, "message": result["error"]}
        base, new = result.get("wer_base"), result.get("wer_new")
        if base is None or new is None or new > base:
            return {"ok": True, "active": False, "message": "Die neue Spracherkennung war im Test nicht besser – die alte bleibt."}
        target = self.data_dir / "models" / "whisper-jarvis"
        if target.exists():
            import shutil

            shutil.rmtree(target, ignore_errors=True)
        out.rename(target)
        if self.activate_whisper is not None:
            self.activate_whisper(target)
        return {"ok": True, "active": True, "message": f"Neue Spracherkennung aktiv: Fehlerquote {new:.0%} statt {base:.0%}."}

    async def nightly(self, clock: Callable[[], datetime], hour: int = 3) -> None:
        """Jede Nacht gegen 3 Uhr: trainieren, was genug neue Daten hat."""
        last_day = None
        while True:
            now = clock()
            if now.hour == hour and now.date() != last_day:
                last_day = now.date()
                if self.due():
                    log.info("Nächtliches Selbsttraining: %s", self.start(self.due()))
            await asyncio.sleep(300)


def register_selftrain_capabilities(registry: Any, trainer: SelfTrainer) -> None:
    from .tools import Capability, InvocationContext

    async def train(args: dict[str, Any], ctx: InvocationContext) -> Any:
        kind = args.get("kind", "all")
        return trainer.start(["llm", "speech"] if kind == "all" else [kind], force=bool(args.get("force")))

    async def status(args: dict[str, Any], ctx: InvocationContext) -> Any:
        return trainer.snapshot()

    registry.register(Capability(
        name="system.train", domain="system", risk_class="R1", side_effects="reversible", timeout_s=10.0,
        description="Startet das Selbsttraining (Sprachmodell und/oder Spracherkennung) mit den eigenen Gesprächen.",
        input_schema={"type": "object", "additionalProperties": False, "properties": {
            "kind": {"enum": ["all", "llm", "speech"]}, "force": {"type": "boolean"}}}, handler=train))
    registry.register(Capability(
        name="system.train_status", domain="system", risk_class="R0",
        description="Stand des Selbsttrainings: gesammelte Beispiele, läuft gerade, letztes Ergebnis.",
        input_schema={"type": "object", "additionalProperties": False, "properties": {}}, handler=status))


if __name__ == "__main__":  # pragma: no cover – Hilfe für die Kommandozeile
    print(__doc__, file=sys.stderr)
