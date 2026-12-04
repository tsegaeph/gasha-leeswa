"""Recipe-bot disguise ("Ye-Bet Migib") and secret-word routing."""

from __future__ import annotations

import hmac
import random
import unicodedata

from shared.content import LANGS, get, text

RECIPE_KEYS = ("shiro", "misir", "firfir", "kitfo", "genfo")

# Routing outcomes for an incoming text message.
UNLOCK = "unlock"    # secret word: open (or re-show) the real menu
RECIPE = "recipe"    # disguise: answer with a recipe
COLLECT = "collect"  # real menu open: collect for analysis


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).strip().casefold()


def is_secret(message: str | None, secret: str | None) -> bool:
    """Case-insensitive, constant-time comparison with the secret word."""
    if not message or not secret or not secret.strip():
        return False
    return hmac.compare_digest(_norm(message).encode(), _norm(secret).encode())


def route(message: str | None, secret: str | None, unlocked: bool,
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
