"""Recipe-bot disguise ("Ye-Bet Migib") and secret-word routing."""

from __future__ import annotations

import hmac
import random
from collections.abc import Iterable

from engine.normalize import fold_word
from shared.content import LANGS, get, text

RECIPE_KEYS = ("shiro", "misir", "firfir", "kitfo", "genfo")

# Routing outcomes for an incoming text message.
UNLOCK = "unlock"    # secret word: open (or re-show) the real menu
RECIPE = "recipe"    # disguise: answer with a recipe
COLLECT = "collect"  # real menu open: collect for analysis

Secrets = str | Iterable[str] | None


def parse_secrets(value: Secrets) -> tuple[str, ...]:
    """SECRET_WORD may hold several words separated by commas ("berbere,በርበሬ").
    Returns them folded (engine.normalize.fold_word), empty ones dropped."""
    if not value:
        return ()
    words = value.split(",") if isinstance(value, str) else value
    return tuple(dict.fromkeys(f for f in (fold_word(w) for w in words) if f))


def is_secret(message: str | None, secrets: Secrets) -> bool:
    """True if `message` is one of the secret words, compared after folding:
    Latin case-insensitive and trimmed; Ge'ez with the Amharic look-alike
    letters merged (ሐ/ኀ/ሀ, ሠ/ሰ, ዐ/አ, ፀ/ጸ). Every word is compared in
    constant time, without stopping at the first match."""
    words = parse_secrets(secrets)
    if not message or not words:
        return False
    got = fold_word(message).encode()
    if not got:
        return False
    hits = [hmac.compare_digest(got, w.encode()) for w in words]
    return any(hits)


def route(message: str | None, secret: Secrets, unlocked: bool,
          forwarded: bool = False) -> str:
    """Decide what to do with a message. A forwarded message never unlocks."""
    if not forwarded and is_secret(message, secret):
        return UNLOCK
    return COLLECT if unlocked else RECIPE


def disguise_lang(session_lang: str | None, telegram_lang: str | None) -> str:
    """Language for recipe screens: her choice, else Telegram's app language."""
    if session_lang in LANGS:
        return session_lang
    if telegram_lang and telegram_lang.lower().startswith("am"):
        return "am"
    return "en"


def recipe(key: str, lang: str) -> str:
    return text(f"recipes.{key}.body", lang)


def recipe_title(key: str, lang: str) -> str:
    return text(f"recipes.{key}.title", lang)


def random_recipe(lang: str, rng: random.Random | None = None) -> str:
    return recipe((rng or random).choice(RECIPE_KEYS), lang)


def commands(lang: str) -> list[tuple[str, str]]:
    """The only commands ever registered with Telegram (food-themed)."""
    desc = get("commands", lang)
    return [(c, desc[c]) for c in ("start", "random", "clear")]
