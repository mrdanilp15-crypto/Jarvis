"""2.17: selbst dazulernen – Fakten, Verlauf, gelernte Befehle."""
import asyncio
from datetime import date, timedelta

import pytest

from jarvis.learning import History, LearnedCommands, extract_fact
from jarvis.orchestrator import TurnRequest
from jarvis.style import JarvisStyle, second_person
from jarvis.testing import ScriptedProvider, say

from conftest import ALEX


@pytest.mark.parametrize("text,fact", [
    ("Ich wohne in Memmingen.", "Ich wohne in Memmingen"), ("Jarvis, mein Hund heißt Bello", "Mein Hund heißt Bello"),
    ("Übrigens, ich mag keine Tomaten", "Ich mag keine Tomaten"), ("Mein Lieblingsessen ist Lasagne", "Mein Lieblingsessen ist Lasagne"),
    ("Ich arbeite als Mechatroniker", "Ich arbeite als Mechatroniker"),
])
def test_personal_facts_are_recognised(text, fact):
    assert extract_fact(text) == fact


@pytest.mark.parametrize("text", ["Ich habe Hunger", "Ich bin müde", "Mein Passwort ist 1234", "Ich liebe dich", "Ich bin hier",
                                  "Ich bin krank", "Wie wird das Wetter?", "Ich mag dich"])
def test_no_facts_from_moods_secrets_or_questions(text):
    assert extract_fact(text) is None


def test_confirmation_in_second_person():
    assert second_person("Ich mag keine Tomaten") == "Sie mögen keine Tomaten"
    assert JarvisStyle().fact_noted("Mein Hund heißt Bello") == "Notiert, Sir: Ihr Hund heißt Bello."


def test_history_survives_restart(tmp_path):
    history = History(tmp_path / "h.db")
    history.add("user:alex", "Wie wird das Wetter im Urlaub?", "Sonnig.")
    history.close()
    again = History(tmp_path / "h.db")
    assert again.recent("user:alex") == [("Wie wird das Wetter im Urlaub?", "Sonnig.")]
    assert again.on("user:alex", date.today())[0][1] == "Wie wird das Wetter im Urlaub?"
    assert again.search("user:alex", "urlaub")[0][1].startswith("Wie wird")
    assert again.recent("user:other") == []


def test_learned_commands_only_safe_ones(tmp_path):
    learned = LearnedCommands(tmp_path / "l.json")
    assert learned.learn("Mach es mal gemütlich", "home.set_light", {"entity_ids": ["light.wz"], "on": False})
    assert not learned.learn("Erinner mich an den Müll", "reminder.create", {"text": "Müll", "at": "x"})
    assert LearnedCommands(tmp_path / "l.json").match("Jarvis, mach es mal gemütlich!")["capability"] == "home.set_light"
    assert learned.forget("mach es mal gemütlich") and learned.match("Mach es mal gemütlich") is None


def _orchestrator(orchestrator, tmp_path):
    orchestrator.style = JarvisStyle()
    orchestrator.history = History(tmp_path / "h.db")
    orchestrator.learned = LearnedCommands(tmp_path / "l.json")
    return orchestrator


def test_language_model_command_is_learned_then_unlearned(orchestrator, situation, tmp_path):
    from jarvis.feedback import FeedbackStore
    from jarvis.testing import call_tool

    orc = _orchestrator(orchestrator, tmp_path)
    orc.feedback = FeedbackStore(tmp_path / "f.json")
    llm = ScriptedProvider([call_tool("home.set_light", {"entity_ids": ["light.kueche"], "on": True}), say("Erledigt.")])
    run = lambda text, provider: asyncio.run(orc.handle_turn(TurnRequest(text, "s1", ALEX), provider=provider, situation=situation))  # noqa: E731
    first = run("Ich brauch Licht beim Kochen", llm)
    assert first.route.startswith("llm") and orc.learned.match("Ich brauch Licht beim Kochen")
    again = run("Ich brauch Licht beim Kochen", ScriptedProvider([]))
    assert again.route == "fast_path" and [a.capability for a in again.actions] == ["home.set_light"]
    wrong = run("Das war falsch", ScriptedProvider([]))
    assert "verlernt" in wrong.text and orc.learned.match("Ich brauch Licht beim Kochen") is None


def test_facts_are_remembered_and_history_seeds_new_sessions(orchestrator, situation, tmp_path):
    from jarvis.capabilities import register_memory_capabilities
    from jarvis.memory import HashingEmbedder, InMemoryMemoryStore, MemoryService

    orc = _orchestrator(orchestrator, tmp_path)
    service = MemoryService(InMemoryMemoryStore(), HashingEmbedder())
    register_memory_capabilities(orc.registry, service)
    result = asyncio.run(orc.handle_turn(TurnRequest("Ich wohne in Memmingen", "s2", ALEX), provider=ScriptedProvider([]),
                                         situation=situation))
    assert result.text == "Notiert, Sir: Sie wohnen in Memmingen."
    assert [i.content for i in asyncio.run(service.everything(user_id="alex"))] == ["Ich wohne in Memmingen"]
    llm = ScriptedProvider([say("Gern.")])
    asyncio.run(orc.handle_turn(TurnRequest("Erzähl mir was über Bienen", "neue-sitzung", ALEX), provider=llm, situation=situation))
    seen = [getattr(t, "text", "") for t in llm.requests[0]["transcript"]]
    assert "Ich wohne in Memmingen" in seen


