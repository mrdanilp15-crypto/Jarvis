"""2.23: Spiele, eigene Befehle, Handy, Paket, Wochenrückblick, Stimme, Rezepte, Stimmprofile."""
import asyncio
import json
import math
import struct

import pytest

from jarvis import fun, recipes
from jarvis.extras import carrier_for, parcel_request, tracking_url
from jarvis.fastpath import FastPath
from jarvis.orchestrator import TurnRequest
from jarvis.protocols import ProtocolStore
from jarvis.tools import Capability
from jarvis.style import JarvisStyle
from jarvis.testing import ScriptedProvider
from jarvis.voice.speaker import SpeakerBook

from conftest import ALEX

FP = FastPath({}, {})


def run(orc, situation, text, sid="s1"):
    return asyncio.run(orc.handle_turn(TurnRequest(text, sid, ALEX), provider=ScriptedProvider([]), situation=situation))


def test_quiz_round_trip(orchestrator, situation):
    first = run(orchestrator, situation, "Stell mir eine Quizfrage")
    assert first.awaiting_reply and "?" in first.text
    game = orchestrator.sessions["s1"].game
    reply = run(orchestrator, situation, game.answers[0] if game else "weiß nicht")
    assert reply.route == "fast_path"
    assert fun.start("rätsel") is not None and fun.start("kopfrechnen") is not None


def test_parcel_and_carriers():
    assert parcel_request("Wo ist mein Paket 00340434161234567890?")[0] == "00340434161234567890"
    assert carrier_for("00340434161234567890") == "dhl"
    name, url = tracking_url("00340434161234567890", "dhl")
    assert "00340434161234567890" in url and name


def test_custom_command_saved(orchestrator, situation, tmp_path):
    orchestrator.protocols = ProtocolStore(tmp_path / "p.json")
    result = run(orchestrator, situation, "Wenn ich Kinoabend sage, dann Licht aus und spiel Radio")
    assert result.route == "fast_path"
    assert orchestrator.protocols.match("Kinoabend") is not None


def test_voice_and_week_commands():
    assert FP.match("Sprich langsamer").capability == "system.voice"
    assert FP.match("Sprich bitte schneller").arguments == {"faster": True}
    assert FP.match("Wechsel deine Stimme").arguments == {"next": True}
    assert FP.match("Nimm die Stimme von Kerstin").arguments == {"voice": "de_DE-kerstin-low"}
    assert FP.match("Wie war meine Woche?").capability == "assistant.week_review"


PAGE = """<html><script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"WebPage"},
{"@type":"Recipe","name":"Spaghetti Bolognese","recipeIngredient":["500 g Hackfleisch","1 Zwiebel"],
"recipeInstructions":[{"@type":"HowToStep","text":"Zwiebel hacken."},{"@type":"HowToStep","text":"Alles 20 Minuten köcheln lassen."}]}]}
</script></html>"""


def test_recipe_parse():
    rec = recipes.parse_recipe(PAGE, "https://www.chefkoch.de/rezepte/1")
    assert rec["title"] == "Spaghetti Bolognese" and len(rec["steps"]) == 2 and rec["ingredients"][0] == "500 g Hackfleisch"
    assert recipes.step_minutes(rec["steps"][1]) == 20
    assert recipes.query_for("Such mir ein Rezept für Lasagne") == "Lasagne"
    assert recipes.query_for("Was kann ich mit Nudeln und Tomaten kochen?") == "Nudeln und Tomaten"


def test_recipe_flow_with_timer(orchestrator, situation):
    async def find(args, ctx):
        return recipes.parse_recipe(PAGE)

    async def timer(args, ctx):
        return {"id": "t1", **args}

    orchestrator.registry.register(Capability(name="web.recipe", domain="web", risk_class="R0", handler=find, description="Rezept",
                                                  input_schema={"type": "object"}))
    if orchestrator.registry.get("timer.start") is None:
        orchestrator.registry.register(Capability(name="timer.start", domain="timer", risk_class="R0", handler=timer, description="Timer",
                                                      input_schema={"type": "object"}))
    start = run(orchestrator, situation, "Rezept für Bolognese")
    assert "Spaghetti Bolognese" in start.text and "2 Schritte" in start.text
    assert "500 g Hackfleisch" in run(orchestrator, situation, "Zutaten").text
    assert run(orchestrator, situation, "Nächster Schritt").text.startswith("Schritt 1 von 2")
    step2 = run(orchestrator, situation, "Weiter")
    assert "20 Minuten" in step2.text and "Timer" in step2.text
    assert "läuft" in run(orchestrator, situation, "Ja").text
    assert "Guten Appetit" in run(orchestrator, situation, "Weiter").text


def _tone(freq, seconds=1.5):
    n = int(16000 * seconds)
    return struct.pack(f"<{n}h", *(int(8000 * (math.sin(2 * math.pi * freq * i / 16000) + 0.4 * math.sin(2 * math.pi * 3 * freq * i / 16000))) for i in range(n)))


def test_speaker_book(tmp_path):
    pytest.importorskip("numpy")
    book = SpeakerBook(tmp_path / "s.json")
    assert book.enroll("Anna", _tone(220)) == 1
    assert book.enroll("Ben", _tone(1400)) == 1
    assert book.identify(_tone(220))[0] == "Anna"
    assert book.identify(_tone(1400))[0] == "Ben"
    assert json.loads((tmp_path / "s.json").read_text())["Anna"]["n"] == 1
    assert book.forget("anna") and "Anna" not in book.profiles


def test_speaker_commands_need_local(orchestrator, situation):
    assert "lokalen Spracherkennung" in run(orchestrator, situation, "Lerne meine Stimme, ich bin Anna").text
    pytest.importorskip("numpy")
    book = SpeakerBook(None)
    book.source = lambda: _tone(220)
    orchestrator.speakers = book
    assert "Anna" in run(orchestrator, situation, "Lerne meine Stimme, ich bin Anna").text
    assert "Anna" in run(orchestrator, situation, "Wer spricht gerade?").text


def test_texts():
    style = JarvisStyle()
    assert "Schritt 1 von 3" in style.recipe_step(1, 3, "Rühren.", None)
    assert "Timer über 5 Minuten" in style.recipe_step(2, 3, "5 Minuten backen.", 5)
