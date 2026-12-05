"""In-memory sessions for Gasha. Nothing here is ever written to disk.

A session holds: whether the secret menu is open, the ids of every message
in the chat (hers and the bot's, so /clear can delete them), the engine
results of forwarded messages waiting to be summarised, and the session's
evidence (received time, text, result) so she can ask for an evidence PDF
or a referral. The text stays in memory only, is never logged or written to
disk, and is dropped on /clear or after 30 minutes of silence. A message
saved by Zebegna (handoff link) has no text, only its fingerprint.
The support check-in answers live here too, until sent or declined.

Her language choice ("am" / "en") is kept apart from the session, in memory
only, so it survives /clear and the 30-minute expiry (it is only the recipe
bot's language and reveals nothing); a restart forgets it.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Callable

from gasha.report import ReportItem

SESSION_TIMEOUT = 30 * 60  # seconds of inactivity before a session is wiped
BATCH_WAIT = 4.0  # seconds without a new forward before the summary


@dataclass
class Session:
    chat_id: int
    last_active: float
    unlocked: bool = False
    intro_seen: bool = False
    message_ids: list[int] = field(default_factory=list)
    pending: list[dict] = field(default_factory=list)  # classify() results only
    ack_sent: bool = False
    timer: asyncio.Task | None = field(default=None, repr=False)
    evidence: list[ReportItem] = field(default_factory=list, repr=False)  # memory only
    checkin: object | None = None  # gasha.support.Checkin while she answers
    handoff_waiting: list[dict] = field(default_factory=list)  # results to show after the intro

    def track(self, message_id: int | None) -> None:
        """Remember a message id (hers or the bot's) for deletion on /clear."""
        if message_id is not None and message_id not in self.message_ids:
            self.message_ids.append(message_id)

    def add_result(self, result: dict, item: ReportItem | None = None) -> None:
        """Queue a result for the summary; keep `item` as session evidence."""
        self.pending.append(result)
        if item is not None:
            self.evidence.append(item)

    def results(self) -> list[dict]:
        """classify() results of all the session's evidence."""
        return [i.result for i in self.evidence]

    def take_pending(self) -> list[dict]:
        """Return and forget the results waiting to be summarised."""
        results, self.pending = self.pending, []
        self.ack_sent = False
        return results

    def cancel_timer(self) -> None:
        if self.timer is not None and not self.timer.done():
            self.timer.cancel()
        self.timer = None

    def wipe(self) -> None:
        """Forget everything (the object is dropped from the store too)."""
        self.cancel_timer()
        self.pending.clear()
        self.evidence.clear()
        self.handoff_waiting.clear()
        self.checkin = None
        self.message_ids.clear()
        self.unlocked = False
        self.intro_seen = False
        self.ack_sent = False


class SessionStore:
    """chat_id -> Session, with inactivity expiry."""

    def __init__(self, timeout: float = SESSION_TIMEOUT,
                 clock: Callable[[], float] = time.monotonic):
        self.timeout = timeout
        self.clock = clock
        self._sessions: dict[int, Session] = {}
        self._langs: dict[int, str] = {}  # chat id -> chosen language (memory only)

    def lang_of(self, chat_id: int) -> str | None:
        """Her chosen language, or None if she has not chosen yet."""
        return self._langs.get(chat_id)

    def set_lang(self, chat_id: int, lang: str) -> None:
        self._langs[chat_id] = lang

    def __len__(self) -> int:
        return len(self._sessions)

    def __contains__(self, chat_id: int) -> bool:
        return chat_id in self._sessions

    def _expired(self, s: Session, now: float) -> bool:
        return now - s.last_active >= self.timeout

    def get(self, chat_id: int) -> Session:
        """Return the live session for `chat_id` (a fresh one if missing or
        expired) and mark it active now."""
        now = self.clock()
        s = self._sessions.get(chat_id)
        if s is not None and self._expired(s, now):
            self.wipe(chat_id)
            s = None
        if s is None:
            s = self._sessions[chat_id] = Session(chat_id=chat_id, last_active=now)
        s.last_active = now
        return s

    def peek(self, chat_id: int) -> Session | None:
        """Return the live session without touching it (None if missing/expired)."""
        s = self._sessions.get(chat_id)
        if s is None or self._expired(s, self.clock()):
            return None
        return s

    def wipe(self, chat_id: int) -> None:
        s = self._sessions.pop(chat_id, None)
        if s is not None:
            s.wipe()

    def expire(self) -> list[int]:
        """Wipe every inactive session; return their chat ids."""
        now = self.clock()
        gone = [cid for cid, s in self._sessions.items() if self._expired(s, now)]
        for cid in gone:
            self.wipe(cid)
        return gone
