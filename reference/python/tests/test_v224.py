"""2.24: besser lernen – Nachdenken, Bedeutungs-Suche, Korrekturen, Rückfragen, Lernbericht, Prüfstand, Vorlieben."""
import json
from datetime import date, datetime

from jarvis import insight
from jarvis.learning import History, LearnedCommands, TrainingLog
from jarvis.testing import ScriptedProvider, say

from test_style import ask, make_orchestrator


def test_preferences_fill_after_three_uses(tmp_path):
    prefs = insight.Preferences(tmp_path / "p.json")
    morning = datetime(2026, 12, 21, 7, 30)
    for _ in range(3):
        prefs.record("media.radio", {"station": "Bayern 3"}, morning)
    assert prefs.fill("media.radio", {}, morning) == ({"station": "Bayern 3"}, "Bayern 3")
    assert prefs.fill("media.radio", {}, datetime(2026, 12, 21, 20, 0)) == ({}, None)  # abends noch nichts gelernt
    assert prefs.fill("media.radio", {"station": "FFH"}, morning)[1] is None  # ausdrücklich genannt bleibt
    assert insight.Preferences(tmp_path / "p.json").preferred("media.radio", morning) == "Bayern 3"
    assert prefs.summary() == ["Sender morgens: Bayern 3"]


def test_lessons_and_parsing(tmp_path):
    lessons = insight.Lessons(tmp_path / "l.json")
    parsed = insight.parse_lessons("Hier:\n- Daniel hört morgens Bayern 3.\n- nichts\n* Er mag kurze Antworten.")
    assert parsed == ["Daniel hört morgens Bayern 3.", "Er mag kurze Antworten."]
    assert lessons.add(parsed, date(2026, 12, 20)) == parsed
    assert lessons.add(["Daniel hört morgens Bayern 3"], date(2026, 12, 21)) == []  # schon bekannt
    assert insight.parse_lessons("- nichts") == []


def test_clarify_helpers():
    assert insight.clarify_candidates("Mach es wärmer", []) == []
    assert insight.clarify_candidates("Mach das Lich an", [])[0] == "Mach das Licht an"
    assert insight.clarify_candidates("Stell einen Timmer auf 15 Minuten", []) == ["Stell einen Timer auf 15 Minuten"]
    options = ["Mach das Licht an", "Mach das Licht aus"]
    assert insight.clarify_choice("Das zweite", options) == "Mach das Licht aus"
    assert insight.clarify_choice("Ja", options) == "Mach das Licht an"
    assert insight.clarify_choice("Nein", options) is False
    assert insight.clarify_choice("Wie spät ist es?", options) is None


def test_clarify_then_learn():
    orc = make_orchestrator()
    orc.learned = LearnedCommands(None)
    asked = ask(orc, "Mach das Lich an")
    assert asked.text.startswith("Meinten Sie „Mach das Licht an“") and asked.awaiting_reply
    done = ask(orc, "Ja")
    assert done.route == "fast_path" and done.actions[0].capability == "home.set_light"
    assert "bedeutet ab jetzt" in done.text
    assert orc.learned.match("Mach das Lich an")["capability"] == "home.set_light"


def test_correction_runs_and_learns():
    orc = make_orchestrator()
    orc.learned = LearnedCommands(None)
    ask(orc, "Ich brauche Helligkeit", llm=ScriptedProvider([say("Gern.")]))
    fixed = ask(orc, "Nein, ich meinte mach das Licht an")
    assert fixed.route == "fast_path" and fixed.actions[0].capability == "home.set_light"
    assert orc.learned.match("Ich brauche Helligkeit")["capability"] == "home.set_light"


def test_reflection_and_report(tmp_path):
    orc = make_orchestrator()
    orc.history = History(None)
    orc.lessons = insight.Lessons(None)
    orc.training = TrainingLog(tmp_path / "t.jsonl")
    for said in ("Spiel Bayern 3", "Mach das Licht an", "Wie wird das Wetter?"):
        orc.history.add("user:daniel", said, "Erledigt.", datetime(2026, 12, 20, 8, 0))
    learned = __import__("asyncio").run(orc.reflect(ScriptedProvider([say("- Daniel hört morgens Bayern 3.")]),
                                                    date(2026, 12, 20)))
    assert learned == ["Daniel hört morgens Bayern 3."]
    report = ask(orc, "Was hast du diese Woche gelernt?").text
    assert "Lehren" in report and "Bayern 3" in report


def test_personal_tests_from_training(tmp_path):
    path = tmp_path / "t.jsonl"
    log = TrainingLog(path)
    log.add("Mach Licht beim Kochen", "Erledigt.", "llm", [{"capability": "home.set_light", "arguments": {}}])
    log.add("Mir ist langweilig heute", "Wie wäre es mit Musik?", "llm", [])
    log.add("Mach Party", "Hm.", "llm", [{"capability": "media.radio", "arguments": {}}])
    log.mark_wrong("Mach Party")
    tests = insight.personal_tests(path)
    assert ("Mach Licht beim Kochen", {"home__set_light"}) in tests
    assert all(t[0] != "Mach Party" for t in tests)
    assert json.loads(path.read_text().splitlines()[-1])["wrong"] == "Mach Party"
