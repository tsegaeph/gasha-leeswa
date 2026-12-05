"""Gasha's actions after a summary: evidence report, support check-in,
consented referral, and the way back for a caseworker's reply.

Pure parts only (state, keyboards, texts, the ref -> chat map); the Telegram
and HTTP calls are in gasha/main.py.

Check-in (one tap each; "✖️ Stop" at every step sends nothing):
  danger (yes -> police 991 first) -> need -> how a caseworker may reach her:
    💬 through Gasha only (default; nothing about her is shared)
    👤 her Telegram @username (none: say so kindly, offer the other two)
    📞 a call: "is this phone safe?" (no -> recommend Gasha, she may insist)
       -> [📱 Share my number] (request_contact) or she types it; the message
       with the number is deleted at once (gasha/main.py)
  -> time window -> consent 1 (shows exactly what will be shared, the
  contact masked) -> consent 2 (evidence report; asked only when the session
  has evidence) -> send. Contact details go only in the referral's "contact"
  field: never in the PDF, never in logs.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from telegram import (InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton,
                      ReplyKeyboardMarkup)

from engine.labels import GBV_TYPES
from gasha.referral import abuse_summary
from shared.contact import mask, normalize_phone
from shared.content import text

# ---------- callback data ----------
ACT_REPORT, ACT_SUPPORT, ACT_CLEAR = "act:report", "act:support", "act:clear"
EV_TEXT, EV_HASH, EV_NO = "ev:text", "ev:hash", "ev:no"
SUP = "sup:"  # sup:<step>:<answer>
STOP, RETRY = "sup:stop", "sup:retry"

# ---------- check-in ----------
DANGER, NEED, METHOD, WINDOW, CONSENT_REF, CONSENT_EV, SENDING, FAILED = (
    "danger", "need", "method", "window", "c1", "c2", "sending", "failed")
PHONE_SAFE, PHONE_UNSAFE, PHONE = "psafe", "punsafe", "phone"
NEEDS = ("protection", "medical", "counselling", "legal")
GASHA, USERNAME, CALL = "gasha", "username", "phone"
METHODS = (GASHA, USERNAME, CALL)  # contact.method in the referral
WINDOWS = {"morning": "08:00-12:00", "afternoon": "12:00-17:00", "evening": "17:00-20:00"}
YES, NO = "yes", "no"


@dataclass
class Checkin:
    step: str = DANGER
    danger: bool | None = None
    need: str | None = None
    method: str | None = None  # GASHA / USERNAME / CALL
    contact_value: str | None = field(default=None, repr=False)  # @name / +2519...: memory only
    no_username: bool = False  # she chose 👤 but has no Telegram username
    window: str | None = None  # key of WINDOWS
    share_evidence: bool = False
    request: dict | None = field(default=None, repr=False)  # built referral, kept until delivered

    @property
    def urgency(self) -> str:
        return "immediate" if self.danger else "soon"

    @property
    def contact(self) -> dict:
        """The referral's "contact" field."""
        if self.method in (USERNAME, CALL) and self.contact_value:
            return {"method": self.method, "value": self.contact_value}
        return {"method": GASHA}


# Outcomes of answer()
NEXT, DECLINED, SEND, STALE, DANGER_NOW = "next", "declined", "send", "stale", "danger_now"
ASK_PHONE = "ask_phone"  # send the phone prompt with its reply keyboard (c.step == PHONE)


def answer(c: Checkin, data: str, has_evidence: bool, username: str | None = None) -> str:
    """Apply one button press (callback data "sup:<step>:<value>") to `c`.
    Returns NEXT (ask c.step), DANGER_NOW (show police 991, then ask
    c.step), ASK_PHONE, DECLINED, SEND or STALE (a button from an earlier
    step). `username`: her Telegram username (None if she has none)."""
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
        if value == USERNAME:
            if not username:
                c.no_username = True  # ask again with the other two options
                return NEXT
            c.method, c.contact_value, c.step = USERNAME, "@" + username.lstrip("@"), WINDOW
            return NEXT
        if value == CALL:
            c.step = PHONE_SAFE
            return NEXT
        c.method, c.contact_value, c.step = GASHA, None, WINDOW
        return NEXT
    if c.step in (PHONE_SAFE, PHONE_UNSAFE):
        if (c.step, value) in ((PHONE_SAFE, YES), (PHONE_UNSAFE, CALL)):
            c.step = PHONE
            return ASK_PHONE
        if c.step == PHONE_SAFE and value == NO:
            c.step = PHONE_UNSAFE  # recommend Gasha; she can still insist
            return NEXT
        if c.step == PHONE_UNSAFE and value == GASHA:
            c.method, c.contact_value, c.step = GASHA, None, WINDOW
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


