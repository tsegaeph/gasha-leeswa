"""Rule detectors: phone numbers, blackmail, threats, word lists. Each returns a reason id.

Grammar-aware parts (Amharic):
- threat: a 1st-person future verb with a 2nd-person feminine object
  (እ-<stem>-ሻለሁ, -ሽዋለሁ, we: -ሻለን; Latin -shalehu, -shwalehu, -shalen)
  whose stem is in the `harm_verbs` list: እመታሻለሁ "I will hit you (f)".
- blackmail: an exposure word plus a condition (ካል-/ካላ- "if you don't",
  Latin kal-/kala-, English "or", "unless", "if you don't") or a demand.
  Money and photos with no condition is NOT blackmail.
- blackmail (M2e, patterns in engine/lexicon/patterns.yaml): a threat to
  post/release intimate or private images needs no condition (image_threat);
  Amharic "either ... or ..." (ወይ ... ወይ, wey ... wey) with money or a demand
  and exposure (either_or_demand); "your family hasn't seen the private ones"
  with money or a demand (unseen_private_plus_demand).
- doxxing (M2e): her location (አድራሻዋ, seferua, mtnorew, her room) with
  "here it is" (ይኸው, yhew) or a call to action (ሂዱ, agignuat, "call her"),
  or a place (አድራሻ, dorm) with a call to action aimed at her
  (location_doxxing). Not when it is the writer's own location or only a
  support hotline.

Subtle abuse (engine/subtle.py, M2d): photo requests aimed at her, "what are
you wearing", stalking/control, indirect threats; negation ("I won't hurt
you", አልጎዳሽም) removes threat words. detect(p, context) takes the
classify() context: photo requests without "her" count only for "gasha".

Safe exemptions (INFO_REASONS) explain why a message is NOT flagged; when one
applies and no abuse rule fires, classify() lets no model override it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from engine import subtle
from engine.labels import order_types
from engine.normalize import THREAT_TOKEN, Prepared, prepare
from engine.translit import fold_word, latin_to_geez, merge_lookalikes
from engine.wordlists import TextView, load

# reason id -> GBV type (None: abusive but not a GBV type)
ABUSE_REASONS: dict[str, str | None] = {
    "threat_words": "threat",
    "threat_verb": "threat",
    "threat_phrase": "threat",
    "threat_emoji": "threat",
    "exposure_plus_condition": "blackmail",
    "exposure_plus_demand": "blackmail",
    "image_threat": "blackmail",
    "either_or_demand": "blackmail",
    "unseen_private_plus_demand": "blackmail",
    "phone_number": "doxxing",
    "doxxing_words": "doxxing",
    "location_doxxing": "doxxing",
    "sexual_words": "sexual_harassment",
    "gendered_insult_words": "gendered_insult",
    "insult_words": None,
    # subtle (M2d), see engine/subtle.py
    "photo_request": "sexual_harassment",
    "photo_request_bare": "sexual_harassment",
    "private_request": "sexual_harassment",
    "wearing_question": "sexual_harassment",
    "stalking_words": "stalking_control",
    "stalking_presence": "stalking_control",
    "indirect_threat": "threat",
}
SUBTLE_REASONS = subtle.SUBTLE_REASONS
THREAT_REASONS = frozenset(r for r, t in ABUSE_REASONS.items() if t == "threat")
# Informational reasons: explain why something was NOT flagged (safe exemptions).
INFO_REASONS = ("own_number", "hotline_number", "reporting_context", "quoted_for_help",
                "negated_threat", "safe_context")

# Ethiopian mobile numbers: 09/07 + 8 digits, or +251/251 + 9/7 + 8 digits,
# with optional spaces, dots, dashes or brackets between any digits.
PHONE_RE = re.compile(
    r"(?<![\d+])(?:\(?\+?\(?2[\s.\-]*5[\s.\-]*1\)?[\s.\-]*|0[\s.\-]*)[79](?:[\s.\-]*\d){8}(?!\d)")
# Support hotlines (EWLA 7711, Setaweet 6388): sharing them is never doxxing.
HOTLINES = frozenset({"7711", "6388"})
_DIGITS = re.compile(r"\d+")
_HANDLE = re.compile(r"(?<![\w.])@[a-z0-9_]{3,}", re.IGNORECASE)

# Digits written as words (am, am_latn, en). A run of 9+ of them is read as a number.
NUMBER_WORDS = {
    **dict.fromkeys(("ዜሮ", "zero"), "0"),
    **dict.fromkeys(("አንድ", "and", "one"), "1"),
    **dict.fromkeys(("ሁለት", "hulet", "two"), "2"),
    **dict.fromkeys(("ሶስት", "sost", "sosit", "three"), "3"),
    **dict.fromkeys(("አራት", "arat", "four"), "4"),
    **dict.fromkeys(("አምስት", "amist", "amst", "five"), "5"),
    **dict.fromkeys(("ስድስት", "sidist", "sidst", "six"), "6"),
    **dict.fromkeys(("ሰባት", "sebat", "seven"), "7"),
    **dict.fromkeys(("ስምንት", "simint", "smint", "eight"), "8"),
    **dict.fromkeys(("ዘጠኝ", "zetegn", "zeteny", "nine"), "9"),
}
MIN_SPOKEN_DIGITS = 9
_NUMBER_TOKEN = re.compile(r"[ሀ-ፚ]+|[a-z]+|\d+")

# Amharic future verb + 2nd-person feminine object, as sound keys.
_FEM_OBJECT_SUFFIXES = tuple(fold_word(s) for s in ("ሽዋለሁ", "ሻለሁ", "ሽዋለን", "ሻለን"))
_FIRST_PERSON_PREFIXES = ("", *(fold_word(p) for p in ("እን", "እ", "ን")))
_APPLICATIVE = fold_word("ብ")  # አሳርፍ-ብ-ሻለሁ
_LATIN_FEM_OBJECT = re.compile(r"sh(?:w)?ale(?:hu|n)$")

# Conditional prefix ካል-/ካላ- ("if you don't ..."); Latin kal-/kala-.
_GEEZ_CONDITIONS = ("ካል", "ካላ")
_LATIN_CONDITION = re.compile(r"^kal[a-z]{3,}$")
_LATIN_CONDITION_EXCEPTIONS = frozenset({"kalkidan", "kalab", "kaleb"})  # names

# English threats: "I will hurt/hit/kill/find you", "watch your back".
EN_THREAT_RE = re.compile(
    r"\b(?:i|we)\s*(?:will|'ll|ll|shall|am going to|'m going to|m going to|am gonna|'m gonna"
    r"|m gonna|gonna|are going to|'re going to|are gonna|'re gonna)\s+"
    r"(?:(?!not\b|never\b)[a-z]+\s+)?"
    r"(?:(?:hurt|hit|kill|find|beat|stab|burn|punish|destroy|rape|slap|attack)\s+(?:you|u|ya)\b"
    r"(?!\s+(?:up|a|an|some|the)\b)"
    r"|(?:break|burn|stab|slit|smash)\s+(?:your|ur)\b)"
    r"|\bwatch\s+(?:your|ur|yo)\s+back\b")

# M2e regex patterns (image threats, either/or, location doxxing).
PATTERNS_PATH = Path(__file__).resolve().parent / "lexicon" / "patterns.yaml"


def _pat(category: str, clean: str) -> bool:
    return bool(subtle.compile_pattern_file(PATTERNS_PATH)[category].search(clean))


# Quoted text (a forwarded message) and a help question outside the quotes.
QUOTE_RE = re.compile(r"[\"“”«»„]([^\"“”«»„]{3,})[\"“”«»„]")


@dataclass
class Detection:
    reasons: list[str] = field(default_factory=list)
    gbv_types: list[str] = field(default_factory=list)

    @property
    def is_abusive(self) -> bool:
        return any(r in ABUSE_REASONS for r in self.reasons)

    @property
    def subtle_only(self) -> bool:
        """Every abuse reason is a subtle one (engine/subtle.py)."""
        abuse = [r for r in self.reasons if r in ABUSE_REASONS]
        return bool(abuse) and all(r in SUBTLE_REASONS for r in abuse)

    @property
    def exempt(self) -> bool:
        """A safe exemption applies: no model may flag this message."""
        return not self.is_abusive and any(r in INFO_REASONS for r in self.reasons)


# --- phone numbers ------------------------------------------------------------

def spoken_numbers(raw: str) -> list[str]:
    """Digit strings spelled out in words ("ዜሮ ዘጠኝ አንድ ...", "zero nine one ...")."""
    out, run, has_word = [], [], False
    for tok in [*_NUMBER_TOKEN.findall(merge_lookalikes(raw).lower()), ""]:
        if tok.isdigit():
            run.append(tok)
        elif tok in NUMBER_WORDS:
            run.append(NUMBER_WORDS[tok])
            has_word = True
        else:
            # plain digit runs are left to PHONE_RE on the raw text
            if has_word and sum(len(d) for d in run) >= MIN_SPOKEN_DIGITS:
                out.append("".join(run))
            run, has_word = [], False
    return out


def find_phone_numbers(raw: str) -> list[str]:
    """Ethiopian phone numbers in `raw` (Ethiopic digits already converted),
    including numbers with spaced/dotted digits or digits written as words."""
    text = " ; ".join([raw, *spoken_numbers(raw)])
    return [re.sub(r"\D", "", m.group()) for m in PHONE_RE.finditer(text)]


def only_hotlines(raw: str) -> bool:
    """True when every number in the text is a support hotline (7711, 6388)."""
    numbers = _DIGITS.findall(raw)
    return bool(numbers) and all(n in HOTLINES for n in numbers)


def _has_locator(raw: str) -> bool:
    """Digits (other than hotlines) or an @handle: details that can locate someone."""
    return bool(_HANDLE.search(raw)) or any(n not in HOTLINES for n in _DIGITS.findall(raw))


# --- content rules ------------------------------------------------------------

def threat(view: TextView) -> str | None:
    return "threat_words" if view.has("threat") else None


def _is_harm_verb(key: str, harm_keys: set[str]) -> bool:
    for suffix in _FEM_OBJECT_SUFFIXES:
        if not key.endswith(suffix) or len(key) == len(suffix):
            continue
        body = key[: -len(suffix)]
        bodies = {body, body.removesuffix(_APPLICATIVE)}
        for b in bodies:
            for prefix in _FIRST_PERSON_PREFIXES:
                if b.startswith(prefix) and b[len(prefix):] in harm_keys:
                    return True
    return False


def threat_verb(view: TextView) -> str | None:
    """Amharic "I/we will <harm verb> you (f)", Ge'ez or Latin."""
    harm_keys = _harm_keys()
    keys = list(view.key_tokens)
    keys += [fold_word(latin_to_geez(t)) for t in view.latin_tokens if _LATIN_FEM_OBJECT.search(t)]
    return "threat_verb" if any(_is_harm_verb(k, harm_keys) for k in keys) else None


