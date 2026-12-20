"""2.19.2: Maße/Volumen exakt (auch Schuttcontainer), keine Floskel-Rückfragen."""
import asyncio

from jarvis.calc import register_calc_capabilities
from jarvis.fastpath import FastPath
from jarvis.orchestrator import strip_filler
from jarvis.style import JarvisStyle
from jarvis.tools import InvocationContext, ToolRegistry


def _answer(text: str) -> str:
    match = FastPath({}, {}).match(text)
    assert match and match.capability == "info.calc", text
    reg = ToolRegistry()
    register_calc_capabilities(reg)
    result = asyncio.run(reg.get("info.calc").handler(match.arguments, InvocationContext(actor="t", correlation_id="c")))
    return JarvisStyle().calc_text(result)


def test_box_volume_in_mm():
    assert "11,93 Kubikmeter" in _answer("3940x1750x1730")
    assert "11,93 Kubikmeter" in _answer("Berechne das Volumen von 3,94 m x 1,75 m x 1,73 m")


def test_area():
    assert "20 Quadratmeter" in _answer("Was ist die Fläche von 4 x 5 Meter")


def test_skip_container_needs_bottom_then_computes():
    assert "Länge am Boden" in _answer("Schuttcontainer 3940 x 1750 x 1730")
    assert "10,51 Kubikmeter" in _answer("Wie viel passt in einen Schuttcontainer 3940 x 1750 x 1730, Boden 3000?")


def test_plain_multiplication_untouched():
    assert FastPath({}, {}).match("12 mal 7") is None or FastPath({}, {}).match("12 mal 7").arguments.get("mode") != "volume"


def test_filler_questions_removed():
    assert strip_filler("Ein Container fasst 10 m³. Haben Sie noch weitere Fragen?") == "Ein Container fasst 10 m³."
    assert strip_filler("Gut. Möchten Sie mehr darüber erfahren? Kann ich Ihnen sonst noch helfen?") == "Gut."
    assert strip_filler("Haben Sie noch Fragen?") == "Haben Sie noch Fragen?"


def test_filler_follow_up_questions_from_screenshot():
    text = ("Das Volumen ist 16 Kubikmeter. Haben Sie spezifische Maße für den schrägen Container? "
            "Oder möchten Sie dennoch diese Näherung verwenden?")
    assert strip_filler(text) == "Das Volumen ist 16 Kubikmeter."


def test_wrong_volume_detected_but_right_one_passes():
    from jarvis.orchestrator import wrong_volume
    bad = "Für Ihren Fall mit 3940 mm x 1750 mm x 1730 mm ergibt das 12.747.8 Kubikzentimeter oder 12.747,8 Kubikmeter."
    assert wrong_volume(bad) == ([3940.0, 1750.0, 1730.0], "mm")
    assert wrong_volume("4000 mm × 2000 mm × 2000 mm = 16.000.000.000 Kubikmillimeter oder 16 Kubikmeter.") is None




def test_dims_carried_into_skip_followup():
    import asyncio as aio

    from jarvis.orchestrator import Session
    from jarvis.style import JarvisStyle
    orch = type("O", (), {"style": JarvisStyle()})()
    from jarvis.orchestrator import Orchestrator
    session = Session("s")
    follow = Orchestrator._dims_followup
    assert follow(orch, None, "Ich habe einen Container 3940 x 1750 x 1730", session) is None
    match = follow(orch, None, "Aber es ist ein Schuttcontainer, er ist schräg. Boden 3000", session)
    assert match.arguments == {"mode": "volume", "dims": [3940.0, 1750.0, 1730.0], "unit": "mm", "shape": "skip", "bottom": 3000.0}
    assert "mittleren Länge" in follow(orch, None, "Wie berechne ich das Volumen eines Schuttcontainers?", Session("t"))
    assert follow(orch, None, "Wie starte ich einen Docker Container?", Session("u")) is None
    del aio
