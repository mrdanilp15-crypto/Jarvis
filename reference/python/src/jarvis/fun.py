"""Unterhaltung ohne Sprachmodell: Quiz, Rätsel, Kopfrechnen und „Wer bin ich?“.

Fragen und Lösungen stehen hier fest – JARVIS prüft die Antwort selbst (tolerant: Groß/Klein, Umlaute, kleine
Tippfehler), statt das Sprachmodell raten zu lassen. Der Spielstand lebt nur in der Sitzung.
"""
from __future__ import annotations

import difflib
import random
import re
from dataclasses import dataclass, field

QUIZ = [
    ("Wie heißt die Hauptstadt von Australien?", ["canberra"]),
    ("Wie viele Bundesländer hat Deutschland?", ["16", "sechzehn"]),
    ("Welcher Planet ist der Sonne am nächsten?", ["merkur"]),
    ("Wie viele Beine hat eine Spinne?", ["8", "acht"]),
    ("Welches Element hat das chemische Zeichen O?", ["sauerstoff"]),
    ("In welchem Jahr fiel die Berliner Mauer?", ["1989"]),
    ("Wie heißt der längste Fluss Deutschlands?", ["rhein", "der rhein"]),
    ("Wer malte die Mona Lisa?", ["leonardo da vinci", "da vinci", "leonardo"]),
    ("Wie viele Minuten hat ein Tag?", ["1440"]),
    ("Welches ist das größte Säugetier der Welt?", ["blauwal", "der blauwal"]),
    ("Wie heißt der höchste Berg Deutschlands?", ["zugspitze", "die zugspitze"]),
    ("Wie viele Spieler hat eine Fußballmannschaft auf dem Platz?", ["11", "elf"]),
    ("Welche Farbe entsteht aus Blau und Gelb?", ["grün"]),
    ("Wie heißt die Hauptstadt von Kanada?", ["ottawa"]),
    ("Wie viele Kontinente gibt es?", ["7", "sieben"]),
    ("Welches Tier ist das Wappentier Deutschlands?", ["adler", "der adler", "bundesadler"]),
    ("Wer schrieb den Faust?", ["goethe", "johann wolfgang von goethe"]),
    ("Wie viele Tasten hat ein normales Klavier?", ["88", "achtundachtzig"]),
    ("Welches Gas atmen Pflanzen bei der Photosynthese ein?", ["kohlendioxid", "co2"]),
    ("Wie heißt der größte Ozean der Erde?", ["pazifik", "der pazifik", "pazifischer ozean"]),
    ("In welcher Stadt steht der Eiffelturm?", ["paris"]),
    ("Wie viele Zähne hat ein erwachsener Mensch normalerweise?", ["32", "zweiunddreißig"]),
    ("Welcher Vogel kann rückwärts fliegen?", ["kolibri", "der kolibri"]),
    ("Wie heißt die Währung in Japan?", ["yen", "der yen"]),
    ("Welches ist das kleinste Bundesland Deutschlands?", ["bremen"]),
    ("Wie viele Herzen hat ein Oktopus?", ["3", "drei"]),
    ("Wer erfand die Glühbirne in ihrer bekannten Form?", ["edison", "thomas edison"]),
    ("Wie heißt der Erdtrabant?", ["mond", "der mond"]),
    ("Welche Stadt nennt man die ewige Stadt?", ["rom"]),
    ("Wie viele Seiten hat ein Würfel?", ["6", "sechs"]),
]
RIDDLES = [
    ("Was hat Zähne, kann aber nicht beißen?", ["kamm", "ein kamm", "der kamm"]),
    ("Je mehr man davon wegnimmt, desto größer wird es. Was ist das?", ["loch", "ein loch", "das loch"]),
    ("Was gehört dir, wird aber von anderen viel öfter benutzt?", ["name", "mein name", "dein name", "der name"]),
    ("Was wird nass, während es trocknet?", ["handtuch", "ein handtuch", "das handtuch"]),
    ("Was läuft, hat aber keine Beine?", ["wasser", "zeit", "die zeit", "nase", "uhr", "die uhr"]),
    ("Was hat einen Hals, aber keinen Kopf?", ["flasche", "eine flasche", "die flasche"]),
    ("Welcher Monat hat 28 Tage?", ["alle", "jeder", "alle monate", "jeder monat"]),
    ("Was kann man brechen, ohne es zu berühren?", ["versprechen", "ein versprechen", "schweigen", "das schweigen"]),
    ("Was hat Augen, kann aber nicht sehen?", ["kartoffel", "eine kartoffel", "nadel", "würfel", "sturm"]),
    ("Was geht hoch und runter, bewegt sich aber nicht?", ["treppe", "die treppe", "eine treppe"]),
]
WHO_AM_I = [
    (["Ich bin ein Tier.", "Ich lebe in Afrika.", "Ich habe einen sehr langen Hals."], ["giraffe", "eine giraffe"]),
    (["Ich bin ein Gegenstand.", "Ich zeige die Zeit.", "Ich habe Zeiger."], ["uhr", "eine uhr", "die uhr"]),
    (["Ich bin eine Stadt.", "Ich liege in Bayern.", "Hier findet das Oktoberfest statt."], ["münchen"]),
    (["Ich bin ein Planet.", "Man nennt mich den roten Planeten.", "Ich bin nach einem Kriegsgott benannt."], ["mars"]),
    (["Ich bin ein Getränk.", "Ich bin meistens braun.", "Viele trinken mich morgens zum Wachwerden."], ["kaffee"]),
]
_WORDS = {"null": 0, "eins": 1, "ein": 1, "eine": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6,
          "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "elf": 11, "zwölf": 12}

START_QUIZ = re.compile(r"^(?:stell mir |stelle mir |mach |machen wir |lass uns |starte |spiel |spielen wir )?(?:mal )?(?:eine |ein |noch eine |noch ein |nochmal )?"
                        r"(?:quiz(?:frage)?|quizrunde)(?: spielen| machen)?$|^(?:noch eine|nächste) (?:frage|quizfrage)$")
START_RIDDLE = re.compile(r"^(?:stell mir |erzähl mir |gib mir |sag mir |kennst du )?(?:mal )?(?:ein |noch ein )?rätsel$")
START_MATH = re.compile(r"^(?:kopfrechnen|kopfrechen ?training|rechenaufgabe|gib mir eine rechenaufgabe|lass uns kopfrechnen|"
                        r"(?:noch )?eine (?:rechen)?aufgabe)$")
START_WHO = re.compile(r"^(?:lass uns |spielen wir |spiel )?wer bin ich(?: spielen)?$")
GIVE_UP = re.compile(r"^(?:ich weiß (?:es )?nicht|keine ahnung|ich gebe auf|ich geb auf|lösung|sag(?: mir)? die lösung|"
                     r"verrat(?:e)? es|weiß nicht|aufgeben)$")
HINT = re.compile(r"^(?:tipp|hinweis|gib mir einen tipp|noch ein tipp|weiter)$")
STOP = re.compile(r"^(?:stopp?|aufhören|genug|ende|spiel beenden|quiz beenden|keine lust mehr|schluss)$")


@dataclass
class Game:
    kind: str  # quiz | riddle | math | who
    question: str
    answers: list[str]
    hints: list[str] = field(default_factory=list)
    shown: int = 1
    score: int = 0
    asked: int = 1
    done: bool = False  # beantwortet: der nächste Satz ist keine Antwort mehr


def _norm(text: str) -> str:
    text = text.lower().strip(" .!?")
    text = re.sub(r"^(?:ist es |ist das |das ist |es ist |ich glaube,? |vielleicht |die antwort ist |antwort:? )", "", text)
    return re.sub(r"\s+", " ", text)


def correct(answer: str, game: Game) -> bool:
    said = _norm(answer)
    if said in _WORDS:
        said = str(_WORDS[said])
    for right in game.answers:
        if said == right or re.search(rf"\b{re.escape(right)}\b", said):
            return True
        if len(right) > 4 and difflib.SequenceMatcher(None, said, right).ratio() >= 0.84:
            return True
    return False


def start(text: str, previous: Game | None = None) -> tuple[Game, str] | None:
    t = re.sub(r"\s+", " ", text.lower().strip(" .!?"))
    score = (previous.score, previous.asked) if previous else (0, 0)
    if START_QUIZ.match(t):
        question, answers = random.choice(QUIZ)
        game = Game("quiz", question, answers)
    elif START_RIDDLE.match(t):
        question, answers = random.choice(RIDDLES)
        game = Game("riddle", question, answers)
    elif START_MATH.match(t):
        a, b = random.randint(6, 19), random.randint(3, 14)
        op = random.choice(["+", "-", "×"])
        value = a + b if op == "+" else a - b if op == "-" else a * b
        question = f"Was ist {a} {'plus' if op == '+' else 'minus' if op == '-' else 'mal'} {b}?"
        game = Game("math", question, [str(value)])
    elif START_WHO.match(t):
        hints, answers = random.choice(WHO_AM_I)
        game = Game("who", hints[0], answers, hints=hints)
        question = f"Ich denke an etwas. Erster Hinweis: {hints[0]} Wer bin ich?"
        game.question = question
    else:
        return None
    if previous and previous.kind == game.kind:
        game.score, game.asked = score[0], score[1] + 1
    return game, game.question


def answer(text: str, game: Game) -> tuple[str, Game | None]:
    """Antwort auf eine laufende Frage – (Text, Spiel weiter oder None)."""
    t = re.sub(r"\s+", " ", text.lower().strip(" .!?"))
    solution = game.answers[0]
    shown = solution if not solution.isdigit() else solution
    if STOP.match(t):
        return f"Gut, Schluss für heute. Sie hatten {game.score} von {game.asked} richtig.", None
    if HINT.match(t) and game.kind == "who" and game.shown < len(game.hints):
        game.shown += 1
        return f"Nächster Hinweis: {game.hints[game.shown - 1]}", game
    if GIVE_UP.match(t):
        game.done = True
        return f"Die Lösung ist: {shown[:1].upper() + shown[1:]}. Noch eine? Sagen Sie „noch eine Frage“.", game
    if correct(text, game):
        game.score += 1
        game.done = True
        return f"Richtig! {game.score} von {game.asked}. Noch eine? Sagen Sie „noch eine Frage“.", game
    if game.kind == "who" and game.shown < len(game.hints):
        game.shown += 1
        return f"Leider nein. Nächster Hinweis: {game.hints[game.shown - 1]}", game
    game.done = True
    return f"Leider falsch – richtig wäre: {shown[:1].upper() + shown[1:]}. Noch eine? Sagen Sie „noch eine Frage“.", game
