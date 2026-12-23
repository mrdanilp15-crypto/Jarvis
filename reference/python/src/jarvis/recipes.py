"""Rezepte: suchen (Websuche), Seite laden, schema.org-Rezept (JSON-LD) auslesen, Schritt für Schritt vorlesen."""
from __future__ import annotations

import html
import json
import re
from typing import Any

from .errors import JarvisError

RECIPE = re.compile(r"(?i)^(?:jarvis,? )?(?:such(?:e)? (?:mir )?)?(?:ein |das )?rezept (?:für|fuer|von) (?P<dish>.+?)[.!?]*$"
                    r"|^(?:jarvis,? )?was kann ich (?:heute )?(?:mit|aus) (?P<items>.+?) (?:kochen|machen|backen)[.!?]*$"
                    r"|^(?:jarvis,? )?wie (?:koche|mache|backe|kocht man|macht man|backt man) (?:ich )?(?P<how>.+?)[.!?]*$")
NEXT = re.compile(r"(?i)^(?:und )?(?:der )?(?:nächste[rn]?|naechste[rn]?) schritt|^weiter(?: bitte)?[.!]*$|^und dann\??$|^was (?:kommt|mache ich) (?:jetzt|dann|als nächstes)")
AGAIN = re.compile(r"(?i)^(?:wiederhol(?:e|en)?|nochmal)(?: (?:den|das|bitte))?(?: schritt)?[.!?]*$")
BACK = re.compile(r"(?i)^(?:(?:einen |ein )?schritt zurück|vorheriger schritt|zurück)[.!?]*$")
INGREDIENTS = re.compile(r"(?i)\bzutaten\b|was brauche ich")
STOP = re.compile(r"(?i)^(?:rezept (?:beenden|aus|stopp|fertig)|(?:ich bin )?fertig(?: mit kochen)?|kochen beenden)[.!?]*$")
YES = re.compile(r"(?i)^(?:ja|gern|gerne|klar|ok|okay|mach(?: das)?|bitte|stell (?:ihn|den timer))\b")
MINUTES = re.compile(r"(?i)(\d+)\s*(?:-\s*\d+\s*)?(?:min(?:uten|\.)?|minute)\b|(\d+)\s*(?:std\.?|stunden?)\b")


def query_for(text: str) -> str | None:
    m = RECIPE.match(text.strip())
    if not m:
        return None
    return (m["dish"] or m["items"] or m["how"]).strip()


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", str(value or "")))).strip()


def _find_recipe(node: Any) -> dict | None:
    if isinstance(node, list):
        for item in node:
            if (hit := _find_recipe(item)) is not None:
                return hit
    elif isinstance(node, dict):
        kind = node.get("@type")
        if kind == "Recipe" or (isinstance(kind, list) and "Recipe" in kind):
            return node
        for key in ("@graph", "mainEntity"):
            if (hit := _find_recipe(node.get(key))) is not None:
                return hit
    return None


def _steps(value: Any) -> list[str]:
    out: list[str] = []
    if isinstance(value, str):
        out += [s for s in (p.strip() for p in re.split(r"\n+|(?<=[.!])\s{2,}", _clean(value) if "<" in value else value)) if s]
    elif isinstance(value, list):
        for item in value:
            out += _steps(item)
    elif isinstance(value, dict):
        if value.get("@type") == "HowToSection":
            out += _steps(value.get("itemListElement"))
        else:
            out += _steps(value.get("text") or value.get("name") or "")
    return [_clean(s) for s in out if _clean(s)]


def parse_recipe(page: str, url: str = "") -> dict[str, Any] | None:
    for block in re.findall(r'(?is)<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        recipe = _find_recipe(data)
        if recipe is None:
            continue
        steps = _steps(recipe.get("recipeInstructions"))
        if not steps:
            continue
        return {"title": _clean(recipe.get("name")) or "Rezept", "url": url,
                "ingredients": [_clean(i) for i in recipe.get("recipeIngredient") or [] if _clean(i)][:40],
                "steps": steps[:30], "servings": _clean(recipe.get("recipeYield") if not isinstance(recipe.get("recipeYield"), list)
                                                   else recipe["recipeYield"][0])}
    return None


def step_minutes(step: str) -> int | None:
    m = MINUTES.search(step)
    if not m:
        return None
    return int(m[1]) if m[1] else int(m[2]) * 60


async def find_recipe(search: Any, client: Any, query: str) -> dict[str, Any]:
    results = await search.search(f"{query} Rezept chefkoch", limit=8)
    ordered = sorted(results, key=lambda r: 0 if "chefkoch.de/rezepte/" in r.url else 1)
    for result in ordered[:4]:
        try:
            response = await client.get(result.url)
        except Exception:  # noqa: BLE001 – nächsten Treffer versuchen
            continue
        if response.status_code < 400 and (recipe := parse_recipe(response.text, str(response.url))) is not None:
            return recipe
    raise JarvisError("JRV-INT-001", f"Kein Rezept für {query}", user_message=f"Ich habe kein brauchbares Rezept für {query} gefunden.")
