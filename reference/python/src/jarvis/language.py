"""Buchstabieren (lokal) und Übersetzen (kostenloser Dienst MyMemory, ohne Schlüssel)."""

from __future__ import annotations

from typing import Any

import httpx

from .errors import JarvisError

LANGUAGES = {"englisch": "en", "französisch": "fr", "spanisch": "es", "italienisch": "it", "türkisch": "tr",
             "polnisch": "pl", "niederländisch": "nl", "holländisch": "nl", "portugiesisch": "pt", "russisch": "ru",
             "griechisch": "el", "kroatisch": "hr", "schwedisch": "sv", "dänisch": "da", "tschechisch": "cs",
             "ukrainisch": "uk", "japanisch": "ja", "chinesisch": "zh", "arabisch": "ar", "deutsch": "de"}
_LETTERS = {"ä": "Ä", "ö": "Ö", "ü": "Ü", "ß": "Eszett", "-": "Bindestrich", "'": "Apostroph"}


def spell(word: str) -> str:
    return ", ".join(_LETTERS.get(c.lower(), c.upper()) for c in word if not c.isspace())


def register_language_capabilities(registry: Any, *, client: httpx.AsyncClient | None = None) -> None:
    from .tools import Capability, InvocationContext

    async def do_spell(args: dict[str, Any], ctx: InvocationContext) -> Any:
        word = args["word"].strip()
        return {"word": word, "letters": spell(word)}

    async def translate(args: dict[str, Any], ctx: InvocationContext) -> Any:
        target = LANGUAGES.get(args["language"].lower(), args["language"].lower())
        source = "en" if target == "de" else "de"
        own = client is None
        http = client or httpx.AsyncClient(timeout=8.0)
        try:
            response = await http.get("https://api.mymemory.translated.net/get",
                                      params={"q": args["text"][:400], "langpair": f"{source}|{target}"})
            response.raise_for_status()
            translated = str((response.json().get("responseData") or {}).get("translatedText") or "").strip()
        except (httpx.HTTPError, ValueError) as exc:
            raise JarvisError("JRV-INT-001", f"Übersetzung nicht erreichbar: {exc}",
                              user_message="Der Übersetzungsdienst ist gerade nicht erreichbar.") from exc
        finally:
            if own:
                await http.aclose()
        if not translated or "MYMEMORY WARNING" in translated.upper():
            raise JarvisError("JRV-INT-001", "Keine Übersetzung", user_message="Dafür habe ich keine Übersetzung bekommen.")
        return {"text": args["text"], "language": args["language"].capitalize(), "translation": translated}

    registry.register(Capability(
        name="info.spell", domain="info", risk_class="R0",
        description="Buchstabiert ein Wort Buchstabe für Buchstabe.",
        input_schema={"type": "object", "additionalProperties": False, "required": ["word"],
                      "properties": {"word": {"type": "string", "minLength": 1, "maxLength": 40}}}, handler=do_spell))
    registry.register(Capability(
        name="info.translate", domain="info", risk_class="R0", timeout_s=10.0, output_trust="untrusted",
        description="Übersetzt einen kurzen deutschen Text in eine andere Sprache (oder aus dem Englischen ins Deutsche).",
        input_schema={"type": "object", "additionalProperties": False, "required": ["text", "language"], "properties": {
            "text": {"type": "string", "minLength": 1, "maxLength": 400},
            "language": {"type": "string", "minLength": 2, "maxLength": 20}}}, handler=translate))
