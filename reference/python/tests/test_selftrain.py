"""2.19: Selbsttraining – Datensätze, Ablauf, Übernahme nur bei besserem Test."""
import asyncio
import json
from pathlib import Path

import pytest

from jarvis.fastpath import FastPath
from jarvis.selftrain import ClipStore, SelfTrainer, build_llm_dataset, build_speech_dataset
from jarvis.style import JarvisStyle
from jarvis.training_jobs import _edit_distance


def write(path: Path, rows: list[dict]) -> Path:
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


def test_llm_dataset_skips_wrong_duplicates_and_retracted(tmp_path):
    training = write(tmp_path / "t.jsonl", [
        {"said": "Mach Licht an", "reply": "Erledigt.", "route": "llm", "tools": [{"capability": "home.set_light", "arguments": {"on": True}}]},
        {"said": "Mach Licht an", "reply": "Erledigt.", "route": "llm", "tools": []},
        {"said": "Erzähl einen Witz", "reply": "Kommt ein Pferd …", "route": "llm", "tools": []},
        {"said": "Spiel Radio", "reply": "Ich spiele Bob.", "route": "llm", "tools": []},
        {"wrong": "Spiel Radio"},
        {"said": "Das war falsch", "reply": "Notiert.", "route": "conversation", "tools": []},
    ])
    assert build_llm_dataset(training, tmp_path / "out.jsonl") == 2
    first = json.loads((tmp_path / "out.jsonl").read_text(encoding="utf-8").splitlines()[0])["messages"]
    assert first[2]["tool_calls"][0]["function"]["name"] == "home.set_light" and first[-1]["content"] == "Erledigt."


def test_speech_dataset_uses_fixed_and_understood_sentences(tmp_path):
    clips = ClipStore(tmp_path / "voice")
    pcm = b"\x00\x01" * 16000
    for text in ("Jarvis, Licht in der Küsse an", "Wie wird das Wetter", "Blabla unverständlich"):
        clips.add(pcm, text)
    clips.add(b"\x00" * 100, "zu kurz")
    training = write(tmp_path / "t.jsonl", [{"said": "Wie wird das Wetter", "reply": "Sonnig.", "route": "fast_path", "tools": []}])
    count = build_speech_dataset(clips, training, {"licht in der küsse an": "Licht in der Küche an"}, tmp_path / "s.jsonl")
    rows = [json.loads(line) for line in (tmp_path / "s.jsonl").read_text(encoding="utf-8").splitlines()]
    assert count == 2 and rows[0]["text"] == "Jarvis, Licht in der Küche an" and rows[1]["text"] == "Wie wird das Wetter"
    assert Path(rows[0]["audio"]).exists() and len(clips.entries()) == 3


class FakeTrainer(SelfTrainer):
    def __init__(self, tmp_path, result, scores):
        self.activated = []
        super().__init__(tmp_path, clips=ClipStore(tmp_path / "voice"), fixes=dict, python=lambda: Path("python"),
                         evaluate=self._evaluate, activate_llm=self._activate, current_llm=lambda: "qwen2.5:7b")
        self.result, self.scores = result, scores

    async def _evaluate(self, names):
        return self.scores

    async def _activate(self, name):
        self.activated.append(name)

    async def _job(self, *args):
        return self.result


@pytest.fixture
def data(tmp_path):
    write(tmp_path / "training.jsonl", [{"said": f"Satz {i}", "reply": f"Antwort {i}", "route": "llm", "tools": []}
                                        for i in range(250)])
    return tmp_path


def run_llm(trainer, monkeypatch):
    async def fake_exec(*args, **kwargs):
        class Proc:
            returncode = 0

            async def communicate(self):
                return b"", b""
        return Proc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    async def go():
        started = trainer.start(["llm"])
        await trainer._task
        return started

    return asyncio.run(go())


def test_new_model_only_when_not_worse(data, monkeypatch):
    better = FakeTrainer(data, {"adapter": "x"}, {"qwen2.5:7b": 5, "NEW": 0})
    better.scores = None

    async def evaluate(names):
        return {names[0]: 5, names[1]: 6}

    better.evaluate = evaluate
    assert run_llm(better, monkeypatch)["started"]
    assert better.activated and better.state["last"]["llm"]["active"] is True
    assert better.snapshot()["new"]["llm"] == 0 and better.state["running"] is None


def test_worse_model_is_not_used(data, monkeypatch):
    trainer = FakeTrainer(data, {"adapter": "x"}, {})

    async def evaluate(names):
        return {names[0]: 6, names[1]: 4}

    trainer.evaluate = evaluate
    run_llm(trainer, monkeypatch)
    assert trainer.activated == [] and "schlechter" in trainer.state["last"]["llm"]["message"]


def test_start_reasons(tmp_path):
    async def go():
        missing = SelfTrainer(tmp_path, clips=ClipStore(None), fixes=dict, python=lambda: None)
        assert missing.start(["llm"])["reason"] == "not_installed"
        ready = SelfTrainer(tmp_path, clips=ClipStore(None), fixes=dict, python=lambda: Path("python"))
        assert ready.start(["llm"])["reason"] == "not_enough"

    asyncio.run(go())
    text = JarvisStyle().train_text({"reason": "not_installed", "ready": False, "examples": {"llm": 3, "speech": 0},
                                     "new": {"llm": 3, "speech": 0}, "minimum": {"llm": 200, "speech": 80}})
    assert "JARVIS Training einrichten.cmd" in text and "3 Gespräche" in text


def test_voice_commands_and_helpers():
    fp = FastPath({}, {})
    assert fp.match("Jarvis, trainiere dich").capability == "system.train"
    assert fp.match("Wie weit ist das Training?").capability == "system.train_status"
    assert _edit_distance("mach das licht an".split(), "mach licht an".split()) == 1
