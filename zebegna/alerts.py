"""Private admin alerts: text and buttons.

Left in the group (unsure cases):  [🗑 Remove] [✅ Keep] [💜 Send support]
Removed automatically (serious):    [↩️ Restore] [✅ Keep removed] [💜 Send support]
Every alert, second row:            [👁 Show text]

Alerts never quote the message: they show the group, GBV types, severity,
confidence, the engine's explanation and a link to the message (or that it
was removed). "👁 Show text" sends the text privately to the admin who
pressed it (trigger words in bold, rule names in am + en) and deletes it
after SHOW_SECONDS.
"""

from __future__ import annotations

import html

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from engine.labels import GBV_TYPES
from shared.content import text
from zebegna.moderation import possible_concern

# Callback data: "zb:<action>:<evidence id>" (well under Telegram's 64 bytes).
PREFIX = "zb"
REMOVE, KEEP, SUPPORT, RESTORE, KEEP_REMOVED, SHOW = "rm", "keep", "sup", "rs", "kr", "txt"
LEVEL, TOGGLE = "lvl", "tog"  # /settings buttons
ACTIONS = (REMOVE, KEEP, SUPPORT, RESTORE, KEEP_REMOVED, SHOW)
PENDING_ACTIONS = (REMOVE, KEEP, SUPPORT)
REMOVED_ACTIONS = (RESTORE, KEEP_REMOVED, SUPPORT)
_BUTTON = {REMOVE: "remove", KEEP: "keep", SUPPORT: "support", RESTORE: "restore",
           KEEP_REMOVED: "keep_removed", SHOW: "show"}
TOGGLES = ("auto", "note")  # auto-remove serious cases; neutral line after a removal
BATCH_MAX = 20  # items per batch message (4 buttons each, Telegram allows 100)
SHOW_SECONDS = 60  # the private "Show text" message deletes itself after this
SHOW_MAX_CHARS = 3500  # flagged text shown at most (Telegram allows 4096 per message)


def t(key: str, lang: str, **fmt) -> str:
    return text(f"zebegna.{key}", lang, **fmt)


def group_text(key: str, **fmt) -> str:
    """Text posted in a group: Amharic, then English."""
    return t(key, "am", **fmt) + "\n\n" + t(key, "en", **fmt)


def admin_lang(language_code: str | None) -> str:
    return "am" if (language_code or "").lower().startswith("am") else "en"


def type_names(result: dict, lang: str) -> str:
    types = [x for x in result.get("gbv_types") or [] if x in GBV_TYPES] or ["other"]
    return ", ".join(text(f"types.{x}.name", lang) for x in types)


def alert_text(result: dict, group: str, link: str | None, lang: str,
               reported: bool = False, removed: bool = False,
               auto_problem: str | None = None) -> str:
    """`removed`: Zebegna deleted the message automatically. `auto_problem`:
    a serious case it could not delete ("no_right", "too_old", "failed")."""
    lines = [t("alert.header", lang, group=group or "?")]
    if removed:
        lines.append(t("alert.auto_removed", lang))
    elif auto_problem:
        lines.append(t(f"alert.auto_{auto_problem}", lang))
    if possible_concern(result):
        lines.append(t("alert.possible", lang))
    if reported:
        lines.append(t("alert.reported", lang))
    if removed:
        link_line = t("alert.removed_link", lang)
    else:
        link_line = t("alert.link", lang, link=link) if link else t("alert.no_link", lang)
    lines += [
        "",
        t("alert.types", lang, types=type_names(result, lang)),
        t("alert.severity", lang, severity=text(f"severity.{result['severity']}", lang)),
        t("alert.confidence", lang, confidence=t(f"confidence.{result['confidence']}", lang)),
        t("alert.why", lang, explain=(result.get("explanation") or {}).get(lang, "")),
        link_line,
    ]
    return "\n".join(lines)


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


def _actions(removed: bool) -> tuple[str, ...]:
    return REMOVED_ACTIONS if removed else PENDING_ACTIONS


def _button(action: str, eid: str, lang: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(t(f"alert.{_BUTTON[action]}_button", lang),
                                callback_data=callback(action, eid))


def alert_keyboard(eid: str, lang: str, removed: bool = False) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [_button(a, eid, lang) for a in _actions(removed)],
        [_button(SHOW, eid, lang)],
    ])


