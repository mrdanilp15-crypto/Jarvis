"""2.25: von sich aus Bescheid sagen, Verlauf nach Bedeutung, Dokumente, Mail-Antwort/WhatsApp, PC-Automatik,
Stimmung, Türklingel/Kamera, eigenes Weckwort."""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

from jarvis import insight
from jarvis.doorwatch import DoorWatch
from jarvis.fastpath import FastPath
from jarvis.learning import History
from jarvis.proactive import Proactive
from jarvis.voice import local as local_voice

from test_style import ask, make_orchestrator

FP = FastPath({}, {})


def test_proactive_event_rain_disk_once(tmp_path):
    told = []
    now = datetime(2026, 12, 21, 10, 0)

    async def tell(text):
        told.append(text)

    async def events(start, end):
        return [SimpleNamespace(title="Zahnarzt", start=now + timedelta(minutes=30), all_day=False, location="Memmingen")]

    async def weather():
        return {"hourly": [{"time": "10:00", "rain_pct": 10}, {"time": "11:00", "rain_pct": 80}]}

    pro = Proactive(tmp_path / "p.json", tell, clock=lambda: now, events=events, weather=weather,
                    disks=lambda: [{"name": "C:", "total_gb": 500, "free_gb": 10}])
    asyncio.run(pro.check())
    assert len(told) == 3 and "Zahnarzt" in told[0] and "11:00" in told[1] and "C:" in told[2]
    asyncio.run(pro.check())
    assert len(told) == 3  # jede Meldung nur einmal
    pro.clock = lambda: datetime(2026, 12, 21, 23, 0)
    assert asyncio.run(pro.check()) == []  # Ruhezeit
    pro.set_enabled(False)
    assert Proactive(tmp_path / "p.json", tell, clock=lambda: now).enabled is False


def test_history_semantic(tmp_path):
    history = History(None)
    history.add("user:a", "Der Golf muss im März zum TÜV", "Notiert.", datetime(2026, 12, 1, 9, 0))
    history.add("user:a", "Wie wird das Wetter?", "Sonnig.", datetime(2026, 12, 2, 9, 0))

    async def embed(texts):
        return [[1.0, 0.0] if ("golf" in t.lower() or "auto" in t.lower()) else [0.0, 1.0] for t in texts]

    found = asyncio.run(history.semantic("user:a", "mein Auto", embed))
    assert found and found[0][1] == "Der Golf muss im März zum TÜV"


def test_past_talk_command():
    orc = make_orchestrator()
    orc.history = History(None)
    orc.history.add("user:owner", "Ich habe die Reifen gewechselt", "Notiert.", datetime(2026, 11, 3, 9, 0))
    text = ask(orc, "Wann habe ich zuletzt die Reifen gewechselt?").text
    assert "03.11." in text and "Reifen" in text, text


def test_document_questions_use_text():
    orc = make_orchestrator()
    orc.attach_document("s", "Vertrag.pdf", "Kündigungsfrist: drei Monate zum Quartalsende.")
    assert orc.sessions["s"].document[0] == "Vertrag.pdf" and orc.sessions["s"].tainted
    assert ask(orc, "Schließ das Dokument").text == "Das Dokument ist beiseitegelegt."
    assert orc.sessions["s"].document is None


def test_pc_automation_grammar():
    assert FP.match("Räum meinen Download-Ordner auf").capability == "pc.tidy_downloads"
    assert FP.match("Mach ein Backup von meinen Fotos").arguments == {"folder": "pictures"}
    assert FP.match("Sicher meine Daten").capability == "system.backup"  # JARVIS-Daten wie bisher


def test_tidy_needs_confirmation():
    orc = make_orchestrator()
    result = ask(orc, "Räum meinen Download-Ordner auf")
    assert result.pending_confirmation is not None and "gelöscht wird nichts" in result.pending_confirmation.prompt


def test_mood_detection_and_offer():
    assert insight.detect_mood("Ich bin total gestresst") == "stressed"
    assert insight.detect_mood("Mach das Licht an") is None
    assert insight.detect_mood("Ich bin nicht mehr müde") is None
    orc = make_orchestrator()
    orc.mood["user:daniel"] = ("stressed", datetime(2026, 12, 21, 10, 0), None)
    assert "gestresst" in orc.mood_hint("user:daniel", datetime(2026, 12, 21, 10, 30))
    assert orc.mood_hint("user:daniel", datetime(2026, 12, 21, 14, 0)) is None


def test_doorwatch():
    clock = [0.0]
    door = DoorWatch(clock=lambda: clock[0])
    bell = {"entity_id": "binary_sensor.haustuer_klingel", "old_state": {"state": "off"},
            "new_state": {"state": "on", "attributes": {"device_class": "occupancy", "friendly_name": "Haustür Klingel"}}}
    assert door.notice(bell, ["camera.garten", "camera.haustuer"]) == (
        "Es hat geklingelt – jemand steht vor der Tür.", "camera.haustuer")
    assert door.notice(bell, []) is None  # Abklingzeit
    kitchen = {"entity_id": "binary_sensor.kueche_bewegung", "old_state": {"state": "off"},
               "new_state": {"state": "on", "attributes": {"device_class": "motion", "friendly_name": "Küche Bewegung"}}}
    clock[0] = 500
    assert door.notice(kitchen, []) is None  # Bewegung drinnen meldet er nicht


def test_wake_name(monkeypatch):
    orc = make_orchestrator()
    names = []
    orc.wake_names = names.append
    result = ask(orc, "Reagiere ab jetzt auch auf Friday")
    assert names == ["Friday"] and result.card == {"type": "wake_name", "name": "Friday"}
    assert "zu kurz" in ask(orc, "Reagiere auf Ok").text
    monkeypatch.setattr(local_voice, "EXTRA_WAKE", ["Friday"])
    assert local_voice.wake_match("Friday, wie spät ist es?").end() > 0
    assert local_voice.wake_match("Hey Jarvis")


def test_mail_reply_drafts():
    orc = make_orchestrator()
    ask(orc, "Hallo")
    orc.sessions["s"].last_mail = {"from": "Anna", "address": "anna@example.org", "subject": "Treffen"}
    result = ask(orc, "Antworte: Komme zehn Minuten später")
    assert result.actions and result.actions[0].capability == "pc.compose_mail"
    assert result.actions[0].arguments == {"to": "anna@example.org", "subject": "Re: Treffen", "body": "Komme zehn Minuten später"}
