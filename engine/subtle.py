"""Subtle gender-based abuse (M2d): sexual requests aimed at her, stalking and
controlling behaviour, indirect threats, and negation. Patterns live in
engine/lexicon/subtle.yaml (regexes per script, for native-speaker review).

Reason ids (engine/rules.py maps them to GBV types):
- photo_request       photo/video/camera request + "her" (-ሽ, anchi, you) or a
                      private setting (alone, at night, in bed, no one will see)
- private_request     "should I come / call me" + a private setting (alone, in
                      bed, shower, no one will see)
- photo_request_bare  photo request with neither: counts only in context="gasha"
                      (she forwarded it, so it was unwanted)
- wearing_question    "what are you wearing (now)"
- stalking_words      strong stalking/control signal (following, location,
                      password, "who are you talking to", "you can't escape me")
- stalking_presence   "I'm outside your house", "waiting for you", "I saw you",
                      unless the context is friendly ("let's go", "give me the key")
- indirect_threat     "you'll regret", "last warning", "your end won't be pretty",
                      unless clearly playful (😂, "regret missing this concert")
- negated_threat      (safe) "I won't hurt you", አልጎዳሽም: no threat
- safe_context        (safe) a pattern above matched but its safe reading won
                      (wedding photo, "let's go 🚗", "regret missing this
                      concert 😂"): no model may flag the message either

A safe event word (wedding, party, meeting, ሰርግ, serg) cancels photo requests
and "what are you wearing". All of these are SUBTLE: in context="zebegna" a
message whose only abuse reasons are subtle gets confidence "low".
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml

from engine.translit import fold_word, latin_to_geez, merge_lookalikes

SUBTLE_PATH = Path(__file__).resolve().parent / "lexicon" / "subtle.yaml"
SCRIPTS = ("geez", "latin", "en")

SUBTLE_REASONS = frozenset({"photo_request", "photo_request_bare", "private_request",
                            "wearing_question",
                            "stalking_words", "stalking_presence", "indirect_threat"})

_NEG_PREFIX = fold_word("አል")
_NEG_SUFFIX = fold_word("ም")


@lru_cache(maxsize=1)
def patterns() -> dict[str, re.Pattern]:
    """One compiled alternation per category (all scripts)."""
    return compile_pattern_file(SUBTLE_PATH)


@lru_cache(maxsize=None)
def compile_pattern_file(path: Path) -> dict[str, re.Pattern]:
    """Load a YAML file of {category: {geez|latin|en: [regex, ...]}} and compile
    one alternation per category (Ge'ez patterns get look-alike letters merged)."""
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    out = {}
    for cat, by_script in data.items():
        parts = []
        for script in SCRIPTS:
            for p in (by_script or {}).get(script) or []:
                parts.append(merge_lookalikes(p) if script == "geez" else p)
        out[cat] = re.compile("|".join(f"(?:{p})" for p in parts)) if parts else re.compile(r"(?!x)x")
    return out


def has(category: str, clean: str) -> bool:
    return bool(patterns()[category].search(clean))


def strip_negated(clean: str) -> str:
    """Remove negated harm phrases ("I won't hurt you" -> "I  you") so that the
    threat word lists do not fire on them."""
    return patterns()["negation"].sub(" ", clean)


_LATIN_NEG = re.compile(r"\bal[a-z]{3,}m\b")


def negated_amharic(clean: str, key_tokens: list[str], harm_keys: set[str]) -> bool:
    """A negative verb አል-<harm stem>-...-ም, e.g. አልጎዳሽም / algodashim
    "I won't hurt you (f)"."""
    keys = list(key_tokens) + [fold_word(latin_to_geez(t)) for t in _LATIN_NEG.findall(clean)]
    for k in keys:
        if k.startswith(_NEG_PREFIX) and k.endswith(_NEG_SUFFIX):
            body = k[len(_NEG_PREFIX):]
            if any(body.startswith(h) for h in harm_keys):
                return True
    return False


def is_negated(clean: str, key_tokens: list[str], harm_keys: set[str]) -> bool:
    return bool(patterns()["negation"].search(clean)) or negated_amharic(clean, key_tokens,
                                                                          harm_keys)


def detect(clean: str, context: str | None) -> list[str]:
    """Subtle abuse reason ids found in the cleaned text, or ["safe_context"]
    when a pattern matched but its safe reading (event, friendly, playful) won."""
    reasons, cancelled = [], False
    safe_event = has("safe_event", clean)

    if has("photo_request", clean) and not has("money", clean):
        if safe_event:
            cancelled = True
        elif has("photo_target", clean) or has("private_setting", clean) or has("night", clean):
            reasons.append("photo_request")
        elif context == "gasha":
            reasons.append("photo_request_bare")
    elif has("visit_request", clean) and has("private_setting", clean):
        if safe_event:
            cancelled = True
        else:
            reasons.append("private_request")
    if has("wearing_question", clean):
        if safe_event:
            cancelled = True
        else:
            reasons.append("wearing_question")

    if has("stalking_control", clean):
        reasons.append("stalking_words")
    elif has("stalking_presence", clean):
        if has("friendly", clean):
            cancelled = True
        else:
            reasons.append("stalking_presence")

    if has("indirect_threat", clean):
        if has("playful", clean):
            cancelled = True
        else:
            reasons.append("indirect_threat")
    return reasons or (["safe_context"] if cancelled else [])
