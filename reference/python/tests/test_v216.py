"""2.16: Befehlslücken, Faktenfragen, Mehrfachbefehle, Radio-Favoriten."""
import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from jarvis.fastpath import FastPath, conversation_intent
from jarvis.knowledge import knowledge_question
from jarvis.radio import RadioMemory, register_radio_capabilities
from jarvis.style import JarvisStyle, sysmon_text
from jarvis.tools import InvocationContext, ToolRegistry

NOW = datetime(2026, 12, 20, 15, 0, tzinfo=ZoneInfo("Europe/Berlin"))
FP = FastPath({"wohnzimmer": ["light.wz"]}, {"wohnzimmer": "wohnzimmer"})


@pytest.mark.parametrize("text,intent", [
    ("Wie viel Uhr haben wir?", "time"), ("Wie spät haben wir?", "time"),
    ("Den wievielten haben wir heute?", "date"), ("Welcher Wochentag ist heute?", "date"),
])
def test_time_and_date_phrases(text, intent):
    assert conversation_intent(text) == intent


@pytest.mark.parametrize("text,capability,arguments", [
    ("Wann geht die Sonne unter?", "info.weather", {"days": 1}),
    ("Kannst du bitte das Licht im Wohnzimmer einschalten?", "home.set_light", {"entity_ids": ["light.wz"], "on": True}),
    ("Spiel Musik", "media.radio", {}), ("Ich hätte gern Musik", "media.radio", {}),
    ("Mach die Mucke aus", "media.radio_stop", {}), ("Minimiere alle Fenster", "pc.window", {"action": "show_desktop"}),
    ("Wie viel Akku habe ich?", "system.monitor", {"focus": "battery"}), ("Nächster Sender", "media.radio_next", {}),
    ("Merk dir diesen Sender", "media.radio_favorite", {"action": "add"}),
    ("Welche Lieblingssender habe ich?", "media.radio_favorite", {"action": "list"}),
])
def test_new_fast_path_commands(text, capability, arguments):
    found = FP.match(text, now=NOW)
    assert (found.capability, found.arguments) == (capability, arguments)


@pytest.mark.parametrize("text,clock", [("Stell den Wecker auf halb sieben", "06:30"), ("Stell den Wecker auf 7", "07:00"),
                                        ("Wecker um 6:30", "06:30"), ("Stell den Wecker auf 20 Uhr", "20:00")])
def test_alarm_means_the_next_morning(text, clock):
    found = FP.match(text, now=NOW)
    assert found.capability == "reminder.create" and found.arguments["at"][11:16] == clock


def test_polite_form_keeps_compound_requests():
    found = FP.match("Kannst du mir einen Link zu einem Lasagne Rezept suchen und öffnen?", now=NOW)
    assert found is None or found.capability != "pc.open_app"


@pytest.mark.parametrize("text,name", [("Wie hoch ist der Eiffelturm?", "Eiffelturm"), ("Wann wurde Goethe geboren?", "Goethe"),
                                       ("Wer hat das Telefon erfunden?", "Telefon"), ("Wo liegt Memmingen?", "Memmingen"),
                                       ("Wie viele Einwohner hat München?", "München")])
def test_fact_questions_are_looked_up(text, name):
    question = knowledge_question(text)
    assert question.name == name and not question.direct


@pytest.mark.parametrize("text", ["Wie alt bist du?", "Wo ist mein Handy?", "Wie alt ist er geworden?", "Wie hoch ist die Temperatur?"])
def test_personal_questions_are_not_looked_up(text):
    assert knowledge_question(text) is None


def test_sun_and_battery_answers():
    style = JarvisStyle()
    weather = {"location": "Memmingen", "sun": {"rise": "2026-12-20T08:05", "set": "2026-12-20T16:31"}}
    assert style.weather_text(weather, {"sun": "set"}) == "Die Sonne geht heute in Memmingen um 16:31 Uhr unter."
    assert sysmon_text({"focus": "battery", "battery": {"percent": 80, "plugged": True}}) == \
        "Der Akku steht bei 80 Prozent und lädt gerade."
    assert "keinen Akku" not in sysmon_text({"focus": "battery"}) and "Akku" in sysmon_text({"focus": "battery"})


def test_several_commands_in_one_sentence(orchestrator, situation):
    from jarvis.orchestrator import TurnRequest
    from jarvis.testing import ScriptedProvider

    from conftest import ALEX

    orchestrator.style = JarvisStyle()
    result = asyncio.run(orchestrator.handle_turn(TurnRequest("Mach das Licht in der Küche an und wie spät ist es", "m1", ALEX),
                                                  provider=ScriptedProvider([]), situation=situation))
    assert result.route == "fast_path" and [a.capability for a in result.actions] == ["home.set_light"]
    assert "19:42" in result.text


def test_unclear_parts_go_to_the_language_model(orchestrator, situation):
    from jarvis.orchestrator import TurnRequest
    from jarvis.testing import ScriptedProvider, say

    from conftest import ALEX

    llm = ScriptedProvider([say("Gern.")])
    result = asyncio.run(orchestrator.handle_turn(TurnRequest("Mach das Licht in der Küche an und erzähl einen Witz", "m2", ALEX),
                                                  provider=llm, situation=situation))
    assert result.route.startswith("llm") and llm.requests


