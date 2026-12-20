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
