"""Latin-script Amharic <-> Ge'ez transliteration, with the table built from Unicode.

The fidel table is generated from the Ethiopic block (U+1200-U+137F) using the
Unicode character names: each row is one consonant and its 7 forms map to the
vowels e/ä, u, i, a, ie/é, none/ə, o. An 8th (labialized, "wa") form is used
when the row has one.

Also provides:
- merge_lookalikes(): ሀ/ሐ/ኀ, ሰ/ሠ, አ/ዐ, ጸ/ፀ series merged (all 7 forms).
- fold_words(): a loose "sound key" per word so that Ge'ez text and
  transliterated Latin text can be matched against one lexicon, even though
  Latin spelling of Amharic is inconsistent (ä/ə/i/é and ejectives are not
  written reliably).

Run `python -m engine.translit` to export data/translit_review.csv.
"""

from __future__ import annotations

import csv
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REVIEW_CSV = ROOT / "data" / "translit_review.csv"

_PREFIX = "ETHIOPIC SYLLABLE "
_FORM_SUFFIX = ("A", "U", "I", "AA", "EE", "E", "O")
SIXTH = 5  # the vowel-less / ə form
WA = 7  # labialized form (approximate for the separate labialized rows)
GLOTTAL = "GLOTTAL "


def _build_table() -> tuple[dict[str, int], dict[str, str], dict[str, tuple[str, int]]]:
    """Return (row base by consonant, "Cwa" letter by consonant, char -> (consonant, form))."""
    rows: dict[str, int] = {}
    wa_char: dict[str, str] = {}
    info: dict[str, tuple[str, int]] = {}
    for base in range(0x1200, 0x1380, 8):
        name = unicodedata.name(chr(base), "")
        if not (name.startswith(_PREFIX) and name.endswith("A")):
            continue
        cons = name[len(_PREFIX):-1]
        forms = [unicodedata.name(chr(base + i), "") for i in range(7)]
        if forms != [_PREFIX + cons + s for s in _FORM_SUFFIX] or cons in rows:
            continue
        rows[cons] = base
        for i in range(7):
            info[chr(base + i)] = (cons, i)
        eighth = unicodedata.name(chr(base + 7), "")
        if eighth in (_PREFIX + cons + "WA", _PREFIX + cons + "WAA"):
            wa_char[cons] = chr(base + 7)
        if eighth.startswith(_PREFIX + cons):  # WA, WAA or the rare OA form
            info[chr(base + 7)] = (cons, WA)
    # Separate labialized rows (ቈ ኰ ጐ ...): treat every form as "Cwa".
    for cp in range(0x1200, 0x1380):
        ch = chr(cp)
        name = unicodedata.name(ch, "")
        m = re.fullmatch(_PREFIX + r"([A-Z]+?)W(A|AA|I|EE|E)", name)
        if ch not in info and m and m.group(1) in rows:
            info[ch] = (m.group(1), WA)
            if m.group(2) == "AA":  # ቋ ኳ ጓ ኋ: the usual "qwa kwa gwa hwa"
                wa_char[m.group(1)] = ch
    return rows, wa_char, info


ROWS, WA_CHAR, CHAR_INFO = _build_table()

# Unicode consonant name -> Latin spelling used for output (geez_to_latin).
CONS_TO_LATIN = {
    "H": "h", "L": "l", "HH": "h", "M": "m", "SZ": "s", "R": "r", "S": "s",
    "SH": "sh", "Q": "q", "QH": "q", "B": "b", "V": "v", "T": "t", "C": "ch",
    "X": "h", "N": "n", "NY": "ny", GLOTTAL: "", "K": "k", "KX": "kh",
    "W": "w", "PHARYNGEAL ": "", "Z": "z", "ZH": "zh", "Y": "y", "D": "d",
    "DD": "d", "J": "j", "G": "g", "GG": "g", "TH": "t", "CH": "ch",
    "PH": "ph", "TS": "ts", "TZ": "ts", "F": "f", "P": "p",
}
FORM_TO_LATIN = ("e", "u", "i", "a", "ie", "", "o")
GLOTTAL_TO_LATIN = ("a", "u", "i", "a", "ie", "e", "o")

