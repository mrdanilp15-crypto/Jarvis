"""Sofortantworten ohne Modell: Countdown, Kalenderwoche, Münze, Würfel, Zufallszahl, Weltuhr, Witz."""
from datetime import datetime
from zoneinfo import ZoneInfo

from jarvis.extras import JOKES, extra_answer
from jarvis.style import unit_de

NOW = datetime(2026, 12, 20, 16, 40, tzinfo=ZoneInfo("Europe/Berlin"))


def test_countdowns():
    assert extra_answer("Wie viele Tage bis Weihnachten?", NOW) == "Bis Weihnachten sind es noch 4 Tage."
    assert "11 Tage" in extra_answer("Wie lange noch bis Silvester?", NOW)
    assert "98 Tage" in extra_answer("Wie viele Tage noch bis Ostern", NOW)  # Ostern 2027: 28. März


def test_week_coin_dice_random():
    assert extra_answer("Welche Woche haben wir?", NOW) == "Wir haben Kalenderwoche 51."
    assert extra_answer("Wirf eine Münze", NOW) in ("Die Münze sagt: Kopf.", "Die Münze sagt: Zahl.")
    assert extra_answer("Würfle mit zwei Würfeln", NOW).startswith("Gewürfelt:")
    n = int(extra_answer("Nenn mir eine Zufallszahl zwischen 1 und 6", NOW).rstrip(".").split()[-1])
    assert 1 <= n <= 6


def test_world_clock_and_jokes():
    assert extra_answer("Wie viel Uhr ist es in New York?", NOW).startswith("In New York ist es 10:40 Uhr")
    assert extra_answer("Erzähl mir einen Witz", NOW) in JOKES
    assert extra_answer("Wie lange dauert der Film?", NOW) is None


def test_units_are_capitalized():
    assert unit_de("meilen") == "Meilen" and unit_de("km") == "km" and unit_de("grad celsius") == "Grad Celsius"
