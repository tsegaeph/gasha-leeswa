"""Text cleanup: Amharic look-alike letters, evasion tricks, emoji tokens, language."""

from __future__ import annotations

import re
import unicodedata
from typing import NamedTuple

from engine import wordlists
from engine.translit import latin_to_geez, merge_lookalikes

THREAT_TOKEN = "<THREAT_EMOJI>"
THREAT_EMOJI = ("🔪", "🗡", "🔫", "💣", "☠")  # variation selectors are stripped first

_INVISIBLE = dict.fromkeys(map(ord, "​‌‍⁠﻿­︎️"))
_PUNCT = str.maketrans({
    "።": ".", "፣": ",", "፤": ";", "፥": ":", "፦": ":", "፧": "?", "፨": " ", "፡": " ",
    "’": "'", "‘": "'",
})
# Ethiopic digits 1-9 (there is no Ethiopic zero), used for phone numbers.
_GEEZ_DIGITS = str.maketrans({chr(0x1369 + i): str(i + 1) for i in range(9)})
# Evasion swaps only where a digit/symbol touches a Latin letter (k1ll, b@d),
# so numbers like 0911223344 or 100 birr are left alone.
_EVASION_RE = re.compile(r"(?<=[a-z])[0134@$]{1,2}(?![0-9])|(?<![0-9])[0134@$]{1,2}(?=[a-z])")
_EVASION = str.maketrans("0134@$", "oieaas")
_REPEATS = re.compile(r"([^\W\d_])\1{2,}")
_SPACES = re.compile(r"\s+")
_LATIN_TOKEN = re.compile(r"[a-z']+")
_GEEZ_LETTER = re.compile(r"[ሀ-ፚ]")
_LATIN_LETTER = re.compile(r"[a-z]")


class Prepared(NamedTuple):
    raw: str  # original text, invisible chars removed, Ethiopic digits -> ASCII
    clean: str  # normalized text in its original script(s)
    lang: str  # "am" | "am_latn" | "en" | "unknown"
    geez: str  # clean text with Amharic Latin words transliterated to Ge'ez


def _clean(text: str) -> str:
    t = unicodedata.normalize("NFC", text).translate(_INVISIBLE).translate(_PUNCT)
    t = merge_lookalikes(t).lower()
    t = _EVASION_RE.sub(lambda m: m.group().translate(_EVASION), t)
    t = _REPEATS.sub(r"\1\1", t)
    for emoji in THREAT_EMOJI:
        t = t.replace(emoji, f" {THREAT_TOKEN} ")
    return _SPACES.sub(" ", t).strip()


def _language(clean: str, am_score: int) -> str:
    geez = len(_GEEZ_LETTER.findall(clean))
    latin = len(_LATIN_LETTER.findall(clean))
    if geez == 0 and latin == 0:
        return "unknown"
    if geez >= latin:
        return "am"
    en_score = wordlists.english_score(_LATIN_TOKEN.findall(clean))
    return "am_latn" if am_score > 0 and am_score >= en_score else "en"


def prepare(text: str) -> Prepared:
    """Full normalization used by the rules."""
    raw = unicodedata.normalize("NFC", text).translate(_INVISIBLE).translate(_GEEZ_DIGITS)
    clean = _clean(text)
    am_score = wordlists.amharic_latin_score(_LATIN_TOKEN.findall(clean))
    lang = _language(clean, am_score)
    geez = clean
    if am_score > 0:  # some Amharic in Latin letters: give the rules a Ge'ez version
        common = wordlists.load().en_common
        geez = _LATIN_TOKEN.sub(
            lambda m: m.group() if m.group() in common else latin_to_geez(m.group()), clean
        )
    return Prepared(raw, clean, lang, geez)


def normalize(text: str) -> tuple[str, str]:
    """Return (clean_text, lang). Use prepare() to also get the Ge'ez version."""
    p = prepare(text)
    return p.clean, p.lang


_EDGE_PUNCT = " \t\r\n.,!?;:'\"።፣፤፥፦፧"


def fold_word(text: str) -> str:
    """A short word folded for exact comparison (Gasha's secret words): NFC,
    invisible characters removed, Amharic look-alike letters merged (ሐ/ኀ → ሀ,
    ሠ → ሰ, ዐ → አ, ፀ → ጸ), case folded, inner spaces collapsed, surrounding
    spaces and punctuation trimmed. No evasion swaps (0 stays 0)."""
    t = unicodedata.normalize("NFC", text or "").translate(_INVISIBLE)
    t = merge_lookalikes(t).casefold()
    return _SPACES.sub(" ", t).strip(_EDGE_PUNCT)
