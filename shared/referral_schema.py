"""Referral JSON contract (AGENTS.md) and its validation. Standard library
only, so the mock dashboard can use it without third-party packages.

    {"ref": "GSH-0042", "need": "protection", "urgency": "immediate",
     "safe_contact": {"method": "telegram_message", "window": "10:00-12:00"},
     "abuse_summary": {"threat": 3, "doxxing": 1, "severity": "high"},
     "evidence_shared": false, "consent": {"referral": true, "evidence": false},
     "created_at": "2026-12-05T11:20:00+03:00"}

No names, phone numbers or message text: the contract has no field for them,
and unknown fields are rejected.

NEEDS, URGENCIES and CONTACT_METHODS beyond the example values ("protection",
"immediate", "telegram_message") are our proposal: confirm them with the
partner dashboard team.
"""

from __future__ import annotations

import re
from datetime import datetime

# Kept in step with engine.labels (not imported: the mock stays standalone).
GBV_TYPES = ("threat", "blackmail", "doxxing", "stalking_control", "sexual_harassment",
             "gendered_insult")
SEVERITIES = ("none", "low", "medium", "high")

NEEDS = ("protection", "legal", "counselling", "shelter", "medical", "other")
URGENCIES = ("immediate", "soon", "within_24h", "this_week")
# "callback": the caseworker first writes through Gasha to arrange a call;
# her phone number is never part of the request.
CONTACT_METHODS = ("telegram_message", "callback")

FIELDS = ("ref", "need", "urgency", "safe_contact", "abuse_summary", "evidence_shared",
          "consent", "created_at")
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
    if not _exact_keys(req, FIELDS, "request", errors):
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
    return errors