def batch_text(items: list[tuple[dict, str | None, bool]], group: str, lang: str) -> str:
    """items: (classify result, link, removed) per flagged message, numbered from 1."""
    lines = [t("batch.header", lang, n=len(items), group=group or "?"), ""]
    for i, (result, link, removed) in enumerate(items, 1):
        lines.append(t("batch.line", lang, i=i, types=type_names(result, lang),
                       severity=text(f"severity.{result['severity']}", lang),
                       confidence=t(f"confidence.{result['confidence']}", lang),
                       possible=t("batch.possible", lang) if possible_concern(result) else "")
                     + (t("batch.removed", lang) if removed else ""))
        if link and not removed:
            lines.append(t("batch.link", lang, link=link))
    return "\n".join(lines)


def batch_keyboard(items: list[tuple[str, bool]], lang: str) -> InlineKeyboardMarkup:
    """items: (evidence id, removed). One row per item: [🗑 n] [✅ n] [💜 n] [👁 n],
    or [↩️ n] [✅ n] [💜 n] [👁 n] for a message removed automatically."""
    def icon(a: str) -> str:
        return t(f"alert.{_BUTTON[a]}_button", lang).split()[0]

    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"{icon(a)} {i}", callback_data=callback(a, eid))
         for a in (*_actions(removed), SHOW)]
        for i, (eid, removed) in enumerate(items, 1)
    ])


def bold_spans(body: str, spans) -> str:
    """HTML for Telegram (parse_mode="HTML"): `body` escaped, with the
    (start, end) character spans in bold. Overlapping spans are merged."""
    out, pos = [], 0
    for start, end in sorted((max(0, a), min(len(body), b)) for a, b in spans or ()):
        start = max(start, pos)
        if start >= end:
            continue
        out += [html.escape(body[pos:start]), "<b>", html.escape(body[start:end]), "</b>"]
        pos = end
    out.append(html.escape(body[pos:]))
    return "".join(out)


def rule_names(reasons, lang: str) -> str:
    """The engine's abuse rule ids in plain words (safe exemptions left out)."""
    names = []
    for r in reasons or ():
        try:
            name = t(f"rule_names.{r}", lang)
        except KeyError:
            continue  # not an abuse rule (e.g. a safe exemption)
        if name not in names:
            names.append(name)
    return ", ".join(names) or "—"


def show_text(body: str, spans, reasons, group: str, lang: str) -> str:
    """The private "Show text" message (HTML): header in the admin's language,
    the flagged text with trigger words in bold, then the rule names in
    Amharic and English."""
    cut = len(body) > SHOW_MAX_CHARS
    shown = bold_spans(body[:SHOW_MAX_CHARS], spans)
    if cut:
        shown += html.escape(t("show.cut", lang))
    return "\n".join([
        html.escape(t("show.header", lang, group=group or "?", seconds=SHOW_SECONDS)),
        "",
        shown,
        "",
        html.escape(t("show.rules", "am", names=rule_names(reasons, "am"))),
        html.escape(t("show.rules", "en", names=rule_names(reasons, "en"))),
    ])


def on_off(value: bool, lang: str) -> str:
    return t("on" if value else "off", lang)


def settings_text(level: str, auto: bool, note: bool, lang: str) -> str:
    return t("settings_prompt", lang, level=t(f"levels.{level}", lang),
             auto=on_off(auto, lang), note=on_off(note, lang))


def settings_keyboard(levels: tuple[str, ...], level: str, auto: bool, note: bool,
                      lang: str) -> InlineKeyboardMarkup:
    """One row per alert level (the current one marked), then the two toggles."""
    rows = [[InlineKeyboardButton(("• " if lv == level else "") + t(f"levels.{lv}", lang),
                                  callback_data=callback(LEVEL, lv))] for lv in levels]
    rows.append([InlineKeyboardButton(t("toggle.auto", lang, state=on_off(auto, lang)),
                                      callback_data=callback(TOGGLE, "auto"))])
    rows.append([InlineKeyboardButton(t("toggle.note", lang, state=on_off(note, lang)),
                                      callback_data=callback(TOGGLE, "note"))])
    return InlineKeyboardMarkup(rows)
