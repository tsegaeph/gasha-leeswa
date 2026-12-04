"""Rule detectors: phone numbers, blackmail, threats, word lists. Each returns a reason id."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engine.labels import order_types
from engine.normalize import THREAT_TOKEN, Prepared
from engine.wordlists import TextView

# reason id -> GBV type (None: abusive but not a GBV type)
ABUSE_REASONS: dict[str, str | None] = {
    "threat_words": "threat",
    "threat_emoji": "threat",
    "money_plus_exposure": "blackmail",
    "share_threat": "blackmail",
    "phone_number": "doxxing",
    "sexual_words": "sexual_harassment",
    "gendered_insult_words": "gendered_insult",
    "insult_words": None,
}
# Informational reasons: explain why something was NOT flagged.
INFO_REASONS = ("own_number", "reporting_context")

# Ethiopian mobile numbers: 09/07 + 8 digits, or +251/251 + 9/7 + 8 digits,
# with optional spaces, dots, dashes or brackets.
PHONE_RE = re.compile(r"(?<![\d+])(?:\(?\+?\(?251\)?[\s.\-]*|0)[79](?:[\s.\-]*\d){8}(?!\d)")


@dataclass
class Detection:
    reasons: list[str] = field(default_factory=list)
    gbv_types: list[str] = field(default_factory=list)

    @property
    def is_abusive(self) -> bool:
        return any(r in ABUSE_REASONS for r in self.reasons)


def find_phone_numbers(raw: str) -> list[str]:
    """Ethiopian phone numbers in `raw` (Ethiopic digits already converted)."""
    return [re.sub(r"\D", "", m.group()) for m in PHONE_RE.finditer(raw)]


def threat(view: TextView) -> str | None:
    return "threat_words" if view.has("threat") else None


def threat_emoji(view: TextView) -> str | None:
    return "threat_emoji" if THREAT_TOKEN in view.clean else None


def blackmail(view: TextView) -> str | None:
    if not view.has("exposure_words"):
        return None
    if view.has("money_words"):
        return "money_plus_exposure"
    if view.has("share_threat"):
        return "share_threat"
    return None


def sexual_harassment(view: TextView) -> str | None:
    return "sexual_words" if view.has("sexual_harassment") else None


def gendered_insult(view: TextView) -> str | None:
    return "gendered_insult_words" if view.has("gendered_insult") else None


def insult(view: TextView) -> str | None:
    return "insult_words" if view.has("insult") else None


def doxxing(view: TextView, raw: str, other_abuse: bool) -> str | None:
    """A phone number is doxxing unless someone is plainly sharing their own."""
    if not find_phone_numbers(raw):
        return None
    if view.has("self_reference") and not other_abuse:
        return "own_number"
    return "phone_number"


def reporting_context(view: TextView) -> bool:
    """News or reports ABOUT abuse, not aimed at the reader."""
    return view.has("reporting") and not view.has("second_person")


CONTENT_RULES = (threat, threat_emoji, blackmail, sexual_harassment, gendered_insult, insult)


def detect(p: Prepared) -> Detection:
    view = TextView(p.clean, p.geez)
    reasons = [r for r in (rule(view) for rule in CONTENT_RULES) if r]
    dox = doxxing(view, p.raw, other_abuse=bool(reasons))
    if dox:
        reasons.append(dox)
    if any(r in ABUSE_REASONS for r in reasons) and reporting_context(view):
        reasons = ["reporting_context"]
    types = {ABUSE_REASONS[r] for r in reasons if ABUSE_REASONS.get(r)}
    return Detection(reasons, order_types(types))
