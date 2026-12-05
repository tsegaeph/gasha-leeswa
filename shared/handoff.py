"""One-time in-memory handoff codes Zebegna -> Gasha (7-day expiry).

An admin presses "💜 Help the targeted woman" in a Zebegna alert; Zebegna creates a code that
points to the evidence record of that message and gives the admin the link
https://t.me/QIMEMBot?start=<code> to forward to the targeted woman. Gasha
redeems the code with /start <code>. Codes are random, single use, expire
after 7 days, and live only in memory: a restart wipes them.

Each code also carries a small `item` made by Zebegna from the evidence
record: the classify() result, the SHA-256 of the text and the time sent,
never the text itself. Gasha loads it into her session as one item.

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
class Entry:
    evidence_id: str
    created: float
    item: dict | None = None  # {"result", "sha256", "time"}: never the text


def handoff_item(record: dict) -> dict:
    """What Gasha may know about a Zebegna evidence record: the classify()
    result (without highlights, which point into the text), the SHA-256 of
    the text and the time it was sent. Never the text, sender or group."""
    result = {k: v for k, v in (record.get("result") or {}).items() if k != "highlights"}
    return {"result": result, "sha256": record.get("sha256"), "time": record.get("time")}


class HandoffStore:
    """code -> evidence id; single use, with expiry."""

    def __init__(self, ttl: float = HANDOFF_TTL, clock: Callable[[], float] = time.time):
        self.ttl = ttl
        self.clock = clock
        self._codes: dict[str, Entry] = {}

    def __len__(self) -> int:
        return len(self._codes)

    def create(self, evidence_id: str, item: dict | None = None) -> str:
        """Return a new random one-time code pointing to `evidence_id`
        (with `item`, see handoff_item)."""
        code = secrets.token_urlsafe(CODE_BYTES)
        while code in self._codes:  # practically never
            code = secrets.token_urlsafe(CODE_BYTES)
        self._codes[code] = Entry(evidence_id, self.clock(), item)
        return code

    def _expired(self, e: Entry, now: float) -> bool:
        return now - e.created >= self.ttl

    def redeem_entry(self, code: str | None) -> Entry | None:
        """Use the code: return its entry and forget the code. None if the
        code is unknown, already used or expired."""
        if not code:
            return None
        e = self._codes.pop(code, None)
        if e is None or self._expired(e, self.clock()):
            return None
        return e

    def redeem(self, code: str | None) -> str | None:
        """Use the code: return its evidence id (see redeem_entry)."""
        e = self.redeem_entry(code)
        return e.evidence_id if e else None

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