def test_radio_favorites_and_next(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        name = request.url.params.get("name", "x")
        return httpx.Response(200, json=[{"name": name.title(), "url_resolved": f"https://s.example/{name}.mp3", "votes": 9,
                                          "countrycode": "DE", "bitrate": 128, "codec": "MP3"}])

    memory = RadioMemory(tmp_path / "radio.json")
    registry = ToolRegistry()
    register_radio_capabilities(registry, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), memory=memory)
    ctx = InvocationContext(actor="t", correlation_id="c")
    call = lambda cap, args: asyncio.run(registry.get(cap).handler(args, ctx))  # noqa: E731
    with pytest.raises(Exception):
        call("media.radio", {})  # noch nichts gehört
    call("media.radio", {"station": "bayern 3"})
    assert call("media.radio_favorite", {"action": "add"})["new"] is True
    assert call("media.radio", {})["station"].lower() == "bayern 3"
    assert call("media.radio_next", {})["station"]
    assert RadioMemory(tmp_path / "radio.json").favorites == ["Bayern 3"]
    assert call("media.radio_favorite", {"action": "remove", "station": "bayern 3"})["station"] == "Bayern 3"


def test_memory_settings_list_edit_delete():
    from fastapi.testclient import TestClient
    from test_hud import DANIEL

    from jarvis.api import Container, create_app
    from jarvis.context import Situation
    from jarvis.events import InMemoryEventBus
    from jarvis.llm.router import ModelRouter
    from jarvis.memory import HashingEmbedder, InMemoryMemoryStore, MemoryService
    from jarvis.testing import ScriptedProvider

    service = MemoryService(InMemoryMemoryStore(), HashingEmbedder())
    asyncio.run(service.remember("Ich trinke meinen Kaffee schwarz", user_id="owner"))
    orchestrator = type("O", (), {"style": JarvisStyle(), "registry": ToolRegistry()})()
    container = Container(orchestrator=orchestrator, bus=InMemoryEventBus(), router=ModelRouter(local=ScriptedProvider([]), cloud=None),
                          tokens={"a": DANIEL}, webhook_secrets={}, situation=lambda who, ch: Situation(now=NOW), memory=service)
    client = TestClient(create_app(container))
    auth = {"Authorization": "Bearer a"}
    items = client.get("/v1/settings/memory", headers=auth).json()["memories"]
    assert [m["content"] for m in items] == ["Ich trinke meinen Kaffee schwarz"] and not items[0]["household"]
    edited = client.put(f"/v1/settings/memory/{items[0]['id']}", headers=auth, json={"content": "Kaffee mit Milch"}).json()
    assert edited["memory"]["content"] == "Kaffee mit Milch"
    assert client.delete(f"/v1/settings/memory/{edited['memory']['id']}", headers=auth).json()["removed"]
    assert client.get("/v1/settings/memory", headers=auth).json()["memories"] == []
    assert client.delete("/v1/settings/memory/mem_x", headers=auth).status_code == 404


def test_day_review_counts_and_tomorrow(tmp_path):
    from jarvis.activity import ActivityLog
    from jarvis.skills import register_assistant_capabilities

    log = ActivityLog(tmp_path / "a.json")
    for capability in ("timer.start", "timer.start", "home.set_light", "media.radio"):
        log.record(capability)
    assert ActivityLog(tmp_path / "a.json").on()["timer.start"] == 2
    registry = ToolRegistry()

    async def calendar(day, ctx):
        return ["09:00 Zahnarzt"]

    register_assistant_capabilities(registry, probes=dict, calendar=calendar, activity=log)
    result = asyncio.run(registry.get("assistant.day_review").handler({}, InvocationContext(actor="t", correlation_id="c")))
    text = JarvisStyle().day_review_text(result)
    assert text.startswith("Heute habe ich für Sie erledigt: 2 × Timer, 1 × Haus-Befehle und 1 × Radio.")
    assert "09:00 Zahnarzt" in text
    assert FP.match("Wie war mein Tag?", now=NOW).capability == "assistant.day_review"


def test_spell_and_translate():
    from jarvis.language import register_language_capabilities, spell

    assert spell("Maß-Öl") == "M, A, Eszett, Bindestrich, Ö, L"
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.url.params)
        return httpx.Response(200, json={"responseData": {"translatedText": "Good morning"}})

    registry = ToolRegistry()
    register_language_capabilities(registry, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    found = FP.match("Übersetze Guten Morgen auf Englisch", now=NOW)
    result = asyncio.run(registry.get(found.capability).handler(found.arguments, InvocationContext(actor="t", correlation_id="c")))
    assert seen["langpair"] == "de|en" and result["translation"] == "Good morning"
    assert FP.match("Buchstabiere Rhythmus", now=NOW).arguments == {"word": "rhythmus"}
