"""Load engine/lexicon/*.yaml and match categories against prepared text."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

from engine.translit import fold_word, fold_words, latin_to_geez, merge_lookalikes

LEXICON_DIR = Path(__file__).resolve().parent / "lexicon"

# Matched word by word without sound folding (folding would merge ቁጥሬ "my
# number" with ቁጥር "number", or አንተ "you" with the start of እንተኛ).
EXACT_CATEGORIES = {"second_person", "self_reference", "markers", "help_question"}
# Ge'ez entries with at most this many syllables must be a whole word
# (plus one optional prefix / suffix); longer ones match as stems.
WHOLE_WORD_MAX_SYLLABLES = 3
PREFIXES = ("የ", "ለ", "በ", "ከ")
SUFFIXES = (
    "ሽ", "ህ", "ን", "ሽን", "ህን", "ው", "ዋ", "ዎች", "ዎችን", "ዎችሽን", "ኦች",
    "ቹ", "ዬ", "ዬን", "ችን", "ቸው", "ም", "ሽም", "ና", "ነሽ", "ናት", "ነህ", "ነት",
)
_PREFIX_KEYS = ("", *(fold_word(p) for p in PREFIXES))
_SUFFIX_KEYS = {"", *(fold_word(s) for s in SUFFIXES)}
_LATIN_TOKEN = re.compile(r"[a-z']+")
_GEEZ_TOKEN = re.compile(r"[ሀ-ፚ]+")


@dataclass(frozen=True)
class AmEntry:
    text: str
    key: str  # sound key; words separated by " "
    stem: bool  # True: match anywhere; False: whole word (+affixes)


@dataclass
class Lexicon:
    en: dict[str, list[re.Pattern]] = field(default_factory=dict)
    am: dict[str, list[AmEntry]] = field(default_factory=dict)
    exact_geez: dict[str, set[str]] = field(default_factory=dict)
    exact_latin: dict[str, set[str]] = field(default_factory=dict)
    am_latin_words: set[str] = field(default_factory=set)
    en_common: set[str] = field(default_factory=set)


def _load_yaml(name: str) -> dict[str, list[str]]:
    with open(LEXICON_DIR / f"{name}.yaml", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return {cat: [str(w).strip().lower() for w in words or []] for cat, words in data.items()}


def _en_pattern(phrase: str) -> re.Pattern:
    """Whole-word pattern tolerant of repeated letters and simple endings."""
    parts = []
    for ch in phrase:
        if ch.isalpha():
            parts.append(re.escape(ch) + "+")
        elif ch.isspace():
            parts.append(r"\s+")
        else:
            parts.append(re.escape(ch))
    return re.compile(r"(?<![a-z'])" + "".join(parts) + r"(?:s|es|ed|d|ing)?(?![a-z])")


def _am_entry(geez: str) -> AmEntry | None:
    words = fold_words(merge_lookalikes(geez))
    if not words:
        return None
    syllables = words[0].count(".")
    stem = len(words) > 1 or syllables > WHOLE_WORD_MAX_SYLLABLES
    return AmEntry(geez, " ".join(words), stem)


@lru_cache(maxsize=1)
def load() -> Lexicon:
    lex = Lexicon()
    en, am, am_latn = _load_yaml("en"), _load_yaml("am"), _load_yaml("am_latn")

    lex.en_common = set(en.pop("common_words", []))
    for cat, words in en.items():
        lex.en[cat] = [_en_pattern(w) for w in words]

    for cat, words in am.items():
        if cat in EXACT_CATEGORIES:
            lex.exact_geez[cat] = {merge_lookalikes(w) for w in words}
        else:
            lex.am.setdefault(cat, []).extend(e for e in map(_am_entry, words) if e)

    for cat, words in am_latn.items():
        lex.am_latin_words.update(t for w in words for t in w.split())
        if cat in EXACT_CATEGORIES:
            lex.exact_latin[cat] = set(words)
        else:
            entries = (_am_entry(latin_to_geez(w)) for w in words)
            lex.am.setdefault(cat, []).extend(e for e in entries if e)
    return lex


def _word_match(entry_key: str, token_key: str) -> bool:
    for prefix in _PREFIX_KEYS:
        if token_key.startswith(prefix + entry_key):
            if token_key[len(prefix) + len(entry_key):] in _SUFFIX_KEYS:
                return True
    return False


def _phrase_in(phrase: str, tokens: list[str]) -> bool:
    return f" {phrase} " in f" {' '.join(tokens)} "


class TextView:
    """Pre-computed views of one prepared message, for fast category matching."""

    def __init__(self, clean: str, geez: str):
        self.clean = clean
        self.latin_tokens = _LATIN_TOKEN.findall(clean)
        self.geez_tokens = _GEEZ_TOKEN.findall(clean)  # native Ge'ez only
        self.key_tokens = fold_words(geez)  # native + transliterated
        self.key_text = " " + " ".join(self.key_tokens) + " "

    def matches(self, category: str, lex: Lexicon | None = None) -> list[str]:
        """Return the lexicon entries of `category` found in this text."""
        lex = lex or load()
        found = [p.pattern for p in lex.en.get(category, []) if p.search(self.clean)]
        found += [w for w in lex.exact_geez.get(category, ()) if _phrase_in(w, self.geez_tokens)]
        found += [w for w in lex.exact_latin.get(category, ()) if _phrase_in(w, self.latin_tokens)]
        for e in lex.am.get(category, []):
            if e.stem:
                hit = e.key in self.key_text
            else:
                hit = any(_word_match(e.key, t) for t in self.key_tokens)
            if hit:
                found.append(e.text)
        return found

    def has(self, category: str) -> bool:
        return bool(self.matches(category))


def amharic_latin_score(tokens: list[str]) -> int:
    """Count Latin tokens that look like Amharic (lexicon words or known Amharic sound keys)."""
    lex = load()
    word_keys = [e.key for entries in lex.am.values() for e in entries if not e.stem]
    score = 0
    for t in tokens:
        if t in lex.en_common:
            continue
        if t in lex.am_latin_words:
            score += 1
            continue
        key = fold_word(latin_to_geez(t))
        if key and any(_word_match(k, key) for k in word_keys):
            score += 1
    return score


def english_score(tokens: list[str]) -> int:
    common = load().en_common
    return sum(t in common for t in tokens)
