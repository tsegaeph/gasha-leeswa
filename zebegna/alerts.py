"""Private admin alerts: text and buttons.

Left in the group (unsure cases):  [🗑 Remove] [✅ Keep] [💜 Send support]
Removed automatically (serious):    [↩️ Restore] [✅ Keep removed] [💜 Send support]

Alerts never quote the message: they show the group, GBV types, severity,
confidence, the engine's explanation and a link to the message (or that it
was removed).
"""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from engine.labels import GBV_TYPES
from shared.content import text
from zebegna.moderation import possible_concern

# Callback data: "zb:<action>:<evidence id>" (well under Telegram's 64 bytes).
PREFIX = "zb"
REMOVE, KEEP, SUPPORT, RESTORE, KEEP_REMOVED = "rm", "keep", "sup", "rs", "kr"
LEVEL, TOGGLE = "lvl", "tog"  # /settings buttons
ACTIONS = (REMOVE, KEEP, SUPPORT, RESTORE, KEEP_REMOVED)
PENDING_ACTIONS = (REMOVE, KEEP, SUPPORT)
REMOVED_ACTIONS = (RESTORE, KEEP_REMOVED, SUPPORT)
_BUTTON = {REMOVE: "remove", KEEP: "keep", SUPPORT: "support", RESTORE: "restore",
           KEEP_REMOVED: "keep_removed"}
TOGGLES = ("auto", "note")  # auto-remove serious cases; neutral line after a removal
BATCH_MAX = 20  # items per batch message (3 buttons each, Telegram allows 100)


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


def alert_keyboard(eid: str, lang: str, removed: bool = False) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(t(f"alert.{_BUTTON[a]}_button", lang), callback_data=callback(a, eid))
        for a in _actions(removed)
    ]])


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
    """items: (evidence id, removed). One row per item: [🗑 n] [✅ n] [💜 n],
    or [↩️ n] [✅ n] [💜 n] for a message removed automatically."""
    def icon(a: str) -> str:
        return t(f"alert.{_BUTTON[a]}_button", lang).split()[0]

    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"{icon(a)} {i}", callback_data=callback(a, eid))
         for a in _actions(removed)]
        for i, (eid, removed) in enumerate(items, 1)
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
