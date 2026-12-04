"""One-time in-memory handoff codes Zebegna -> Gasha (7-day expiry).

An admin presses "Send support" in a Zebegna alert; Zebegna creates a code that
points to the evidence record of that message and gives the admin the link
https://t.me/QIMEMBot?start=<code> to forward to the targeted woman. Gasha
redeems the code (Dec 5 work). Codes are random, single use, expire after
7 days, and live only in memory: a restart wipes them.

Both bots run in one process (`python -m run_all`) so they share the same
`default_store()` object.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from typing import Callable

HANDOFF_TTL = 7 * 24 * 3600  # seconds
GASHA_BOT = "QIMEMBot"
CODE_BYTES = 18  # -> 24 URL-safe characters (Telegram start parameters: A-Z a-z 0-9 _ -, max 64)


@dataclass
class _Entry:
    evidence_id: str
    created: float


class HandoffStore:
    """code -> evidence id; single use, with expiry."""

    def __init__(self, ttl: float = HANDOFF_TTL, clock: Callable[[], float] = time.time):
        self.ttl = ttl
        self.clock = clock
        self._codes: dict[str, _Entry] = {}

    def __len__(self) -> int:
        return len(self._codes)

    def create(self, evidence_id: str) -> str:
        """Return a new random one-time code pointing to `evidence_id`."""
        code = secrets.token_urlsafe(CODE_BYTES)
        while code in self._codes:  # practically never
            code = secrets.token_urlsafe(CODE_BYTES)
        self._codes[code] = _Entry(evidence_id, self.clock())
        return code

    def _expired(self, e: _Entry, now: float) -> bool:
        return now - e.created >= self.ttl

    def redeem(self, code: str | None) -> str | None:
        """Use the code: return its evidence id and forget the code. None if the
        code is unknown, already used or expired."""
        if not code:
            return None
        e = self._codes.pop(code, None)
        if e is None or self._expired(e, self.clock()):
            return None
        return e.evidence_id

    def expire(self) -> list[str]:
        """Forget every expired code; return the dropped codes."""
        now = self.clock()
        gone = [c for c, e in self._codes.items() if self._expired(e, now)]
        for c in gone:
            del self._codes[c]
        return gone


def link(code: str, bot: str = GASHA_BOT) -> str:
    """Deep link that opens Gasha with the code as its /start parameter."""
    return f"https://t.me/{bot}?start={code}"


_DEFAULT = HandoffStore()


def default_store() -> HandoffStore:
    """The process-wide store shared by Gasha and Zebegna."""
    return _DEFAULT
