"""Private admin alerts: text and buttons (HTML, parse_mode="HTML").

Remove first: every alerted message has already been deleted from the
group (or the alert says, at the top, why it could not be). Buttons:
  row 1: the decisions for the review status, then ⛔ Ban
    auto_removed (removed, not reviewed): [↩️ Restore] [✅ Keep removed] [⛔ Ban]
    pending (could NOT be removed):       [↩️ Restore] [✅ Keep removed] [⛔ Ban]
                                          (Keep removed tries to remove it again)
    removed (kept removed, or banned):    [↩️ Restore] [⛔ Ban]
    restored:                             [⛔ Ban]
    ([🔓 Unban] instead of [⛔ Ban] once the sender is banned)
  row 2: [💜 Help the targeted woman] [🚩 Report guidance]
⛔ Ban asks first, in a new message: [📢 Ban and announce] [🔕 Ban silently]
[✖️ Cancel].

While nobody has decided, an alert shows the message text (trigger words in
bold), the GBV types, severity, confidence and the engine's explanation.
There is no time limit: the text stays until an admin decides (or the bot
restarts: everything is in memory). Then every admin's copy is edited so the
text disappears. Every admin action is recorded in every copy:
"✅ Kept removed by @admin · 14:52" (Ethiopia time).
"""

from __future__ import annotations

import html
from typing import NamedTuple

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from engine.labels import GBV_TYPES
from shared.content import text
from zebegna.evidence import AUTO_REMOVED, PENDING, REMOVED, RESTORED
from zebegna.moderation import possible_concern

# Callback data: "zb:<action>:<evidence id>" (well under Telegram's 64 bytes).
PREFIX = "zb"
SUPPORT, RESTORE, KEEP_REMOVED = "sup", "rs", "kr"
BAN, UNBAN = "ban", "unban"
REPORT = "rep"  # 🚩 Report guidance (bots cannot report accounts: steps for the admin)
BAN_ANNOUNCE, BAN_SILENT, BAN_CANCEL = "bana", "bans", "banc"  # the ⛔ Ban confirmation
CONFIRM = (BAN_ANNOUNCE, BAN_SILENT, BAN_CANCEL)  # pressed on the confirmation message
LEVEL, TOGGLE = "lvl", "tog"  # /settings buttons
ACTIONS = (SUPPORT, RESTORE, KEEP_REMOVED, BAN, UNBAN, REPORT, *CONFIRM)
STATUS_ACTIONS = {  # decisions offered for each review status (⛔ Ban is added after them)
    AUTO_REMOVED: (RESTORE, KEEP_REMOVED),
    PENDING: (RESTORE, KEEP_REMOVED),  # could not be removed: Keep removed retries
    REMOVED: (RESTORE,),
    RESTORED: (),
}
UNDECIDED = (PENDING, AUTO_REMOVED)  # no admin decision yet: the text may be shown
_BUTTON = {SUPPORT: "support", RESTORE: "restore", KEEP_REMOVED: "keep_removed",
           BAN: "ban", UNBAN: "unban", REPORT: "report"}
# Admin actions recorded in the alert: content keys zebegna.event.<key>.
EVENTS = ("kept_removed", "restored", "gone", "support", "banned_announced",
          "banned_silent", "unbanned", "report_guide")
TOGGLES = ("note",)  # neutral line in the group after a removal
BATCH_MAX = 14  # items per batch message (up to 5 buttons each, Telegram allows 100)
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
    """events: (key, admin name, "HH:MM") -> "✅ Kept removed by @admin · 14:52"
    (HTML-escaped)."""
    return [h(f"event.{key}", lang, name=name or "?", time=when) for key, name, when in events]


def summary_line(result: dict, lang: str) -> str:
    """"Threat · high" (HTML-escaped)."""
    return h("summary", lang, types=type_names(result, lang),
             severity=text(f"severity.{result['severity']}", lang))


