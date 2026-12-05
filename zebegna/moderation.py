"""Zebegna decision logic (pure, no Telegram calls): whether to alert, whether
to remove a message automatically, the "possible concern" label, rate limiting,
the once-an-hour group notice, and why a message cannot be removed."""

from __future__ import annotations

import time
from collections import deque
from typing import Callable

from engine.labels import model_only

# Per-group alert level, set by admins with /settings.
LEVELS = ("all", "medium", "high")  # all | medium and high | high only
DEFAULT_LEVEL = "all"
DEFAULT_AUTO_REMOVE = True  # remove clear, serious cases at once (admins can restore)
DEFAULT_REMOVED_NOTE = False  # neutral "a message was removed" line in the group
DEFAULT_AUTO_MUTE = False  # mute for 24 h automatically at MAX_STRIKES (⚠️ Warn)
MAX_STRIKES = 3  # "Strike N of 3"; strikes are kept in memory per group + user
MUTE_SECONDS = 24 * 3600
_MIN_SEVERITY = {"all": ("low", "medium", "high"), "medium": ("medium", "high"), "high": ("high",)}

RATE_WINDOW = 60.0  # seconds
RATE_LIMIT = 5  # immediate alerts per group per window; more are batched
NOTICE_EVERY = 3600.0  # seconds between neutral "flagged for review" lines in a group
DELETE_LIMIT = 48 * 3600  # Telegram: bots can delete group messages < 48 h old


def possible_concern(result: dict) -> bool:
    """Low confidence or flagged only by a model: "possible concern, please review"."""
    return result.get("confidence") == "low" or model_only(result)


def should_alert(result: dict, level: str = DEFAULT_LEVEL, forced: bool = False) -> bool:
    """Alert admins for an abusive result at or above the group's level.
    `forced` (/report): any abusive result, even below the level."""
    if not result.get("is_abusive"):
        return False
    if forced:
        return True
    return result.get("severity") in _MIN_SEVERITY.get(level, _MIN_SEVERITY[DEFAULT_LEVEL])


def should_auto_remove(result: dict) -> bool:
    """Clear, serious case: severity high (threat, blackmail, doxxing, or
    stalking/control with a threat) and confidence medium or high. Never a
    model-only flag or a low-confidence (subtle-only) match: those go to admin
    review and stay in the group."""
    return (bool(result.get("is_abusive")) and result.get("severity") == "high"
            and result.get("confidence") in ("medium", "high") and not model_only(result))


def message_link(chat_id: int, username: str | None, message_id: int) -> str | None:
    """t.me link to a group message. Public groups: t.me/<username>/<id>;
    private supergroups: t.me/c/<id without -100>/<id>; basic groups: None."""
    if username:
        return f"https://t.me/{username}/{message_id}"
    s = str(chat_id)
    if s.startswith("-100"):
        return f"https://t.me/c/{s[4:]}/{message_id}"
    return None


def remove_problem(bot_can_delete: bool | None, age_seconds: float | None) -> str | None:
    """Why the bot cannot delete a message: "no_right", "too_old" or None."""
    if bot_can_delete is False:
        return "no_right"
    if age_seconds is not None and age_seconds >= DELETE_LIMIT:
        return "too_old"
    return None


class AlertLimiter:
    """At most RATE_LIMIT immediate alerts per group per RATE_WINDOW seconds;
    beyond that, alerts are batched. Keeps only timestamps."""

    NOW, BATCH = "now", "batch"

    def __init__(self, limit: int = RATE_LIMIT, window: float = RATE_WINDOW,
                 clock: Callable[[], float] = time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self._sent: dict[int, deque[float]] = {}

    def submit(self, chat_id: int) -> str:
        now = self.clock()
        q = self._sent.setdefault(chat_id, deque())
        while q and now - q[0] >= self.window:
            q.popleft()
        if len(q) >= self.limit:
            return self.BATCH
        q.append(now)
        return self.NOW


class Cooldown:
    """allow(chat_id) is True at most once per `every` seconds per group."""

    def __init__(self, every: float = NOTICE_EVERY, clock: Callable[[], float] = time.monotonic):
        self.every, self.clock = every, clock
        self._last: dict[int, float] = {}

    def allow(self, chat_id: int) -> bool:
        now = self.clock()
        last = self._last.get(chat_id)
        if last is not None and now - last < self.every:
            return False
        self._last[chat_id] = now
        return True