# Latin spelling -> Unicode consonant row (input side, longest match first).
LATIN_TO_CONS = {
    "h": "H", "l": "L", "m": "M", "r": "R", "s": "S", "sh": "SH", "q": "Q",
    "b": "B", "v": "V", "t": "T", "ch": "C", "c": "C", "n": "N", "ny": "NY",
    "gn": "NY", "k": "K", "kh": "KX", "w": "W", "z": "Z", "zh": "ZH",
    "y": "Y", "d": "D", "j": "J", "g": "G", "ph": "PH", "ts": "TS", "f": "F",
    "p": "P", "x": "KX",
    # explicit ejectives, e.g. t'iru, ch'ew, k'onjo
    "t'": "TH", "ch'": "CH", "p'": "PH", "k'": "Q", "q'": "Q", "s'": "TS",
}
LATIN_TO_FORM = {
    "e": 0, "ä": 0, "u": 1, "oo": 1, "i": 2, "a": 3, "aa": 3,
    "ie": 4, "ee": 4, "é": 4, "ə": SIXTH, "o": 6,
}
# A vowel with no consonant before it is written with the አ row.
LATIN_TO_GLOTTAL_FORM = {
    "a": 0, "aa": 0, "ä": 0, "u": 1, "oo": 1, "i": 2,
    "ie": 4, "ee": 4, "é": 4, "e": SIXTH, "ə": SIXTH, "o": 6,
}
_CONS_KEYS = sorted(LATIN_TO_CONS, key=len, reverse=True)
_VOWEL_KEYS = sorted(LATIN_TO_FORM, key=len, reverse=True)
_DOUBLE = re.compile(r"([bcdfghjklmnpqrstvwxyz])\1")
_LATIN_RUN = re.compile(r"[a-zäéə']+")

# Look-alike rows merged by normalization (all 7 forms).
LOOKALIKES = {"HH": "H", "X": "H", "SZ": "S", "PHARYNGEAL ": GLOTTAL, "TZ": "TS"}
_LOOKALIKE_TABLE = {
    ROWS[src] + i: ROWS[dst] + i for src, dst in LOOKALIKES.items() for i in range(7)
}

# Sound-key folding: rows that Latin writers do not tell apart.
_FOLD_CONS = {
    "H": "H", "HH": "H", "X": "H", "KX": "H", "L": "L", "M": "M", "SZ": "S",
    "S": "S", "R": "R", "SH": "SH", "Q": "K", "QH": "K", "K": "K", "B": "B",
    "V": "V", "T": "T", "TH": "T", "C": "C", "CH": "C", "N": "N", "NY": "NY",
    GLOTTAL: "'", "PHARYNGEAL ": "'", "W": "W", "Z": "Z", "ZH": "ZH",
    "Y": "Y", "D": "D", "DD": "D", "J": "J", "G": "G", "GG": "G", "P": "P",
    "PH": "P", "TS": "TS", "TZ": "TS", "F": "F",
}
_ETHIOPIC_WORD = re.compile(r"[ሀ-ፚ]+")


def merge_lookalikes(text: str) -> str:
    """Merge ሐ/ኀ -> ሀ, ሠ -> ሰ, ዐ -> አ, ፀ -> ጸ series (all 7 forms)."""
    return text.translate(_LOOKALIKE_TABLE)


def _syllable(cons: str, form: int) -> str:
    return chr(ROWS[cons] + form)


def _latin_word_to_geez(word: str) -> str:
    word = _DOUBLE.sub(r"\1", word)
    out: list[str] = []
    i = 0
    while i < len(word):
        cons = next((c for c in _CONS_KEYS if word.startswith(c, i)), None)
        if cons:
            i += len(cons)
            row = LATIN_TO_CONS[cons]
            if row in WA_CHAR and word.startswith("wa", i):
                out.append(WA_CHAR[row])
                i += 2
                continue
            vowel = next((v for v in _VOWEL_KEYS if word.startswith(v, i)), None)
            i += len(vowel) if vowel else 0
            out.append(_syllable(row, LATIN_TO_FORM[vowel] if vowel else SIXTH))
            continue
        vowel = next((v for v in _VOWEL_KEYS if word.startswith(v, i)), None)
        if vowel:
            i += len(vowel)
            out.append(_syllable(GLOTTAL, LATIN_TO_GLOTTAL_FORM[vowel]))
        else:  # apostrophe or other leftover
            i += 1
    return "".join(out)


