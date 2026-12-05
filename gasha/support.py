"""Gasha's actions after a summary: evidence report, support check-in,
consented referral, and the way back for a caseworker's reply.

Pure parts only (state, keyboards, texts, the ref -> chat map); the Telegram
and HTTP calls are in gasha/main.py.

Check-in (one tap each; "✖️ Stop" at every step sends nothing):
  danger (yes -> police 991 first) -> need -> contact method -> time window
  -> consent 1 (referral) -> consent 2 (evidence report; asked only when
  the session has evidence) -> send.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from shared.content import text

# ---------- callback data ----------
ACT_REPORT, ACT_SUPPORT, ACT_CLEAR = "act:report", "act:support", "act:clear"
EV_TEXT, EV_HASH, EV_NO = "ev:text", "ev:hash", "ev:no"
SUP = "sup:"  # sup:<step>:<answer>
STOP, RETRY = "sup:stop", "sup:retry"

# ---------- check-in ----------
DANGER, NEED, METHOD, WINDOW, CONSENT_REF, CONSENT_EV, SENDING, FAILED = (
    "danger", "need", "method", "window", "c1", "c2", "sending", "failed")
NEEDS = ("protection", "medical", "counselling", "legal")
METHODS = ("telegram_message", "callback")
WINDOWS = {"morning": "08:00-12:00", "afternoon": "12:00-17:00", "evening": "17:00-20:00"}
YES, NO = "yes", "no"


@dataclass
class Checkin:
    step: str = DANGER
    danger: bool | None = None
    need: str | None = None
    method: str | None = None
    window: str | None = None  # key of WINDOWS
    share_evidence: bool = False
    request: dict | None = None  # built referral, kept until delivered

    @property
    def urgency(self) -> str:
        return "immediate" if self.danger else "soon"


# Outcomes of answer()
NEXT, DECLINED, SEND, STALE, DANGER_NOW = "next", "declined", "send", "stale", "danger_now"


def answer(c: Checkin, data: str, has_evidence: bool) -> str:
    """Apply one button press (callback data "sup:<step>:<value>") to `c`.
    Returns NEXT (ask c.step), DANGER_NOW (show police 991, then ask
    c.step), DECLINED, SEND or STALE (a button from an earlier step)."""
    if data == STOP:
        return DECLINED
    parts = data.split(":")
    if len(parts) != 3 or parts[1] != c.step:
        return STALE
    value = parts[2]
    if c.step == DANGER and value in (YES, NO):
        c.danger, c.step = value == YES, NEED
        return DANGER_NOW if c.danger else NEXT
    if c.step == NEED and value in NEEDS:
        c.need, c.step = value, METHOD
        return NEXT
    if c.step == METHOD and value in METHODS:
        c.method, c.step = value, WINDOW
        return NEXT
    if c.step == WINDOW and value in WINDOWS:
        c.window, c.step = value, CONSENT_REF
        return NEXT
    if c.step == CONSENT_REF and value in (YES, NO):
        if value == NO:
            return DECLINED
        if not has_evidence:
            c.step = SENDING
            return SEND
        c.step = CONSENT_EV
        return NEXT
    if c.step == CONSENT_EV and value in (YES, NO):
        c.share_evidence, c.step = value == YES, SENDING
        return SEND
    return STALE


def _button(label: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(label, callback_data=data)


def _stop_row(lang: str) -> list[InlineKeyboardButton]:
    return [_button(text("support.stop_button", lang), STOP)]


def question(c: Checkin, lang: str) -> tuple[str, InlineKeyboardMarkup]:
    """The text and buttons for the current step."""
    k = f"{SUP}{c.step}:"
    if c.step == DANGER:
        rows = [[_button(text("support.yes", lang), k + YES), _button(text("support.no", lang), k + NO)]]
        body = text("support.danger_q", lang)
    elif c.step == NEED:
        opts = [_button(text(f"support.need.{n}", lang), k + n) for n in NEEDS]
        rows, body = [opts[:2], opts[2:]], text("support.need_q", lang)
    elif c.step == METHOD:
        rows = [[_button(text(f"support.method.{m}", lang), k + m) for m in METHODS]]
        body = text("support.method_q", lang)
    elif c.step == WINDOW:
        rows = [[_button(text(f"support.window.{w}", lang), k + w)] for w in WINDOWS]
        body = text("support.window_q", lang)
    elif c.step == CONSENT_REF:
        rows = [[_button(text("support.yes_send", lang), k + YES)],
                [_button(text("support.no_send", lang), k + NO)]]
        return text("support.consent_referral", lang), InlineKeyboardMarkup(rows)
    elif c.step == CONSENT_EV:
        rows = [[_button(text("support.yes_share", lang), k + YES)],
                [_button(text("support.no_share", lang), k + NO)]]
        return text("support.consent_evidence", lang), InlineKeyboardMarkup(rows)
    else:
        raise ValueError(f"no question for step {c.step!r}")
    return body, InlineKeyboardMarkup(rows + [_stop_row(lang)])


def sent_text(c: Checkin, ref: str, lang: str) -> str:
    return text("support.sent", lang, ref=ref, how=text(f"support.how.{c.method}", lang),
                window=text(f"support.window.{c.window}", lang))


def actions_keyboard(lang: str) -> InlineKeyboardMarkup:
    """[📄 Evidence report] [🤝 Get support] [🧹 Clear], after every summary."""
    return InlineKeyboardMarkup([
        [_button(text("actions.report_button", lang), ACT_REPORT),
         _button(text("actions.support_button", lang), ACT_SUPPORT)],
        [_button(text("actions.clear_button", lang), ACT_CLEAR)],
    ])


def evidence_keyboard(lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [_button(text("evidence.with_text", lang), EV_TEXT)],
        [_button(text("evidence.hashes_only", lang), EV_HASH)],
        [_button(text("evidence.cancel", lang), EV_NO)],
    ])


def retry_keyboard(lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[_button(text("support.retry_button", lang), RETRY)],
                                 _stop_row(lang)])


# ---------- ref -> her chat, for a caseworker's reply ----------

REF_TTL = 7 * 24 * 3600  # seconds


@dataclass
class Route:
    chat_id: int
    lang: str
    created: float


class RefRoutes:
    """ref -> (chat id, language), in memory only, 7-day expiry; /clear
    removes her refs. Lets a caseworker reply through Gasha."""

    def __init__(self, ttl: float = REF_TTL, clock: Callable[[], float] = time.time):
        self.ttl, self.clock = ttl, clock
        self._routes: dict[str, Route] = {}

    def __len__(self) -> int:
        return len(self._routes)

    def add(self, ref: str, chat_id: int, lang: str) -> None:
        self._routes[ref] = Route(chat_id, lang, self.clock())

    def get(self, ref: str) -> Route | None:
        r = self._routes.get(ref)
        if r is not None and self.clock() - r.created >= self.ttl:
            del self._routes[ref]
            return None
        return r

    def remove_chat(self, chat_id: int) -> list[str]:
        gone = [ref for ref, r in self._routes.items() if r.chat_id == chat_id]
        for ref in gone:
            del self._routes[ref]
        return gone

    def expire(self) -> list[str]:
        now = self.clock()
        gone = [ref for ref, r in self._routes.items() if now - r.created >= self.ttl]
        for ref in gone:
            del self._routes[ref]
        return gone
