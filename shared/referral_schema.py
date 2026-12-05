"""Referral JSON contract (AGENTS.md) and its validation. Standard library
only, so the mock dashboard can use it without third-party packages.

    {"ref": "GSH-0042", "need": "protection", "urgency": "immediate",
     "safe_contact": {"method": "telegram_message", "window": "10:00-12:00"},
     "abuse_summary": {"threat": 3, "doxxing": 1, "severity": "high"},
     "evidence_shared": false, "consent": {"referral": true, "evidence": false},
     "created_at": "2026-12-05T11:20:00+03:00",
     "contact": {"method": "phone", "value": "+251911000123"}}

"contact" is optional and the ONLY place for contact details she chose to
share: method "gasha" (no value: the caseworker writes through Gasha),
"username" (value "@name") or "phone" (value "+2519XXXXXXXX" / "+2517...").
No names, and no phone numbers or @usernames in any other field: the
contract has no field for them, unknown fields are rejected, and every other
string is checked for anything that looks like a phone number or @username.

NEEDS, URGENCIES and CONTACT_METHODS beyond the example values ("protection",
"immediate", "telegram_message") are our proposal: confirm them with the
partner dashboard team.
"""

from __future__ import annotations

import re
from datetime import datetime

from shared.contact import PHONE_E164_RE, USERNAME_RE, contains_pii

# Kept in step with engine.labels (not imported: the mock stays standalone).
GBV_TYPES = ("threat", "blackmail", "doxxing", "stalking_control", "sexual_harassment",
             "gendered_insult")
SEVERITIES = ("none", "low", "medium", "high")

NEEDS = ("protection", "legal", "counselling", "shelter", "medical", "other")
URGENCIES = ("immediate", "soon", "within_24h", "this_week")
# safe_contact.method: "telegram_message" (a message through Gasha or to her
# username) or "callback" (she asked for a phone call: contact.method "phone").
CONTACT_METHODS = ("telegram_message", "callback")
# contact.method: how she agreed to be reached (contact.value only for username/phone).
CONTACT_KINDS = ("gasha", "username", "phone")

FIELDS = ("ref", "need", "urgency", "safe_contact", "abuse_summary", "evidence_shared",
          "consent", "created_at", "contact")
OPTIONAL = ("contact",)
REF_RE = re.compile(r"^GSH-[A-Z0-9]{4,12}$")
WINDOW_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$")


def _exact_keys(obj, allowed: tuple[str, ...], name: str, errors: list[str],
                optional: tuple[str, ...] = ()) -> bool:
    if not isinstance(obj, dict):
        errors.append(f"{name}: must be an object")
        return False
    missing = [k for k in allowed if k not in obj and k not in optional]
    extra = [k for k in obj if k not in allowed]
    if missing:
        errors.append(f"{name}: missing {', '.join(missing)}")
    if extra:
        errors.append(f"{name}: unknown field(s) {', '.join(sorted(extra))}")
    return True


def validate(req) -> list[str]:
    """Problems with a referral request; [] when it matches the contract."""
    errors: list[str] = []
    if not _exact_keys(req, FIELDS, "request", errors, optional=OPTIONAL):
        return errors

    ref = req.get("ref")
    if "ref" in req and not (isinstance(ref, str) and REF_RE.match(ref)):
        errors.append('ref: must look like "GSH-7K2M9QXA"')
    if "need" in req and req["need"] not in NEEDS:
        errors.append(f"need: one of {', '.join(NEEDS)}")
    if "urgency" in req and req["urgency"] not in URGENCIES:
        errors.append(f"urgency: one of {', '.join(URGENCIES)}")

    contact = req.get("safe_contact")
    if "safe_contact" in req and _exact_keys(contact, ("method", "window"), "safe_contact", errors):
        if "method" in contact and contact["method"] not in CONTACT_METHODS:
            errors.append(f"safe_contact.method: one of {', '.join(CONTACT_METHODS)}")
        window = contact.get("window")
        if "window" in contact and not (isinstance(window, str) and WINDOW_RE.match(window)):
            errors.append('safe_contact.window: "HH:MM-HH:MM"')

    summary = req.get("abuse_summary")
    if "abuse_summary" in req and _exact_keys(summary, (*GBV_TYPES, "severity"), "abuse_summary",
                                              errors, optional=GBV_TYPES):
        if summary.get("severity") not in SEVERITIES:
            errors.append(f"abuse_summary.severity: one of {', '.join(SEVERITIES)}")
        for t in GBV_TYPES:
            n = summary.get(t, 0)
            if not (isinstance(n, int) and not isinstance(n, bool) and n >= 0):
                errors.append(f"abuse_summary.{t}: a count (whole number >= 0)")

    consent = req.get("consent")
    if "consent" in req and _exact_keys(consent, ("referral", "evidence"), "consent", errors):
        for k in ("referral", "evidence"):
            if k in consent and not isinstance(consent[k], bool):
                errors.append(f"consent.{k}: true or false")
        if consent.get("referral") is not True:
            errors.append("consent.referral: must be true (no referral without consent)")
    shared = req.get("evidence_shared")
    if "evidence_shared" in req and not isinstance(shared, bool):
        errors.append("evidence_shared: true or false")
    elif shared is True and not (isinstance(consent, dict) and consent.get("evidence") is True):
        errors.append("evidence_shared: true needs consent.evidence true")

    created = req.get("created_at")
    if "created_at" in req:
        try:
            ok = isinstance(created, str) and datetime.fromisoformat(created).tzinfo is not None
        except ValueError:
            ok = False
        if not ok:
            errors.append('created_at: ISO 8601 with a UTC offset, e.g. "2026-12-05T11:20:00+03:00"')

    if "contact" in req:
        _validate_contact(req["contact"], contact, errors)
    for path, value in _strings(req):
        if path != "contact.value" and contains_pii(value):
            errors.append(f"{path}: no phone numbers or usernames outside contact")
    return errors


def _validate_contact(c, safe_contact, errors: list[str]) -> None:
    if not isinstance(c, dict) or "method" not in c:
        errors.append("contact: an object with a method")
        return
    method = c["method"]
    extra = [k for k in c if k not in ("method", "value")]
    if extra:
        errors.append(f"contact: unknown field(s) {', '.join(sorted(extra))}")
    if method not in CONTACT_KINDS:
        errors.append(f"contact.method: one of {', '.join(CONTACT_KINDS)}")
        return
    value = c.get("value")
    if method == "gasha":
        if "value" in c:
            errors.append('contact.value: not allowed when method is "gasha"')
    elif method == "username":
        if not (isinstance(value, str) and USERNAME_RE.match(value)):
            errors.append('contact.value: a Telegram username like "@name"')
    elif not (isinstance(value, str) and PHONE_E164_RE.match(value)):
        errors.append('contact.value: an Ethiopian mobile number like "+251911000123"')
    expected = "callback" if method == "phone" else "telegram_message"
    if isinstance(safe_contact, dict) and safe_contact.get("method") not in (None, expected):
        errors.append(f'safe_contact.method: "{expected}" when contact.method is "{method}"')


def _strings(obj, path: str = ""):
    """(dotted path, value) for every string in `obj`, keys included."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else str(k)
            yield p + " (key)", str(k)
            yield from _strings(v, p)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _strings(v, f"{path}[{i}]")
    elif isinstance(obj, str):
        yield path, obj