def latin_to_geez(text: str) -> str:
    """Transliterate Latin-script Amharic to Ge'ez. Non-Latin characters pass through."""
    return _LATIN_RUN.sub(lambda m: _latin_word_to_geez(m.group()), text.lower())


def geez_to_latin(text: str) -> str:
    """Transliterate Ge'ez to a plain Latin spelling (for data augmentation)."""
    out = []
    for ch in text:
        if ch not in CHAR_INFO:
            out.append(ch)
            continue
        cons, form = CHAR_INFO[ch]
        latin = CONS_TO_LATIN.get(cons, "")
        if form == WA:
            out.append(latin + "wa")
        elif cons in (GLOTTAL, "PHARYNGEAL "):
            out.append(GLOTTAL_TO_LATIN[form])
        else:
            out.append(latin + FORM_TO_LATIN[form])
    return "".join(out)


def _fold_syllable(ch: str) -> str:
    cons, form = CHAR_INFO[ch]
    code = _FOLD_CONS.get(cons, cons)
    if form == WA:
        return f".{code}A.WA"
    if form == 1 and cons != "W":  # ዉ and ው are used interchangeably
        return f".{code}U"
    if form == 6:
        return f".{code}O"
    return f".{code}A"  # ä, i, a, é, ə all fold together


def fold_word(word: str) -> str:
    """Sound key of one Ge'ez word, e.g. ሸርሙጣ -> '.SHA.RA.MU.TA'."""
    return "".join(_fold_syllable(ch) for ch in word if ch in CHAR_INFO)


def fold_words(text: str) -> list[str]:
    """Sound keys of every Ge'ez word in `text` (other characters are separators)."""
    return [k for k in (fold_word(w) for w in _ETHIOPIC_WORD.findall(text)) if k]


def review_rows(n: int = 200) -> list[dict[str, str]]:
    """The n most common syllables as Latin -> Ge'ez pairs for native review.

    Frequency comes from the Ge'ez text in the engine lexicon and explanation
    files; syllables that never occur there follow in table order.
    """
    corpus = ""
    for path in (ROOT / "engine" / "lexicon" / "am.yaml", ROOT / "engine" / "explanations.yaml"):
        if path.exists():
            corpus += path.read_text(encoding="utf-8")
    freq = Counter(ch for ch in merge_lookalikes(corpus) if ch in CHAR_INFO)

    # One Latin spelling per consonant row (aliases c, gn, x and ejectives skipped).
    consonants = [k for k in LATIN_TO_CONS if k.isalpha() and k not in ("c", "gn", "x")]
    candidates = [v for v in ("a", "u", "i", "ie", "e", "o")]  # bare vowels: አ row
    for cons in consonants:
        vowels = ["e", "u", "i", "a", "ie", "", "o"]
        if LATIN_TO_CONS[cons] in WA_CHAR:
            vowels.append("wa")
        candidates += [cons + v for v in vowels]
    pairs = [(latin, latin_to_geez(latin)) for latin in candidates]
    order = {latin: i for i, latin in enumerate(candidates)}
    pairs.sort(key=lambda p: (-freq[p[1]], order[p[0]]))
    return [{"latin": l, "geez": g, "ok": "", "fix": ""} for l, g in pairs[:n]]


def export_review_csv(path: Path = REVIEW_CSV, n: int = 200) -> Path:
    """Write the review CSV (columns: latin, geez, ok, fix)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["latin", "geez", "ok", "fix"])
        writer.writeheader()
        writer.writerows(review_rows(n))
    return path


if __name__ == "__main__":
    out = export_review_csv(Path(sys.argv[1]) if len(sys.argv) > 1 else REVIEW_CSV)
    print(f"Wrote {out}")