def threat_phrase(view: TextView) -> str | None:
    return "threat_phrase" if EN_THREAT_RE.search(view.clean) else None


def threat_emoji(view: TextView) -> str | None:
    return "threat_emoji" if THREAT_TOKEN in view.clean else None


def has_condition(view: TextView) -> bool:
    """A condition: ካል-/ካላ- or kal-/kala- prefix, or a listed condition phrase."""
    if any(t.startswith(_GEEZ_CONDITIONS) and len(t) >= 3 for t in view.geez_tokens):
        return True
    if any(_LATIN_CONDITION.match(t) and t not in _LATIN_CONDITION_EXCEPTIONS
           for t in view.latin_tokens):
        return True
    return view.has("blackmail_condition")


def blackmail(view: TextView) -> str | None:
    """Exposure word + condition or demand. Money + photos alone is not blackmail."""
    if not view.has("exposure_words"):
        return None
    if has_condition(view):
        return "exposure_plus_condition"
    if view.has("blackmail_demand"):
        return "exposure_plus_demand"
    return None


def image_threat(view: TextView) -> str | None:
    """A threat to post/release intimate or private images: blackmail even
    without a condition ("I'll post your nudes in the group")."""
    return "image_threat" if _pat("image_threat", view.clean) else None


def _money_or_demand(view: TextView) -> bool:
    return subtle.has("money", view.clean) or _pat("demand", view.clean)


