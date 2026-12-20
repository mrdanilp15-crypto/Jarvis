"""2.22: Musik nach Wunsch, Kommen und Gehen, Fahrzeit, großes Modell, Morgenroutine, Notizen, Preis-Beobachter."""
import asyncio

from jarvis.fastpath import FastPath
from jarvis.llm.router import HeuristicClassifier
from jarvis.style import JarvisStyle
from jarvis.watchers import WatchService, extract_price

FP = FastPath({}, {})


def cap(text):
    m = FP.match(text)
    return m and (m.capability, m.arguments)


def test_music_requests_open_youtube():
    assert cap("Spiel Musik von Queen") == ("pc.open_link", {"query": "Queen", "site": "youtube"})
    assert cap("Spiel was Ruhiges")[1]["query"] == "ruhige Musik Playlist"
    assert cap("Mach was Ruhiges an")[0] == "pc.open_link"
    assert cap("Spiel Antenne Bayern")[0] == "media.radio"  # Sender bleiben Radio


def test_leave_return_route_notes():
    assert cap("Ich gehe jetzt")[0] == "assistant.leave"
    assert cap("Ich bin wieder da")[0] == "assistant.return"
    assert cap("Wie lange brauche ich nach München?") == ("info.route", {"destination": "münchen"})
    assert cap("Notiere: Reifen wechseln") == ("lists.add", {"list": "notizen", "items": ["Reifen wechseln"]})
    assert cap("Was habe ich mir notiert?") == ("lists.show", {"list": "notizen"})
    assert cap("Notiere dir: Mamas Geburtstag ist am 3. Mai")[0] == "memory.remember"


def test_texts():
    style = JarvisStyle()
    assert "2 Stunden und 5 Minuten" in style.return_text(125, [])
    route = style.route_text({"origin": "Memmingen, Bayern", "destination": "München, Bayern", "km": 115, "minutes": 75})
    assert route.startswith("Von Memmingen nach München sind es 115 Kilometer, mit dem Auto etwa 1 Stunde 15 Minuten")


def test_hard_questions_are_complex():
    assert HeuristicClassifier().classify("Mach mir einen Plan für morgen").complexity == "complex"
    assert HeuristicClassifier().classify("Wie spät ist es?").complexity == "trivial"


def test_price_watch_fires_below_limit(tmp_path):
    told = []

    async def tell(actor, text):
        told.append(text)

    async def fetch(url):
        return '<script type="application/ld+json">{"offers": {"price": "44.90"}}</script>'

    service = WatchService(tmp_path / "w.json", tell, fetch=fetch, clock=lambda: 10_000.0)
    service.add("price", "user:a", "https://shop.de/p/1", 49.99)
    asyncio.run(service.check())
    assert told and "44,90 €" in told[0] and not service.items
    assert extract_price("Jetzt nur 1.299,00 €") == 1299.0
    assert extract_price("<p>kein Preis</p>") is None
    assert cap("Sag Bescheid, wenn der Preis von https://shop.de/p/1 unter 49,99 Euro fällt") == \
        ("automation.watch", {"kind": "price", "value": "https://shop.de/p/1", "limit": 49.99})
