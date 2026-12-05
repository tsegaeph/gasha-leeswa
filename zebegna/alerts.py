"""Private admin alerts: text and buttons (HTML, parse_mode="HTML").

Buttons: a row of decisions that depends on the review status, then a row
for the sender, then help:
  pending (left in the group):      [🗑 Remove] [✅ Keep]
  auto_removed (serious, removed):  [↩️ Restore] [✅ Keep removed]
  kept:                             [🗑 Remove]
  removed:                          [↩️ Restore]
  restored:                         (none)
  then [⛔ Ban] [⚠️ Warn] [🔇 Mute 24 h] (only [🔓 Unban] once the sender is
  banned; no ⚠️ Warn once warned for this message or after a restore)
  then [💜 Help the targeted woman] [🚩 Report guidance]
⛔ Ban asks first, in a new message: [📢 Ban and announce] [🔕 Ban silently]
[✖️ Cancel].

While nobody has decided, an alert shows the message text (trigger words in
bold), the GBV types, severity, confidence, the engine's explanation and a
link (or that it was removed). There is no time limit: the text stays until
an admin decides (or the bot restarts: everything is in memory). Then every
admin's copy is edited so the text disappears. Every admin action is
recorded in every copy: "🗑 Removed by @admin · 14:52" (Ethiopia time).
"""

from __future__ import annotations

import html
from typing import NamedTuple

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from engine.labels import GBV_TYPES
from shared.content import text
from zebegna.evidence import AUTO_REMOVED, KEPT, PENDING, REMOVED, RESTORED
from zebegna.moderation import possible_concern

# Callback data: "zb:<action>:<evidence id>" (well under Telegram's 64 bytes).
PREFIX = "zb"
REMOVE, KEEP, SUPPORT, RESTORE, KEEP_REMOVED = "rm", "keep", "sup", "rs", "kr"
BAN, UNBAN = "ban", "unban"
REPORT = "rep"  # 🚩 Report guidance (bots cannot report accounts: steps for the admin)
WARN, MUTE = "warn", "mute"  # ⚠️ Warn (strike in the group), 🔇 Mute 24 h
BAN_ANNOUNCE, BAN_SILENT, BAN_CANCEL = "bana", "bans", "banc"  # the ⛔ Ban confirmation
CONFIRM = (BAN_ANNOUNCE, BAN_SILENT, BAN_CANCEL)  # pressed on the confirmation message
LEVEL, TOGGLE = "lvl", "tog"  # /settings buttons
ACTIONS = (REMOVE, KEEP, SUPPORT, RESTORE, KEEP_REMOVED, BAN, UNBAN, REPORT, WARN, MUTE, *CONFIRM)
STATUS_ACTIONS = {  # decisions offered for each review status
    PENDING: (REMOVE, KEEP),
    AUTO_REMOVED: (RESTORE, KEEP_REMOVED),
    KEPT: (REMOVE,),
    REMOVED: (RESTORE,),
    RESTORED: (),
}
UNDECIDED = (PENDING, AUTO_REMOVED)  # no admin decision yet: the text may be shown
_BUTTON = {REMOVE: "remove", KEEP: "keep", SUPPORT: "support", RESTORE: "restore",
           KEEP_REMOVED: "keep_removed", BAN: "ban", UNBAN: "unban", REPORT: "report",
           WARN: "warn", MUTE: "mute"}
# Admin actions recorded in the alert: content keys zebegna.event.<key>.
EVENTS = ("removed", "kept", "kept_removed", "restored", "gone", "support",
          "banned_announced", "banned_silent", "unbanned", "report_guide",
          "warned", "muted", "auto_muted")
TOGGLES = ("auto", "note", "mute")  # auto-remove; neutral line after a removal; auto-mute at 3 strikes
BATCH_MAX = 14  # items per batch message (up to 7 buttons each, Telegram allows 100)
TEXT_MAX_CHARS = 3000  # message text shown at most in one alert (Telegram allows 4096)
BATCH_TEXT_CHARS = 2400  # shared by all the items of one batch message


def t(key: str, lang: str, **fmt) -> str:
    return text(f"zebegna.{key}", lang, **fmt)


def h(key: str, lang: str, **fmt) -> str:
    """Content text, HTML-escaped (placeholders included)."""
    return html.escape(t(key, lang, **fmt))


def group_text(key: str, **fmt) -> str:
    """Text posted in a group: Amharic, then English."""
    return t(key, "am", **fmt) + "\n\n" + t(key, "en", **fmt)


def admin_lang(language_code: str | None) -> str:
    return "am" if (language_code or "").lower().startswith("am") else "en"


def type_names(result: dict, lang: str) -> str:
    types = [x for x in result.get("gbv_types") or [] if x in GBV_TYPES] or ["other"]
    return ", ".join(text(f"types.{x}.name", lang) for x in types)