def test_misheard_sentence_is_learned(orchestrator, situation, tmp_path):
    from dataclasses import replace

    from jarvis.learning import SpeechFixes

    orc = _orchestrator(orchestrator, tmp_path)
    orc.speech_fixes = SpeechFixes(tmp_path / "s.json")
    run = lambda text, provider, at: asyncio.run(orc.handle_turn(  # noqa: E731
        TurnRequest(text, "s3", ALEX), provider=provider, situation=replace(situation, now=at)))
    t0 = situation.now
    run("Mach das Licht in der Küsse an", ScriptedProvider([say("Wie bitte?")]), t0)
    run("Mach das Licht in der Küche an", ScriptedProvider([]), t0 + timedelta(seconds=8))
    fixed = run("Mach das Licht in der Küsse an", ScriptedProvider([]), t0 + timedelta(minutes=5))
    assert fixed.route == "fast_path" and fixed.actions[0].capability == "home.set_light"


def test_habit_is_offered_once_and_becomes_a_protocol(orchestrator, situation, tmp_path):
    from dataclasses import replace

    from jarvis.learning import Habits
    from jarvis.protocols import ProtocolStore

    orc = _orchestrator(orchestrator, tmp_path)
    orc.habits, orc.protocols = Habits(tmp_path / "hb.json"), ProtocolStore(tmp_path / "p.json")
    texts = []
    for day, minute in ((0, 2), (1, 10), (2, 0)):
        at = situation.now.replace(hour=7, minute=minute) + timedelta(days=day)
        result = asyncio.run(orc.handle_turn(TurnRequest("Mach das Licht in der Küche an", f"h{day}", ALEX),
                                             provider=ScriptedProvider([]), situation=replace(situation, now=at)))
        texts.append(result.text)
    assert "Soll ich das künftig von selbst erledigen?" in texts[-1] and "gegen 07:00 Uhr" in texts[-1]
    yes = asyncio.run(orc.handle_turn(TurnRequest("Ja", "h2", ALEX), provider=ScriptedProvider([]), situation=situation))
    assert "von selbst" in yes.text
    saved = orc.protocols.items[-1]
    assert saved.steps == ["Mach das Licht in der Küche an"] and saved.schedule["time"] == "07:00"


def test_training_log_collects_and_marks_wrong(orchestrator, situation, tmp_path):
    import json

    from jarvis.feedback import FeedbackStore
    from jarvis.learning import TrainingLog

    orc = _orchestrator(orchestrator, tmp_path)
    orc.training, orc.feedback = TrainingLog(tmp_path / "t.jsonl"), FeedbackStore(tmp_path / "f.json")
    for text in ("Mach das Licht in der Küche an", "Das war falsch"):
        asyncio.run(orc.handle_turn(TurnRequest(text, "t1", ALEX), provider=ScriptedProvider([]), situation=situation))
    lines = [json.loads(line) for line in (tmp_path / "t.jsonl").read_text(encoding="utf-8").splitlines()]
    assert lines[0]["tools"][0]["capability"] == "home.set_light" and lines[1] == {**lines[1], "wrong": "Mach das Licht in der Küche an"}
    assert orc.training.count() == 2


@pytest.mark.parametrize("text", ["Ich hätt gern eine Shisha und Musik dazu.", "OK. Ein Lied.", "Nein, such ein Lied aus.",
                                  "Spiel mir mal ein Lied"])
def test_music_wishes_from_the_chat(text):
    from jarvis.fastpath import FastPath

    assert FastPath({}, {}).match(text).capability == "media.radio"


@pytest.mark.parametrize("reply,claimed", [
    ("Selbstverständlich, Sir. Ich stelle den Rauchmelder aus und sorge für Luft.", True),
    ("Ich werde ein passendes Musikstück finden und starten lassen.", True),
    ("Ich kümmere mich um Ihre Bockshornakazie, Sir.", True),
    ("Möchten Sie, dass ich einen Timer stelle?", False), ("Ich stelle mir das schön vor.", False),
])
def test_invented_actions_are_retracted(orchestrator, situation, reply, claimed):
    result = asyncio.run(orchestrator.handle_turn(TurnRequest("Ja, ich rauch jetzt erstmal eine Shisha", "c1", ALEX),
                                                  provider=ScriptedProvider([say(reply)]), situation=situation))
    assert result.retracted is claimed
    if claimed:
        assert "nichts mit mir verbunden" in result.text


def test_wrong_model_math_is_replaced(orchestrator, situation):
    from jarvis.calc import register_calc_capabilities
    if orchestrator.registry.get("info.calc") is None:
        register_calc_capabilities(orchestrator.registry)
    reply = "Für 3940 mm x 1750 mm x 1730 mm ergibt das 12.747,8 Kubikmeter. Haben Sie weitere Maße?"
    result = asyncio.run(orchestrator.handle_turn(TurnRequest("Was passt da rein?", "c9", ALEX),
                                                  provider=ScriptedProvider([say(reply)]), situation=situation))
    assert result.retracted and "verrechnet" in result.text and "11,93 Kubikmeter" in result.text
    follow = asyncio.run(orchestrator.handle_turn(TurnRequest("Es ist ein Schuttcontainer, Boden 3000", "c9", ALEX),
                                                  provider=ScriptedProvider([]), situation=situation))
    assert round(follow.actions[0].result["value"], 2) == 10.51


def test_questions_about_me_are_answered_from_memory(orchestrator, situation):
    from jarvis.capabilities import register_memory_capabilities  # noqa: F401
    if orchestrator.memory is None:
        pytest.skip("Testaufbau ohne Gedächtnis")
    run = lambda t: asyncio.run(orchestrator.handle_turn(TurnRequest(t, "m1", ALEX), provider=ScriptedProvider([]),  # noqa: E731
                                                          situation=situation)).text
    assert "noch nicht verraten" in run("Wie heißt mein Hund?")
