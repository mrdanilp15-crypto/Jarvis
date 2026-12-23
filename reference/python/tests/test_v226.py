"""2.26: Alltagssprache – Wecker am Morgen, Listen mit Kommas, mehrere Seiten, Gedächtnis, Rechnen in Worten."""

import asyncio
from datetime import datetime

import pytest

from jarvis.extras import extra_answer
from jarvis.fastpath import FastPath, conversation_intent
from jarvis.learning import fact_subject
from jarvis.llm.base import UserTurn
from jarvis.orchestrator import open_steps

from test_style import ask, make_orchestrator

NOW = datetime(2026, 12, 23, 17, 0).astimezone()


def match(text):
    return FastPath({}, {}).match(text, now=NOW)


@pytest.mark.parametrize("text, at", [
    ("Weck mich morgen um halb sieben", "2026-12-24T06:30"),
    ("Weck mich doch erst um sieben", "2026-12-24T07:00"),
    ("Weck mich morgen um 7", "2026-12-24T07:00"),
    ("Weck mich am Montag um 5", "2026-12-28T05:00"),
    ("Weck mich morgen um 15 Uhr", "2026-12-24T15:00"),
    ("Weck mich heute Abend um acht", "2026-12-23T20:00"),
    ("Weck mich um achtzehn Uhr", "2026-12-23T18:00"),
    ("Weck mich in 20 Minuten", "2026-12-23T17:20"),
    ("Stell den Wecker morgen auf halb sieben", None),
    ("Stell den Wecker auf halb sieben", "2026-12-24T06:30"),
])
def test_alarm_means_morning(text, at):
    m = match(text)
    if at is None:
        assert m is None or "18:30" not in str(m.arguments)
    else:
        assert m.capability == "reminder.create" and m.arguments["at"].startswith(at)


@pytest.mark.parametrize("text, capability, arguments", [
    ("Lösch alle Wecker", "timer.cancel", {"kind": "reminder", "label": "Aufstehen"}),
    ("Mach den Wecker aus", "timer.cancel", {"kind": "reminder", "label": "Aufstehen"}),
    ("Mach den Timer weg", "timer.cancel", {"kind": "timer"}),
    ("Welche Wecker sind gestellt?", "timer.list", {}),
    ("Was sind meine Erinnerungen?", "timer.list", {}),
    ("Stell mir nen Timer auf ne Viertelstunde", "timer.start", {"duration_s": 900}),
    ("Mach das Radio wieder aus", "media.radio_stop", {}),
    ("Schreib Eier, Butter und Mehl auf die Einkaufsliste", "lists.add", {"list": "einkauf", "items": ["eier", "butter", "mehl"]}),
    ("Was muss ich noch einkaufen?", "lists.show", {"list": "einkauf"}),
    ("Butter hab ich schon gekauft", "lists.remove", {"list": "einkauf", "item": "butter"}),
    ("Bisschen leiser bitte", "pc.press_key", {"key": "volume_down", "times": 5}),
])
def test_everyday_commands(text, capability, arguments):
    m = match(text)
    assert m is not None and (m.capability, m.arguments) == (capability, arguments)


def test_colloquial_time():
    assert conversation_intent("Wie spät is es") == "time" and conversation_intent("Wieviel Uhr isses?") == "time"


@pytest.mark.parametrize("text, answer", [
    ("Was sind 249 Euro minus 15 Prozent?", "211,65 Euro"),
    ("Wie viel ist 3 Viertel von 80?", "60"),
    ("Was ist die Hälfte von 90?", "45"),
    ("Wie viele Quadratmeter hat ein Raum mit 4,5 mal 3,8 Metern?", "17,1 Quadratmeter"),
    ("Wie viel wiegen 10,5 Kubikmeter Bauschutt?", "12,6 bis 16,8 Tonnen"),
    ("Volumen von einem Zylinder mit Durchmesser 2 Meter und Höhe 3 Meter", "9,425 Kubikmeter"),
    ("Welcher Wochentag ist der 24. Dezember 2027?", "Freitag"),
    ("Wie viele Tage noch bis Heiligabend?", "ist es noch 1 Tag."),
])
def test_numbers_in_words(text, answer):
    assert answer in extra_answer(text, NOW)


def test_open_two_sites():
    assert open_steps("Öffne Hegeprint und danach YouTube") == ["Öffne Hegeprint", "Öffne YouTube"]
    assert open_steps("Öffne Google und such nach Winterreifen") == ["Öffne Google", "such nach Winterreifen"]
    assert open_steps("Öffne Hegeprint") == []


def test_changed_facts_replace_old_ones():
    assert fact_subject("Mein Hund heißt jetzt Rex") == "mein hund heißt "
    assert fact_subject("Ich wohne in Ulm") == "ich wohne "
    assert fact_subject("Mein Hund heißt Bello") is None  # vielleicht gibt es zwei


def test_old_document_excerpts_leave_the_history(orchestrator):
    from jarvis.context import Situation
    from jarvis.orchestrator import TurnRequest
    from jarvis.testing import ScriptedProvider, say
    from conftest import ALEX

    orchestrator.attach_document("d", "a.txt", "Reifen 225/40R18 für den Cupra Leon.")
    for i, question in enumerate(("Welche Reifen passen beim Leon?", "Und welche Auflagen gelten dafür?")):
        asyncio.run(orchestrator.handle_turn(TurnRequest(question, "d", ALEX), provider=ScriptedProvider([say("Gut.")]),
                                             situation=Situation(now=NOW)))
    turns = [t for t in orchestrator.sessions["d"].transcript if isinstance(t, UserTurn)]
    assert [t.sources.startswith("<document") for t in turns] == [False, True]


def test_two_sites_are_opened_one_after_the_other():
    result = ask(make_orchestrator(), "Öffne Hegeprint und danach Chefkoch")
    assert [a.capability for a in result.actions] == ["pc.open_link", "pc.open_link"]
    assert [a.arguments["query"].lower() for a in result.actions] == ["hegeprint", "chefkoch"]