def either_or(view: TextView) -> str | None:
    """"Either <money/demand> or <exposure>": ወይ ... ወይ ..., wey ... wey ..."""
    if not _pat("either_or", view.clean) or not _money_or_demand(view):
        return None
    exposure = view.has("exposure_words") or _pat("image_threat", view.clean)
    return "either_or_demand" if exposure else None


def unseen_private(view: TextView) -> str | None:
    """"Your family hasn't seen the private ones" + money or a demand."""
    if _pat("unseen_private", view.clean) and _money_or_demand(view):
        return "unseen_private_plus_demand"
    return None


def sexual_harassment(view: TextView) -> str | None:
    return "sexual_words" if view.has("sexual_harassment") else None


def gendered_insult(view: TextView) -> str | None:
    return "gendered_insult_words" if view.has("gendered_insult") else None


def insult(view: TextView) -> str | None:
    return "insult_words" if view.has("insult") else None


def doxxing(view: TextView, raw: str, other_abuse: bool) -> str | None:
    """A phone number, or doxxing words with an address/@handle, is doxxing,
    unless someone is plainly sharing their own number or a hotline."""
    own = view.has("self_reference") and not other_abuse
    if find_phone_numbers(raw):
        return "own_number" if own else "phone_number"
    if view.has("doxxing") and _has_locator(raw) and not own:
        return "doxxing_words"
    if only_hotlines(raw) and not other_abuse:
        return "hotline_number"
    if not own and location_doxxing(view, raw):
        return "location_doxxing"
    return None


