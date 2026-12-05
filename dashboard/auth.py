"""Caseworker accounts and sessions, in memory only.

- Accounts from DASHBOARD_USERS="name:password,name2:password" (.env); the
  passwords are hashed with scrypt at startup and the plain text dropped.
- Sessions: a random token in an HttpOnly, SameSite=Strict cookie; logged
  out after 30 minutes without a user action (the queue's auto-refresh does
  not count as one).
- CSRF: every session has a token that every form (and the page's fetch
  calls) must send back; the login form uses a pre-login cookie token.
- Login throttle: 5 failures in 5 minutes lock that name for 5 minutes.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass, field
from typing import Callable

IDLE_TIMEOUT = 30 * 60  # seconds
MAX_FAILURES, FAIL_WINDOW, LOCKOUT = 5, 5 * 60, 5 * 60
_SCRYPT = dict(n=2 ** 14, r=8, p=1, dklen=32)


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)


def parse_users(spec: str | None) -> dict[str, str]:
    """"name:password,name2:password" -> {name: password} (names stripped;
    a password may contain ':' but not ',')."""
    users = {}
    for part in (spec or "").split(","):
        name, sep, password = part.partition(":")
        name = name.strip()
        if sep and name and password:
            users[name] = password
    return users


class Users:
    def __init__(self, spec: str | None):
        self._hashes: dict[str, tuple[bytes, bytes]] = {}
        for name, password in parse_users(spec).items():
            salt = secrets.token_bytes(16)
            self._hashes[name] = (salt, _hash(password, salt))
        self._dummy_salt = secrets.token_bytes(16)

    def __len__(self) -> int:
        return len(self._hashes)

    def names(self) -> list[str]:
        return list(self._hashes)

    def verify(self, name: str, password: str) -> bool:
        salt, expected = self._hashes.get(name, (self._dummy_salt, b""))
        got = _hash(password or "", salt)  # same work for unknown names
        return bool(expected) and hmac.compare_digest(got, expected)


@dataclass
class Session:
    user: str
    csrf: str
    last_seen: float
    flash: list[tuple[str, str]] = field(default_factory=list)


class Sessions:
    def __init__(self, idle: float = IDLE_TIMEOUT, clock: Callable[[], float] = time.monotonic):
        self.idle, self.clock = idle, clock
        self._s: dict[str, Session] = {}

    def create(self, user: str) -> tuple[str, Session]:
        token = secrets.token_urlsafe(32)
        s = self._s[token] = Session(user, secrets.token_urlsafe(32), self.clock())
        return token, s

    def get(self, token: str | None, touch: bool = True) -> Session | None:
        """The live session for `token` (None if unknown or idle too long).
        touch=False: an automatic refresh, which does not keep it alive."""
        s = self._s.get(token or "")
        if s is None:
            return None
        now = self.clock()
        if now - s.last_seen >= self.idle:
            del self._s[token]
            return None
        if touch:
            s.last_seen = now
        return s

    def destroy(self, token: str | None) -> None:
        self._s.pop(token or "", None)

    def expire(self) -> None:
        now = self.clock()
        for t in [t for t, s in self._s.items() if now - s.last_seen >= self.idle]:
            del self._s[t]


def same(a: str | None, b: str | None) -> bool:
    return bool(a) and bool(b) and hmac.compare_digest(str(a), str(b))


class Throttle:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._fails: dict[str, list[float]] = {}
        self._locked: dict[str, float] = {}

    def locked(self, name: str) -> bool:
        until = self._locked.get(name.lower())
        if until is None:
            return False
        if self.clock() >= until:
            del self._locked[name.lower()]
            return False
        return True

    def fail(self, name: str) -> None:
        key, now = name.lower(), self.clock()
        fails = [t for t in self._fails.get(key, []) if now - t < FAIL_WINDOW] + [now]
        self._fails[key] = fails
        if len(fails) >= MAX_FAILURES:
            self._locked[key] = now + LOCKOUT
            self._fails[key] = []

    def ok(self, name: str) -> None:
        self._fails.pop(name.lower(), None)