def bold_spans(body: str, spans) -> str:
    """HTML for Telegram: `body` escaped, with the (start, end) character
    spans in bold. Overlapping spans, and spans only whitespace apart, are
    merged ("<b>I will kill you</b>")."""
    merged: list[list[int]] = []
    for start, end in sorted((max(0, a), min(len(body), b)) for a, b in spans or ()):
        if start >= end:
            continue
        if merged and (start <= merged[-1][1] or not body[merged[-1][1]:start].strip()):
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    out, pos = [], 0
    for start, end in merged:
        out += [html.escape(body[pos:start]), "<b>", html.escape(body[start:end]), "</b>"]
        pos = end
    out.append(html.escape(body[pos:]))
    return "".join(out)


def quote(body: str, spans, lang: str, limit: int = TEXT_MAX_CHARS) -> str:
    """The flagged text as an HTML block quote, trigger words in bold,
    shortened to `limit` characters."""
    shown = bold_spans(body[:limit], spans)
    if len(body) > limit:
        shown += h("alert.cut", lang)
    return f"<blockquote>{shown}</blockquote>"


def event_lines(events, lang: str) -> list[str]:
    """events: (key, admin name, "HH:MM"[, extra placeholders]) ->
    "🗑 Removed by @admin · 14:52" (HTML-escaped)."""
    return [h(f"event.{key}", lang, name=name or "?", time=when, **(extra[0] if extra else {}))
            for key, name, when, *extra in events]


def summary_line(result: dict, lang: str) -> str:
    """"Threat · high" (HTML-escaped)."""
    return h("summary", lang, types=type_names(result, lang),
             severity=text(f"severity.{result['severity']}", lang))


def alert_text(result: dict, group: str | None, link: str | None, lang: str, *,
               body: str | None = None, spans=(), reported: bool = False,
               removed: bool = False, auto_problem: str | None = None, events=()) -> str:
    """An undecided alert (HTML). `body`: the message text to show (trigger
    words in `spans` in bold). `removed`: Zebegna deleted the message
    automatically. `auto_problem`: a serious case it could not delete
    ("no_right", "too_old", "failed")."""
    lines = [h("alert.header", lang, group=group or "?")]
    if removed:
        lines.append(h("alert.auto_removed", lang))
    elif auto_problem:
        lines.append(h(f"alert.auto_{auto_problem}", lang))
    if possible_concern(result):
        lines.append(h("alert.possible", lang))
    if reported:
        lines.append(h("alert.reported", lang))
    if body is not None:
        lines += ["", h("alert.text", lang), quote(body, spans, lang)]
    if removed:
        link_line = h("alert.removed_link", lang)
    else:
        link_line = h("alert.link", lang, link=link) if link else h("alert.no_link", lang)
    lines += [
        "",
        h("alert.types", lang, types=type_names(result, lang)),
        h("alert.severity", lang, severity=text(f"severity.{result['severity']}", lang)),
        h("alert.confidence", lang, confidence=t(f"confidence.{result['confidence']}", lang)),
        h("alert.why", lang, explain=(result.get("explanation") or {}).get(lang, "")),
        link_line,
    ]
    if events:
        lines += ["", *event_lines(events, lang)]
    if body is not None:
        lines += ["", h("alert.privacy", lang)]
    return "\n".join(lines)


def decided_text(result: dict, group: str | None, events, lang: str) -> str:
    """An alert after a decision: no text, only the group, "Threat · high"
    and who did what and when."""
    return "\n".join([h("alert.header", lang, group=group or "?"), summary_line(result, lang),
                      *event_lines(events, lang)])


def callback(action: str, eid: str) -> str:
    return f"{PREFIX}:{action}:{eid}"


def parse_callback(data: str | None) -> tuple[str, str] | None:
    """(action, argument) from callback data, or None if it is not ours."""
    parts = (data or "").split(":", 2)
    if len(parts) != 3 or parts[0] != PREFIX or not parts[2]:
        return None
    if parts[1] not in (*ACTIONS, LEVEL, TOGGLE):
        return None
    return parts[1], parts[2]


def action_rows(status: str, banned: bool = False, warned: bool = False) -> list[tuple[str, ...]]:
    """The alert's buttons, row by row: decisions, the sender, help."""
    if banned:
        sender = (UNBAN,)
    else:
        can_warn = not warned and status != RESTORED  # "a message from you was removed" must be true
        sender = (BAN, WARN, MUTE) if can_warn else (BAN, MUTE)
    rows = [STATUS_ACTIONS.get(status, ()), sender, (SUPPORT, REPORT)]
    return [row for row in rows if row]


