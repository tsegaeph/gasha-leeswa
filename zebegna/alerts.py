"""Private admin alerts: text and Remove / Keep / Send support buttons.

Alerts never quote the message: they show the group, GBV types, severity,
confidence, the engine's explanation and a link to the message.
"""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from engine.labels import GBV_TYPES
from shared.content import text
from zebegna.moderation import possible_concern

# Callback data: "zb:<action>:<evidence id>" (well under Telegram's 64 bytes).
PREFIX = "zb"
REMOVE, KEEP, SUPPORT, LEVEL = "rm", "keep", "sup", "lvl"
ACTIONS = (REMOVE, KEEP, SUPPORT)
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
               reported: bool = False) -> str:
    lines = [t("alert.header", lang, group=group or "?")]
    if possible_concern(result):
        lines.append(t("alert.possible", lang))
    if reported:
        lines.append(t("alert.reported", lang))
    lines += [
        "",
        t("alert.types", lang, types=type_names(result, lang)),
        t("alert.severity", lang, severity=text(f"severity.{result['severity']}", lang)),
        t("alert.confidence", lang, confidence=t(f"confidence.{result['confidence']}", lang)),
        t("alert.why", lang, explain=(result.get("explanation") or {}).get(lang, "")),
        t("alert.link", lang, link=link) if link else t("alert.no_link", lang),
    ]
    return "\n".join(lines)


def callback(action: str, eid: str) -> str:
    return f"{PREFIX}:{action}:{eid}"


def parse_callback(data: str | None) -> tuple[str, str] | None:
    """(action, argument) from callback data, or None if it is not ours."""
    parts = (data or "").split(":", 2)
    if len(parts) != 3 or parts[0] != PREFIX or not parts[2]:
        return None
    if parts[1] not in (*ACTIONS, LEVEL):
        return None
    return parts[1], parts[2]


def alert_keyboard(eid: str, lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(t("alert.remove_button", lang), callback_data=callback(REMOVE, eid)),
        InlineKeyboardButton(t("alert.keep_button", lang), callback_data=callback(KEEP, eid)),
        InlineKeyboardButton(t("alert.support_button", lang), callback_data=callback(SUPPORT, eid)),
    ]])


def batch_text(items: list[tuple[dict, str | None]], group: str, lang: str) -> str:
    """items: (classify result, link) per flagged message, numbered from 1."""
    lines = [t("batch.header", lang, n=len(items), group=group or "?"), ""]
    for i, (result, link) in enumerate(items, 1):
        lines.append(t("batch.line", lang, i=i, types=type_names(result, lang),
                       severity=text(f"severity.{result['severity']}", lang),
                       confidence=t(f"confidence.{result['confidence']}", lang),
                       possible=t("batch.possible", lang) if possible_concern(result) else ""))
        if link:
            lines.append(t("batch.link", lang, link=link))
    return "\n".join(lines)


def batch_keyboard(eids: list[str], lang: str) -> InlineKeyboardMarkup:
    """One row per item: [🗑 n] [✅ n] [💜 n]."""
    icons = [t(f"alert.{b}_button", lang).split()[0] for b in ("remove", "keep", "support")]
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"{icon} {i}", callback_data=callback(a, eid))
         for icon, a in zip(icons, ACTIONS)]
        for i, eid in enumerate(eids, 1)
    ])


def level_keyboard(levels: tuple[str, ...], lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(t(f"levels.{lv}", lang),
                                                       callback_data=callback(LEVEL, lv))]
                                 for lv in levels])