# Outcomes of phone_input()
PHONE_OK, PHONE_INVALID, PHONE_INSTEAD_GASHA = "phone_ok", "phone_invalid", "phone_gasha"


def phone_input(c: Checkin, raw: str | None, lang: str) -> str:
    """Her answer at the PHONE step (typed, a shared contact's number, or a
    reply-keyboard button). Returns PHONE_OK (c.step is WINDOW),
    PHONE_INVALID, PHONE_INSTEAD_GASHA or DECLINED (✖️ Stop)."""
    raw = (raw or "").strip()
    if raw == text("support.stop_button", lang):
        return DECLINED
    if raw == text("support.phone_gasha_button", lang):
        c.method, c.contact_value, c.step = GASHA, None, WINDOW
        return PHONE_INSTEAD_GASHA
    phone = normalize_phone(raw)
    if phone is None:
        return PHONE_INVALID
    c.method, c.contact_value, c.step = CALL, phone, WINDOW
    return PHONE_OK


def phone_keyboard(lang: str) -> ReplyKeyboardMarkup:
    """[📱 Share my number] (Telegram asks her to confirm), [💬 Through Gasha
    instead], [✖️ Stop]."""
    return ReplyKeyboardMarkup(
        [[KeyboardButton(text("support.phone_share_button", lang), request_contact=True)],
         [KeyboardButton(text("support.phone_gasha_button", lang))],
         [KeyboardButton(text("support.stop_button", lang))]],
        resize_keyboard=True, one_time_keyboard=True, is_persistent=False)


def shared_contact_text(c: Checkin, lang: str) -> str:
    """How she will be reached, as shown in consent 1 (contact masked)."""
    shown = mask(c.method or GASHA, c.contact_value)
    return text(f"support.share.{c.method or GASHA}", lang, masked=shown)


def counts_text(results: list[dict], lang: str) -> str:
    summary = abuse_summary(results)
    counts = [f"{text(f'types.{t}.name', lang)} {summary[t]}" for t in GBV_TYPES if summary.get(t)]
    return text("support.share.counts", lang, counts=", ".join(counts) or text("support.share.no_counts", lang),
                severity=text(f"severity.{summary['severity']}", lang))


def consent_text(c: Checkin, results: list[dict], lang: str) -> str:
    """Consent 1: exactly what will be shared."""
    return text("support.consent_referral", lang,
                need=text(f"support.need.{c.need}", lang),
                urgency=text(f"support.urgency.{c.urgency}", lang),
                counts=counts_text(results, lang),
                contact=shared_contact_text(c, lang),
                window=text(f"support.window.{c.window}", lang))


def _button(label: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(label, callback_data=data)


def _stop_row(lang: str) -> list[InlineKeyboardButton]:
    return [_button(text("support.stop_button", lang), STOP)]


def question(c: Checkin, lang: str, results: list[dict] | None = None
             ) -> tuple[str, InlineKeyboardMarkup | ReplyKeyboardMarkup]:
    """The text and buttons for the current step (`results`: the session's
    classify() results, counted in consent 1)."""
    k = f"{SUP}{c.step}:"
    if c.step == DANGER:
        rows = [[_button(text("support.yes", lang), k + YES), _button(text("support.no", lang), k + NO)]]
        body = text("support.danger_q", lang)
    elif c.step == NEED:
        opts = [_button(text(f"support.need.{n}", lang), k + n) for n in NEEDS]
        rows, body = [opts[:2], opts[2:]], text("support.need_q", lang)
    elif c.step == METHOD and c.no_username:
        rows = [[_button(text(f"support.method.{m}", lang), k + m)] for m in (GASHA, CALL)]
        body = text("support.no_username", lang)
    elif c.step == METHOD:
        rows = [[_button(text(f"support.method.{m}", lang), k + m)] for m in METHODS]
        body = text("support.method_q", lang)
    elif c.step == PHONE_SAFE:
        rows = [[_button(text("support.phone_safe_yes", lang), k + YES)],
                [_button(text("support.phone_safe_no", lang), k + NO)]]
        body = text("support.phone_safe_q", lang)
    elif c.step == PHONE_UNSAFE:
        rows = [[_button(text("support.phone_unsafe_gasha", lang), k + GASHA)],
                [_button(text("support.phone_unsafe_call", lang), k + CALL)]]
        body = text("support.phone_unsafe", lang)
    elif c.step == PHONE:
        return text("support.phone_q", lang), phone_keyboard(lang)
    elif c.step == WINDOW:
        rows = [[_button(text(f"support.window.{w}", lang), k + w)] for w in WINDOWS]
        body = text("support.window_q", lang)
    elif c.step == CONSENT_REF:
        rows = [[_button(text("support.yes_send", lang), k + YES)],
                [_button(text("support.no_send", lang), k + NO)]]
        return consent_text(c, results or [], lang), InlineKeyboardMarkup(rows)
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