def alert_text(result: dict, group: str | None, link: str | None, lang: str, *,
               body: str | None = None, spans=(), reported: bool = False,
               removed: bool = False, problem: str | None = None, events=()) -> str:
    """An undecided alert (HTML). `body`: the message text to show (trigger
    words in `spans` in bold). `removed`: Zebegna deleted the message.
    `problem`: why it could NOT delete it ("no_right", "too_old", "failed"),
    said first, at the top of the alert."""
    lines = []
    if problem and not removed:
        lines.append(h(f"alert.not_removed_{problem}", lang))
    lines.append(h("alert.header", lang, group=group or "?"))
    if removed:
        lines.append(h("alert.auto_removed", lang))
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


def action_rows(status: str, banned: bool = False) -> list[tuple[str, ...]]:
    """The alert's buttons, row by row: [↩️ Restore] [✅ Keep removed] [⛔ Ban]
    (as the status allows; 🔓 Unban once banned), then help."""
    return [(*STATUS_ACTIONS.get(status, ()), UNBAN if banned else BAN), (SUPPORT, REPORT)]


def _actions(status: str, banned: bool = False) -> tuple[str, ...]:
    return tuple(a for row in action_rows(status, banned) for a in row)


def _button(action: str, eid: str, lang: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(t(f"alert.{_BUTTON[action]}_button", lang),
                                callback_data=callback(action, eid))


def alert_keyboard(eid: str, lang: str, status: str = AUTO_REMOVED,
                   banned: bool = False) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[_button(a, eid, lang) for a in row]
                                 for row in action_rows(status, banned)])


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
    problem: str | None = None  # why Zebegna could not remove it ("no_right", ...)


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
        state = (h("batch.removed", lang) if removed
                 else h(f"batch.not_removed_{it.problem}", lang) if it.problem else "")
        lines.append(h("batch.line", lang, i=i, types=type_names(it.result, lang),
                       severity=text(f"severity.{it.result['severity']}", lang),
                       confidence=t(f"confidence.{it.result['confidence']}", lang),
                       possible=t("batch.possible", lang) if possible_concern(it.result) else "")
                     + state)
        lines.append(quote(it.body, it.spans, lang, limit))
        if it.link and not removed:
            lines.append(h("batch.link", lang, link=it.link))
        lines += ["   " + line for line in event_lines(it.events, lang)]
    if any(it.body is not None for it in items):
        lines += ["", h("alert.privacy", lang)]
    return "\n".join(lines)


def batch_keyboard(items, lang: str) -> InlineKeyboardMarkup:
    """items: (evidence id, status[, banned]). One row per item, e.g.
    [↩️ 1] [✅ 1] [⛔ 1] [💜 1] [🚩 1]."""
    def icon(a: str) -> str:
        return t(f"alert.{_BUTTON[a]}_button", lang).split()[0]

    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"{icon(a)} {i}", callback_data=callback(a, eid))
         for a in _actions(status, banned)]
        for i, (eid, status, banned) in enumerate(((*x, False)[:3] for x in items), 1)
    ])


def on_off(value: bool, lang: str) -> str:
    return t("on" if value else "off", lang)


def settings_text(level: str, note: bool, lang: str) -> str:
    return t("settings_prompt", lang, level=t(f"levels.{level}", lang), note=on_off(note, lang))


def settings_keyboard(levels: tuple[str, ...], level: str, note: bool,
                      lang: str) -> InlineKeyboardMarkup:
    """One row per alert level (the current one marked), then the toggle."""
    rows = [[InlineKeyboardButton(("• " if lv == level else "") + t(f"levels.{lv}", lang),
                                  callback_data=callback(LEVEL, lv))] for lv in levels]
    rows.append([InlineKeyboardButton(t("toggle.note", lang, state=on_off(note, lang)),
                                      callback_data=callback(TOGGLE, "note"))])
    return InlineKeyboardMarkup(rows)
