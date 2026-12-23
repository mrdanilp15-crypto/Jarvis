"""Seitenleisten der Oberfläche (/v1/hud) und die Bausteine der Optik 2.15."""

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

import jarvis
from jarvis.agenda import CalendarService
from jarvis.api import Container, create_app
from jarvis.context import Situation
from jarvis.events import InMemoryEventBus
from jarvis.llm.router import ModelRouter
from jarvis.policy import Principal
from jarvis.style import JarvisStyle
from jarvis.testing import ScriptedProvider
from jarvis.tools import Capability, ToolRegistry

BERLIN = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 12, 20, 15, 0, tzinfo=BERLIN)
DANIEL = Principal(actor="user:owner", role="adult", trust="trusted_user", name="Daniel")
WEB = Path(jarvis.__file__).parent / "web"


def client_with(registry, calendar=None):
    orchestrator = type("O", (), {"style": JarvisStyle(), "registry": registry})()
    container = Container(orchestrator=orchestrator, bus=InMemoryEventBus(),
                          router=ModelRouter(local=ScriptedProvider([]), cloud=None), tokens={"a": DANIEL},
                          webhook_secrets={}, situation=lambda who, ch: Situation(now=NOW), calendar=calendar)
    return TestClient(create_app(container))


def cap(name, result):
    async def handler(args, ctx):
        if isinstance(result, Exception):
            raise result
        return result

    return Capability(name=name, domain=name.split(".")[0], risk_class="R0", description=name,
                      input_schema={"type": "object", "properties": {}}, handler=handler)


def test_hud_reports_system_timers_and_next_event(tmp_path):
    registry = ToolRegistry()
    registry.register(cap("system.monitor", {"cpu_percent": 37, "memory_total_gb": 32.0, "memory_used_gb": 8.0,
                                              "gpus": [{"name": "RTX 4060", "percent": 81}], "net_down_mbit": 12.5,
                                              "battery": None}))
    registry.register(cap("timer.list", {"alarms": [{"kind": "timer", "label": "Nudeln", "due": "2026-12-20T15:10+01:00"}]}))
    calendar = CalendarService(tz=BERLIN, path=tmp_path / "c.json", clock=lambda: NOW)
    calendar.add("Weihnachtsfeier", NOW + timedelta(hours=3))
    data = client_with(registry, calendar).get("/v1/hud", headers={"Authorization": "Bearer a"}).json()
    assert data["system"] == {"cpu": 37, "ram": 25, "gpu": 81, "net_down": 12.5, "battery": None}
    assert data["timers"][0]["label"] == "Nudeln" and data["next_event"]["title"] == "Weihnachtsfeier"


def test_hud_survives_missing_parts():
    registry = ToolRegistry()
    registry.register(cap("system.monitor", RuntimeError("psutil fehlt")))
    client = client_with(registry)
    assert client.get("/v1/hud", headers={"Authorization": "Bearer a"}).json() == {
        "system": None, "timers": [], "next_event": None}
    assert client.get("/v1/hud").status_code == 401


def test_ui_has_themes_command_mode_and_side_panels():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    css = (WEB / "jarvis.css").read_text(encoding="utf-8")
    js = (WEB / "jarvis.js").read_text(encoding="utf-8")
    assert 'id="opt-theme"' in html and 'id="cmd-btn"' in html and 'id="side-left"' in html
    for theme in ("stark", "gruen", "nacht"):
        assert f'body[data-theme="{theme}"]' in css
    # Themen stehen vor den Zustandsfarben – sonst überdecken sie Zuhören/Denken
    assert css.index('body[data-theme="stark"]') < css.index('body[data-state="listening"]')
    assert '"/v1/hud"' in js and "requestFullscreen" in js and "typewrite(" in js and "CAP_NAMES" in js


def test_list_replies_are_capitalised():
    style = JarvisStyle()
    _, text = style._success("lists.add", {}, {"name": "Einkaufsliste", "added": [], "known": ["milch", "brot"]}, {})
    assert style.finalize(text) == "Milch, Brot standen schon drauf."