def _actions(status: str, banned: bool = False, warned: bool = False) -> tuple[str, ...]:
    return tuple(a for row in action_rows(status, banned, warned) for a in row)


def _button(action: str, eid: str, lang: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(t(f"alert.{_BUTTON[action]}_button", lang),
                                callback_data=callback(action, eid))


def alert_keyboard(eid: str, lang: str, status: str = PENDING, banned: bool = False,
                   warned: bool = False) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[_button(a, eid, lang) for a in row]
                                 for row in action_rows(status, banned, warned)])


def ban_confirm_keyboard(eid: str, lang: str) -> InlineKeyboardMarkup:
    """[📢 Ban and announce] [🔕 Ban silently] / [✖️ Cancel]"""
    def b(action: str, key: str) -> InlineKeyboardButton:
        return InlineKeyboardButton(t(f"ban.{key}_button", lang), callback_data=callback(action, eid))
    return InlineKeyboardMarkup([[b(BAN_ANNOUNCE, "announce"), b(BAN_SILENT, "silent")],
                                 [b(BAN_CANCEL, "cancel")]])


class BatchItem(NamedTuple):
    result: dict
    link: str | None
    status: str
    body: str | None = None  # None: the text is hidden (an admin decided)
    spans: tuple = ()
    events: tuple = ()  # (key, admin name, "HH:MM"): who did what and when
    banned: bool = False  # the sender is banned from the group (shows 🔓 Unban)
    warned: bool = False  # ⚠️ Warn already used for this message


def batch_text(items: list[BatchItem], group: str | None, lang: str) -> str:
    """One message for several flagged messages, numbered from 1 (HTML)."""
    lines = [h("batch.header", lang, n=len(items), group=group or "?"), ""]
    limit = max(80, BATCH_TEXT_CHARS // max(1, len(items)))
    for i, it in enumerate(items, 1):
        if it.body is None:
            lines.append(f"{i}. " + "; ".join([summary_line(it.result, lang),
                                               *event_lines(it.events, lang)]))
            continue
        removed = it.status == AUTO_REMOVED
        lines.append(h("batch.line", lang, i=i, types=type_names(it.result, lang),
                       severity=text(f"severity.{it.result['severity']}", lang),
                       confidence=t(f"confidence.{it.result['confidence']}", lang),
                       possible=t("batch.possible", lang) if possible_concern(it.result) else "")
                     + (h("batch.removed", lang) if removed else ""))
        lines.append(quote(it.body, it.spans, lang, limit))
        if it.link and not removed:
            lines.append(h("batch.link", lang, link=it.link))
        lines += ["   " + line for line in event_lines(it.events, lang)]
    if any(it.body is not None for it in items):
        lines += ["", h("alert.privacy", lang)]
    return "\n".join(lines)


def batch_keyboard(items, lang: str) -> InlineKeyboardMarkup:
    """items: (evidence id, status[, banned[, warned]]). One row per item, e.g.
    [🗑 1] [✅ 1] [⛔ 1] [💜 1] [🚩 1], or [↩️ 1] [✅ 1] ... for a message
    removed automatically."""
    def icon(a: str) -> str:
        return t(f"alert.{_BUTTON[a]}_button", lang).split()[0]

    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"{icon(a)} {i}", callback_data=callback(a, eid))
         for a in _actions(status, banned, warned)]
        for i, (eid, status, banned, warned) in enumerate(((*x, False, False)[:4] for x in items), 1)
    ])


def on_off(value: bool, lang: str) -> str:
    return t("on" if value else "off", lang)


def settings_text(level: str, auto: bool, note: bool, lang: str, mute: bool = False) -> str:
    return t("settings_prompt", lang, level=t(f"levels.{level}", lang),
             auto=on_off(auto, lang), note=on_off(note, lang), mute=on_off(mute, lang))


def settings_keyboard(levels: tuple[str, ...], level: str, auto: bool, note: bool,
                      lang: str, mute: bool = False) -> InlineKeyboardMarkup:
    """One row per alert level (the current one marked), then the three toggles."""
    rows = [[InlineKeyboardButton(("• " if lv == level else "") + t(f"levels.{lv}", lang),
                                  callback_data=callback(LEVEL, lv))] for lv in levels]
    rows.append([InlineKeyboardButton(t("toggle.auto", lang, state=on_off(auto, lang)),
                                      callback_data=callback(TOGGLE, "auto"))])
    rows.append([InlineKeyboardButton(t("toggle.note", lang, state=on_off(note, lang)),
                                      callback_data=callback(TOGGLE, "note"))])
    rows.append([InlineKeyboardButton(t("toggle.mute", lang, state=on_off(mute, lang)),
                                      callback_data=callback(TOGGLE, "mute"))])
    return InlineKeyboardMarkup(rows)