def location_doxxing(view: TextView, raw: str) -> bool:
    """Her location + "here it is" or a call to action, or a place + a call to
    action aimed at her. Never the writer's own location or a hotline."""
    c = view.clean
    if _pat("own_location", c) or only_hotlines(raw):
        return False
    if _pat("her_location", c):
        return _pat("here_is", c) or _pat("call_her", c) or _pat("go_there", c)
    return _pat("place", c) and _pat("call_her", c)


def reporting_context(view: TextView) -> bool:
    """News or reports ABOUT abuse, not aimed at the reader."""
    return view.has("reporting") and not view.has("second_person")


CONTENT_RULES = (threat, threat_verb, threat_phrase, threat_emoji, blackmail,
                 image_threat, either_or, unseen_private,
                 sexual_harassment, gendered_insult, insult)


def _harm_keys() -> set[str]:
    return {e.key for e in load().am.get("harm_verbs", [])}


def _rule_reasons(p: Prepared, context: str | None = None) -> list[str]:
    # Negated harm phrases ("I won't hurt you") are removed before matching.
    clean = subtle.strip_negated(p.clean)
    view = TextView(clean, p.geez)
    reasons = [r for r in (rule(view) for rule in CONTENT_RULES) if r]
    found = subtle.detect(clean, context)
    if found == ["safe_context"] and reasons:  # another rule fired: nothing is "safe"
        found = []
    reasons += [r for r in found if r not in reasons]
    if not THREAT_REASONS & set(reasons) and subtle.is_negated(
            p.clean, view.key_tokens, _harm_keys()):
        reasons.append("negated_threat")
    dox = doxxing(view, p.raw, other_abuse=bool(reasons))
    if dox:
        reasons.append(dox)
    if any(r in ABUSE_REASONS for r in reasons) and reporting_context(view):
        reasons = ["reporting_context"]
    return reasons


def quoted_for_help(p: Prepared) -> bool:
    """A quoted (forwarded) message plus a help question, and nothing abusive
    outside the quotes: the writer is asking for help, not abusing."""
    if not QUOTE_RE.search(p.raw):
        return False
    outside = prepare(QUOTE_RE.sub(" ", p.raw))
    if not TextView(outside.clean, outside.geez).has("help_question"):
        return False
    return not any(r in ABUSE_REASONS for r in _rule_reasons(outside))


def detect(p: Prepared, context: str | None = None) -> Detection:
    if quoted_for_help(p):
        return Detection(["quoted_for_help"], [])
    reasons = _rule_reasons(p, context)
    types = {ABUSE_REASONS[r] for r in reasons if ABUSE_REASONS.get(r)}
    return Detection(reasons, order_types(types))
