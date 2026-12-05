"""Encrypted in-memory evidence for flagged group messages.

Only messages that triggered an alert are kept. Each record (text, sender id
and username, group, time, SHA-256 of the text, classify() result, the
character spans of the trigger words) is
encrypted with Fernet (key FERNET_KEY from .env; if it is missing, a key is
generated in memory and a warning is logged). Records expire after 7 days and
nothing is ever written to disk, so a restart wipes them.

In clear the store keeps only what the alert buttons need: the group id, the
message id, when the record was made and its review status.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from cryptography.fernet import Fernet, InvalidToken

log = logging.getLogger("zebegna")

EVIDENCE_TTL = 7 * 24 * 3600  # seconds

# Review status (remove first). AUTO_REMOVED: deleted by Zebegna, waiting for
# an admin (Restore / Keep removed). PENDING: Zebegna could NOT delete it (no
# Delete Messages right, too old, error); still in the group. REMOVED: removal
# confirmed with Keep removed or a ban. RESTORED: re-posted in the group by the bot.
PENDING, REMOVED = "pending", "removed"
AUTO_REMOVED, RESTORED = "auto_removed", "restored"


def load_key(value: str | None) -> bytes:
    """Return a valid Fernet key from `value` (FERNET_KEY), or generate one in
    memory with a warning when it is missing or invalid."""
    value = (value or "").strip()
    if value and not value.startswith("replace-with"):
        try:
            Fernet(value.encode())
            return value.encode()
        except (ValueError, TypeError):
            log.warning("FERNET_KEY is not a valid Fernet key; using a temporary in-memory key")
    else:
        log.warning("FERNET_KEY is not set; using a temporary in-memory key "
                    "(evidence is lost on restart anyway)")
    return Fernet.generate_key()


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class Meta:
    chat_id: int
    message_id: int
    created: float
    status: str = PENDING
    reviewed_by: int | None = None


class EvidenceStore:
    """evidence id -> encrypted record (+ minimal clear metadata)."""

    def __init__(self, key: bytes | None = None, ttl: float = EVIDENCE_TTL,
                 clock: Callable[[], float] = time.time):
        self._fernet = Fernet(key or Fernet.generate_key())
        self.ttl = ttl
        self.clock = clock
        self._tokens: dict[str, bytes] = {}
        self._meta: dict[str, Meta] = {}
        self._index: dict[tuple[int, int], str] = {}  # (chat_id, message_id) -> id

    def __len__(self) -> int:
        self.expire()
        return len(self._tokens)

    def add(self, *, text: str, sender_id: int | None, sender_username: str | None,
            chat_id: int, chat_title: str | None, message_id: int,
            sent_at: datetime | None, result: dict, media: bool = False,
            highlights=None, sender_first_name: str | None = None) -> str:
        """Encrypt and keep one flagged message; return its evidence id."""
        eid = secrets.token_urlsafe(9)
        while eid in self._tokens:
            eid = secrets.token_urlsafe(9)
        record = {
            "text": text,
            "sha256": sha256(text),
            # first_name: for the ⛔ Ban announcement when there is no @username
            "sender": {"id": sender_id, "username": sender_username, "first_name": sender_first_name},
            "group": {"id": chat_id, "title": chat_title},
            "message_id": message_id,
            "time": sent_at.isoformat() if sent_at else None,
            "result": result,
            "media": media,  # the text was a caption (the photo/file is not kept)
            "highlights": [list(x) for x in highlights or ()],  # trigger-word spans
        }
        self._tokens[eid] = self._fernet.encrypt(json.dumps(record, ensure_ascii=False).encode("utf-8"))
        self._meta[eid] = Meta(chat_id, message_id, self.clock())
        self._index[(chat_id, message_id)] = eid
        return eid

    def _live(self, eid: str) -> Meta | None:
        m = self._meta.get(eid)
        if m is None:
            return None
        if self.clock() - m.created >= self.ttl:
            self.delete(eid)
            return None
        return m

    def meta(self, eid: str) -> Meta | None:
        return self._live(eid)

    def get(self, eid: str) -> dict | None:
        """Decrypt and return the record (None if unknown or expired)."""
        if self._live(eid) is None:
            return None
        try:
            return json.loads(self._fernet.decrypt(self._tokens[eid]))
        except InvalidToken:
            log.error("evidence record could not be decrypted")
            return None

    def find(self, chat_id: int, message_id: int) -> str | None:
        """Evidence id already kept for this group message, if any."""
        eid = self._index.get((chat_id, message_id))
        return eid if eid and self._live(eid) else None

    def set_status(self, eid: str, status: str, by: int | None = None) -> None:
        m = self._live(eid)
        if m is not None:
            m.status, m.reviewed_by = status, by

    def ciphertext(self, eid: str) -> bytes | None:
        return self._tokens.get(eid)

    def delete(self, eid: str) -> None:
        m = self._meta.pop(eid, None)
        self._tokens.pop(eid, None)
        if m is not None:
            self._index.pop((m.chat_id, m.message_id), None)

    def expire(self) -> list[str]:
        now = self.clock()
        gone = [e for e, m in self._meta.items() if now - m.created >= self.ttl]
        for e in gone:
            self.delete(e)
        return gone
