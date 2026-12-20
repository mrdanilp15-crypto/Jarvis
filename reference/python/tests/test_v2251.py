"""2.25.1: Dokumente – passende Stellen statt nur Anfang, Antwort über den normalen (gesprochenen) Weg."""

import base64
from datetime import datetime

from fastapi.testclient import TestClient

from jarvis.api import Container, create_app
from jarvis.context import Situation
from jarvis.events import InMemoryEventBus
from jarvis.llm.router import ModelRouter
from jarvis.policy import Principal
from jarvis.style import JarvisStyle
from jarvis.testing import ScriptedProvider
from jarvis.userdocs import excerpt

DANIEL = Principal(actor="user:owner", role="adult", trust="trusted_user", name="Daniel", area="wohnzimmer")


def long_document() -> str:
    rows = [f"Audi A{i % 8} Typ {i} 225/40R18 A12 A14 Auflage K{i}" for i in range(2500)]
    rows[2000] = "Cupra Leon KL e9*2007/46*3167 110 kW 235/40R18 A01 G90"
    return "GUTACHTEN zur ABE Nr. 47966\n" + "\n".join(rows)


def test_excerpt_finds_late_entries():
    text = long_document()
    part, cut = excerpt(text, "Ich will für Seat wissen. Cupra Leon")
    assert cut and len(part) <= 9000
    assert "GUTACHTEN" in part and "Cupra Leon KL" in part and "[…]" in part


def test_excerpt_short_and_unmatched():
    assert excerpt("kurz", "egal") == ("kurz", False)
    part, cut = excerpt(long_document(), "Fasse das Dokument zusammen")
    assert cut and part.startswith("GUTACHTEN") and "Cupra" not in part


def test_document_answer_false_only_attaches(orchestrator, tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_KNOWLEDGE_DIR", str(tmp_path))
    orchestrator.style = JarvisStyle()
    container = Container(orchestrator=orchestrator, bus=InMemoryEventBus(),
                          router=ModelRouter(local=ScriptedProvider([]), cloud=None),
                          tokens={"pc": DANIEL}, webhook_secrets={},
                          situation=lambda who, ch: Situation(now=datetime(2026, 12, 20, 18, 0)))
    client = TestClient(create_app(container))
    data = "data:text/plain;base64," + base64.b64encode("Reifenfreigabe für den Cupra Leon: 235/40R18.".encode()).decode()
    reply = client.post("/v1/conversations/s1/document", headers={"Authorization": "Bearer pc"},
                        json={"name": "freigabe.txt", "data": data, "answer": False})
    assert reply.status_code == 200, reply.text
    assert reply.json()["text"] is None and reply.json()["document"]["name"] == "freigabe.txt"
    assert orchestrator.sessions["s1"].document[0] == "freigabe.txt"
