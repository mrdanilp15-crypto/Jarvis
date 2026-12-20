"""2.20: Gemerktes beantworten, Wohnort fürs Wetter, Webseiten lesen, Bildschirm/Bilder ansehen."""
import asyncio

import pytest

from jarvis.errors import JarvisError
from jarvis.fastpath import FastPath
from jarvis.learning import extract_fact
from jarvis.orchestrator import HOME, SELF_QUESTION
from jarvis.websearch import fetch_page, page_text


def test_self_questions_and_home():
    for q in ("Wie heißt mein Hund?", "Wo wohne ich?", "Was trinke ich?", "Wann ist mein Geburtstag?"):
        assert SELF_QUESTION.search(q), q
    assert not SELF_QUESTION.search("Wie heißt der Bundeskanzler?")
    assert HOME.search("Ich wohne in Memmingen")["place"] == "Memmingen"
    assert extract_fact("Ich trinke Kaffee schwarz")


def test_page_text_strips_scripts_and_menus():
    title, text = page_text("<html><head><title>A &amp; B</title></head><nav>Menü</nav>"
                            "<script>alert(1)</script><p>Inhalt der Seite.</p></html>")
    assert title == "A & B" and text == "Inhalt der Seite."


def test_internal_addresses_are_refused():
    with pytest.raises(JarvisError):
        asyncio.run(fetch_page(None, "http://192.168.1.1/admin"))
    with pytest.raises(JarvisError):
        asyncio.run(fetch_page(None, "localhost:8080"))


def test_screen_is_vision():
    fp = FastPath({}, {})
    for t in ("Schau dir meinen Bildschirm an", "Was steht auf meinem Bildschirm?"):
        assert fp.match(t).capability == "vision.describe", t
