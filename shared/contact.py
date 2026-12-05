"""Contact details she chose to share with a caseworker: validation, masking
and a PII check. Standard library only (used by the referral schema, Gasha
and the dashboard).

Ethiopian mobile numbers: 09/07 + 8 digits (local), or +2519 / +2517 + 8
digits (also without "+", and with spaces or dashes). Stored as +2519XXXXXXXX.
Masked for display: 09••••••67. Usernames: @ + 5–32 letters, digits or _,
masked as @ha•••.
"""

from __future__ import annotations

import re

DOT = "•"
_SEPARATORS = re.compile(r"[\s\-().]")
_LOCAL = re.compile(r"^0([79]\d{8})$")
_INTL = re.compile(r"^\+?251([79]\d{8})$")
USERNAME_RE = re.compile(r"^@[A-Za-z][A-Za-z0-9_]{4,31}$")
PHONE_E164_RE = re.compile(r"^\+251[79]\d{8}$")

# Anything that looks like a phone number (9+ digits, maybe with separators)
# or a Telegram @username, inside free text.
_PHONE_IN_TEXT = re.compile(r"(?<![\w])\+?\d(?:[\s\-.]?\d){8,}(?![\w])")
_HANDLE_IN_TEXT = re.compile(r"(?<![\w@])@[A-Za-z][A-Za-z0-9_]{4,31}\b")


def normalize_phone(raw: str | None) -> str | None:
    """+2519XXXXXXXX for a valid Ethiopian mobile number, else None."""
    if not raw or not isinstance(raw, str):
        return None
    s = _SEPARATORS.sub("", raw.strip())
    m = _LOCAL.match(s) or _INTL.match(s)
    return f"+251{m.group(1)}" if m else None


def normalize_username(raw: str | None) -> str | None:
    """@name for a valid Telegram username (with or without @), else None."""
    if not raw or not isinstance(raw, str):
        return None
    name = raw.strip()
    name = name if name.startswith("@") else "@" + name
    return name if USERNAME_RE.match(name) else None


def mask_phone(phone: str) -> str:
    """+251912345667 -> 09••••••67 (local form, first 2 and last 2 digits)."""
    norm = normalize_phone(phone)
    if norm is None:
        return DOT * 6
    local = "0" + norm[4:]
    return local[:2] + DOT * (len(local) - 4) + local[-2:]


def mask_username(username: str) -> str:
    """@hanna_t -> @ha•••"""
    name = username.lstrip("@")
    return "@" + name[:2] + DOT * 3


def mask(method: str, value: str | None) -> str:
    if method == "phone" and value:
        return mask_phone(value)
    if method == "username" and value:
        return mask_username(value)
    return ""


def contains_pii(text: str) -> bool:
    """True if `text` holds something like a phone number or an @username."""
    if not isinstance(text, str):
        return False
    return bool(_PHONE_IN_TEXT.search(text) or _HANDLE_IN_TEXT.search(text))
