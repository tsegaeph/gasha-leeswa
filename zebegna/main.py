"""Zebegna bot (@Zebegna_guardBot): group moderation.

Run alone: .venv/bin/python -m zebegna.main   (or both bots: python -m run_all)

In groups where it is an admin, Zebegna classifies every text message and
caption with classify(text, context="zebegna"). Safe messages are not stored.
For flagged messages it keeps an encrypted evidence record in memory (7 days)
and sends a private alert to each group admin who has pressed Start.

- Clear, serious cases (severity high, confidence medium or high; see
  moderation.should_auto_remove) are deleted from the group at once when
  auto-remove is ON (default, /settings). Nothing is posted in the group
  (an optional neutral line, OFF by default). Alert buttons:
  [↩️ Restore] [✅ Keep removed] [💜 Help the targeted woman]. Restore re-posts the saved
  text as the bot (Telegram bots cannot un-delete). Without the Delete
  Messages right, or for messages over 48 h old, it falls back to alert-only
  and says so in the alert.
- Unsure cases stay in the group: [🗑 Remove] [✅ Keep] [💜 Help the targeted woman].
- Every alert also has ⛔ Ban: a confirmation ("Remove @user from <group> and
  block them from rejoining?") with [📢 Ban and announce] [🔕 Ban silently]
  [✖️ Cancel]. Needs the "Ban users" right (else one line on how to give
  it); owners and admins cannot be banned. A ban deletes the message if it
  is still in the group; the announcement is neutral (no quote, nothing
  about who was targeted). 🔓 Unban then replaces ⛔ Ban.
- 🚩 Report guidance: bots cannot report accounts (no Bot API method), so
  the admin gets, privately, the steps to report the sender in the Telegram
  app and a copy-ready summary (type, severity, time, group, sender
  @username and user ID; never the message text, never the woman).
- ⚠️ Warn removes the message (if still there) and posts a neutral line in
  the group that mentions the sender, without quoting: "Strike N of 3"
  (strikes in memory per group + user). 🔇 Mute 24 h restricts the sender
  (Ban users right). /settings "Auto-mute after 3 strikes" (OFF by default).
- Alerts show the message text (trigger words in bold) with the type,
  severity, confidence and explanation, with no time limit. As soon as one
  admin decides (Remove / Keep / Restore / Keep removed), every admin's copy
  of the alert is edited: the text disappears. Every action (decisions and
  the others) is recorded in every copy: "🗑 Removed by @admin · 14:52"
  (Ethiopia time). The evidence stays encrypted in memory (7 days); a
  restart forgets everything.
- /report is private: the command is deleted at once and the reporter gets a
  private confirmation (or a neutral group line that deletes itself).

Message text is never logged or written to disk.
"""

from __future__ import annotations

import asyncio
import html
import functools
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from telegram import (BotCommand, BotCommandScopeAllChatAdministrators,
                      BotCommandScopeAllGroupChats, BotCommandScopeAllPrivateChats,
                      ChatMember, ChatPermissions, Update)
from telegram.constants import ChatType
from telegram.error import BadRequest, Forbidden, TelegramError
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)

from engine.classify import classify
from shared.botutil import application_builder, make_error_handler, require_token, with_retry
from shared.content import LANGS, text
from shared.handoff import HandoffStore, default_store, handoff_item, link as handoff_link
from zebegna import alerts
from zebegna.alerts import admin_lang, group_text, t
from zebegna.evidence import (AUTO_REMOVED, KEPT, PENDING, REMOVED, RESTORED, EvidenceStore,
                              load_key)
from zebegna.moderation import (DEFAULT_AUTO_MUTE, DEFAULT_AUTO_REMOVE, DEFAULT_LEVEL,
                                DEFAULT_REMOVED_NOTE, LEVELS, MAX_STRIKES, MUTE_SECONDS,
                                RATE_WINDOW, AlertLimiter, Cooldown, message_link,
                                remove_problem, should_alert, should_auto_remove)

log = logging.getLogger("zebegna")

GUARD = "guard"
SWEEP_EVERY = 300  # seconds between sweeps: evidence / handoff expiry
EAT = timezone(timedelta(hours=3), "EAT")  # times in alerts: Ethiopia, UTC+3
ADMIN_STATUSES = (ChatMember.ADMINISTRATOR, ChatMember.OWNER)
ALLOWED_UPDATES = [Update.MESSAGE, Update.EDITED_MESSAGE, Update.CALLBACK_QUERY]

# Outcomes of Guard.flag()
SAFE, BELOW_LEVEL, DUPLICATE, ALERTED, UNREACHED, BATCHED = (
    "safe", "below_level", "duplicate", "alerted", "unreached", "batched")

REPORT_NOTE_TTL = 10.0  # seconds before the neutral /report line in the group deletes itself
REMOVED_NOTE_EVERY = 60.0  # at most one optional "a message was removed" line per minute
TELEGRAM_MAX_TEXT = 4096
# /report confirmation in the group (reporter has not started the bot): neutral, no names.
GROUP_REPORT_KEY = {"report_sent": "report_thanks_group", "report_already": "report_thanks_group"}

COMMANDS = {
    "private": ("start", "help"),
    "group": ("help", "status", "report"),
    "admin": ("help", "status", "report", "settings"),
}


def _is_group(chat) -> bool:
    return chat is not None and chat.type in (ChatType.GROUP, ChatType.SUPERGROUP)


def sender_of(record: dict | None) -> tuple[int | None, str]:
    """(user id, name) of a flagged message's sender: "@username", else the
    first name only (for the ban announcement and replies to admins)."""
    sender = (record or {}).get("sender") or {}
    username, first = sender.get("username"), sender.get("first_name")
    return sender.get("id"), f"@{username}" if username else (first or "?")


def eat_time(sent_at) -> str:
    """"2026-12-05 14:52" in Ethiopia time, from an ISO time; "?" if unknown."""
    if not sent_at:
        return "?"
    when = datetime.fromisoformat(sent_at) if isinstance(sent_at, str) else sent_at
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(EAT).strftime("%Y-%m-%d %H:%M")


def display_name(user) -> str:
    """"@username", else the first name, else the user id."""
    username = getattr(user, "username", None)
    return f"@{username}" if username else (getattr(user, "first_name", None) or str(user.id))


@dataclass
class AlertInfo:
    """What an alert needs besides the encrypted evidence (no message text)."""
    link: str | None
    created: float
    reported: bool = False
    problem: str | None = None  # serious case Zebegna could not delete
    decided: bool = False  # an admin decided: the text is no longer shown
    events: list[tuple[str, str, str]] = field(default_factory=list)  # (key, admin, "HH:MM")


@dataclass(eq=False)
class AlertCopy:
    """One alert message as sent to one admin (single alert or batch)."""
    admin_id: int
    message_id: int
    lang: str
    eids: tuple[str, ...]
    batch: bool = False


class Guard:
    """Zebegna's state (all in memory) and the logic behind the handlers.
    Every Telegram call goes through `bot`, so tests can pass a fake bot."""

    def __init__(self, evidence: EvidenceStore, handoff: HandoffStore,
                 limiter: AlertLimiter | None = None, notice: Cooldown | None = None,
                 clock=time.time, batch_wait: float = RATE_WINDOW):
        self.evidence = evidence
        self.handoff = handoff
        self.limiter = limiter or AlertLimiter()
        self.notice = notice or Cooldown()
        self.clock = clock
        self.batch_wait = batch_wait
        self.report_ttl = REPORT_NOTE_TTL
        self.alert_info: dict[str, AlertInfo] = {}  # evidence id -> alert details
        self.copies: dict[str, list[AlertCopy]] = {}  # evidence id -> alert messages sent
        self.removed_notice = Cooldown(every=REMOVED_NOTE_EVERY)
        # Per-group settings (wiped on restart).
        self.levels: dict[int, str] = {}  # chat id -> alert level
        self.auto_removes: dict[int, bool] = {}  # chat id -> auto-remove serious cases
        self.removed_notes: dict[int, bool] = {}  # chat id -> neutral line after a removal
        self.batches: dict[int, list[str]] = {}  # chat id -> queued evidence ids
        self.batch_tasks: dict[int, asyncio.Task] = {}
        self.tasks: set[asyncio.Task] = set()  # delayed deletions of our own group lines
        self.banned: set[tuple[int, int]] = set()  # (chat id, user id) banned through Zebegna
        self.auto_mutes: dict[int, bool] = {}  # chat id -> auto-mute at MAX_STRIKES
        self.strikes: dict[tuple[int, int], int] = {}  # (chat id, user id) -> ⚠️ Warn count
        self.warned: set[str] = set()  # evidence ids already warned for (one strike each)
        self.muted: dict[tuple[int, int], float] = {}  # (chat id, user id) -> muted until

    def level(self, chat_id: int) -> str:
        return self.levels.get(chat_id, DEFAULT_LEVEL)

    def auto_remove(self, chat_id: int) -> bool:
        return self.auto_removes.get(chat_id, DEFAULT_AUTO_REMOVE)

    def removed_note(self, chat_id: int) -> bool:
        return self.removed_notes.get(chat_id, DEFAULT_REMOVED_NOTE)

    def auto_mute(self, chat_id: int) -> bool:
        return self.auto_mutes.get(chat_id, DEFAULT_AUTO_MUTE)

    def toggle(self, chat_id: int, name: str) -> bool:
        """Flip a /settings toggle ("auto", "note" or "mute"); return the new value."""
        if name == "auto":
            self.auto_removes[chat_id] = value = not self.auto_remove(chat_id)
        elif name == "note":
            self.removed_notes[chat_id] = value = not self.removed_note(chat_id)
        elif name == "mute":
            self.auto_mutes[chat_id] = value = not self.auto_mute(chat_id)
        else:
            raise ValueError(name)
        return value

    def settings_view(self, chat_id: int, lang: str):
        """(text, keyboard) of the /settings message for this group."""
        level, auto, note = self.level(chat_id), self.auto_remove(chat_id), self.removed_note(chat_id)
        mute = self.auto_mute(chat_id)
        return (alerts.settings_text(level, auto, note, lang, mute),
                alerts.settings_keyboard(LEVELS, level, auto, note, lang, mute))

    # ---------- group messages ----------

    async def check_message(self, bot, msg) -> str:
        """Classify a group message; alert if needed. Stores nothing if safe."""
        body = msg.text or msg.caption
        if not body:
            return SAFE
        result = await asyncio.to_thread(functools.partial(classify, body, context="zebegna"))
        return await self.flag(bot, msg, result)

    async def flag(self, bot, msg, result: dict, forced: bool = False) -> str:
        chat = msg.chat
        if not result.get("is_abusive"):
            return SAFE
        if not should_alert(result, self.level(chat.id), forced=forced):
            return BELOW_LEVEL
        if self.evidence.find(chat.id, msg.message_id):
            return DUPLICATE  # one alert per message
        sender = msg.from_user
        body = msg.text or msg.caption or ""
        # Trigger-word spans for the alert (only for flagged messages: costly).
        spans = (await asyncio.to_thread(functools.partial(
            classify, body, context="zebegna", highlights=True))).get("highlights") or []
        eid = self.evidence.add(
            text=body, sender_id=sender.id if sender else None,
            sender_username=sender.username if sender else None,
            sender_first_name=getattr(sender, "first_name", None) if sender else None, chat_id=chat.id,
            chat_title=chat.title, message_id=msg.message_id, sent_at=msg.date, result=result,
            media=not msg.text, highlights=spans)
        link = message_link(chat.id, getattr(chat, "username", None), msg.message_id)
        info = self.alert_info[eid] = AlertInfo(link=link, created=self.clock(), reported=forced)

        removed, problem = False, None
        if self.auto_remove(chat.id) and should_auto_remove(result):
            problem = await self._auto_remove(bot, eid, chat.id, msg.message_id, msg.date)
            removed = problem is None
            info.problem = problem
            if removed:
                await self.post_removed_note(bot, chat.id)
        log.info("flagged a message in a group: %s %s%s", result["severity"], result["gbv_types"],
                 " (removed automatically)" if removed else "")

        if self.limiter.submit(chat.id) == AlertLimiter.BATCH:
            self.batches.setdefault(chat.id, []).append(eid)
            if chat.id not in self.batch_tasks:
                self.batch_tasks[chat.id] = asyncio.create_task(self._flush_later(bot, chat.id))
            return BATCHED

        async def send(admin_id: int, lang: str):
            await self._send_copy(bot, AlertCopy(admin_id, 0, lang, (eid,)))

        reached = await self._to_admins(bot, chat.id, send)
        if reached == 0:
            await self.post_notice(bot, chat.id)
            return UNREACHED
        return ALERTED

    def _age(self, sent_at) -> float | None:
        """Seconds since a message was sent (datetime or ISO string), or None."""
        if not sent_at:
            return None
        if isinstance(sent_at, str):
            sent_at = datetime.fromisoformat(sent_at)
        return self.clock() - sent_at.timestamp()

    async def _delete_problem(self, bot, chat_id: int, sent_at) -> str | None:
        """Why the bot cannot delete a message in this group now, or None."""
        me = await with_retry(bot.get_chat_member, chat_id, bot.id, log=log)
        can_delete = me.status == ChatMember.ADMINISTRATOR and bool(getattr(me, "can_delete_messages", False))
        return remove_problem(can_delete, self._age(sent_at))

    async def _auto_remove(self, bot, eid: str, chat_id: int, message_id: int, sent_at) -> str | None:
        """Delete a serious message at once. Returns None when it is gone from
        the group, else why not ("no_right", "too_old", "failed"); the alert
        then says so and offers the usual Remove button."""
        try:
            problem = await self._delete_problem(bot, chat_id, sent_at)
            if problem:
                return problem
            await with_retry(bot.delete_message, chat_id, message_id, log=log)
        except BadRequest as e:
            if "not found" not in str(e).lower():
                log.warning("auto-remove failed: %s", type(e).__name__)
                return "failed"
        except Forbidden:
            return "no_right"
        except TelegramError as e:
            log.warning("auto-remove failed: %s", type(e).__name__)
            return "failed"
        self.evidence.set_status(eid, AUTO_REMOVED)
        return None

    async def post_removed_note(self, bot, chat_id: int) -> bool:
        """Optional neutral line after an auto-removal (OFF by default): no
        names, no quotes, at most once a minute per group."""
        if not self.removed_note(chat_id) or not self.removed_notice.allow(chat_id):
            return False
        try:
            await with_retry(bot.send_message, chat_id, group_text("removed_note"), log=log)
        except TelegramError as e:
            log.info("removed note not posted: %s", type(e).__name__)
            return False
        return True

    async def admins(self, bot, chat_id: int) -> list:
        """Human admins of the group (users, not bots)."""
        members = await with_retry(bot.get_chat_administrators, chat_id, log=log)
        return [m.user for m in members if not m.user.is_bot]

    async def _to_admins(self, bot, chat_id: int, send) -> int:
        """Call send(admin_id, lang) for each admin; skip admins who have not
        pressed Start (Telegram answers Forbidden / chat not found). Returns
        how many admins were reached."""
        reached = 0
        for user in await self.admins(bot, chat_id):
            try:
                await send(user.id, admin_lang(user.language_code))
                reached += 1
            except (Forbidden, BadRequest) as e:
                log.info("admin not reachable privately: %s", type(e).__name__)
        return reached

    async def post_notice(self, bot, chat_id: int) -> bool:
        """One neutral line in the group, at most once an hour."""
        if not self.notice.allow(chat_id):
            return False
        await with_retry(bot.send_message, chat_id, group_text("group_notice"), log=log)
        return True

    async def _flush_later(self, bot, chat_id: int) -> None:
        try:
            await asyncio.sleep(self.batch_wait)
            await self.flush(bot, chat_id)
        except TelegramError as e:
            log.warning("batch alert failed: %s", type(e).__name__)

    async def flush(self, bot, chat_id: int) -> int:
        """Send the queued alerts of a group as batch messages. Returns admins reached."""
        self.batch_tasks.pop(chat_id, None)
        queued = [eid for eid in self.batches.pop(chat_id, []) if self.evidence.meta(eid) is not None]
        if not queued:
            return 0
        reached = 0
        for i in range(0, len(queued), alerts.BATCH_MAX):
            chunk = tuple(queued[i:i + alerts.BATCH_MAX])

            async def send(admin_id: int, lang: str, chunk=chunk):
                await self._send_copy(bot, AlertCopy(admin_id, 0, lang, chunk, batch=True))

            reached = max(reached, await self._to_admins(bot, chat_id, send))
        if reached == 0:
            await self.post_notice(bot, chat_id)
        return reached

    # ---------- alert messages: render, send, edit ----------

    def _item(self, eid: str) -> alerts.BatchItem | None:
        """One flagged message as an alert shows it now: the text only while
        no admin has decided (no time limit), and who did what so far."""
        meta, record, info = self.evidence.meta(eid), self.evidence.get(eid), self.alert_info.get(eid)
        if meta is None or record is None or info is None:
            return None
        events = tuple(info.events)
        banned = (meta.chat_id, sender_of(record)[0]) in self.banned
        warned = eid in self.warned
        if meta.status in alerts.UNDECIDED and not info.decided:
            return alerts.BatchItem(record["result"], info.link, meta.status, record["text"],
                                    tuple(tuple(x) for x in record.get("highlights") or ()),
                                    events=events, banned=banned, warned=warned)
        return alerts.BatchItem(record["result"], info.link, meta.status, events=events,
                                banned=banned, warned=warned)

    def render(self, copy: AlertCopy):
        """(HTML text, keyboard) of an alert message, or None if its evidence
        has expired."""
        items = [self._item(eid) for eid in copy.eids]
        if not items or any(it is None for it in items):
            return None
        title = (self.evidence.get(copy.eids[0]) or {}).get("group", {}).get("title")
        if copy.batch:
            return (alerts.batch_text(items, title, copy.lang),
                    alerts.batch_keyboard([(e, it.status, it.banned, it.warned)
                                           for e, it in zip(copy.eids, items)],
                                          copy.lang))
        (eid,), (it,) = copy.eids, items
        info = self.alert_info[eid]
        if it.body is None:
            body = alerts.decided_text(it.result, title, it.events, copy.lang)
        else:
            body = alerts.alert_text(it.result, title, it.link, copy.lang, body=it.body,
                                     spans=it.spans, reported=info.reported,
                                     removed=it.status == AUTO_REMOVED, auto_problem=info.problem,
                                     events=it.events)
        return body, alerts.alert_keyboard(eid, copy.lang, it.status, it.banned, it.warned)

    async def _send_copy(self, bot, copy: AlertCopy) -> None:
        """Send an alert to one admin and remember the message, so it can be
        edited when an admin decides. Raises Forbidden / BadRequest if the
        admin has not pressed Start."""
        rendered = self.render(copy)
        if rendered is None:
            return
        body, keyboard = rendered
        sent = await with_retry(bot.send_message, copy.admin_id, body, parse_mode="HTML",
                                reply_markup=keyboard, log=log)
        copy.message_id = sent.message_id
        for eid in copy.eids:
            self.copies.setdefault(eid, []).append(copy)

    async def refresh(self, bot, eid: str) -> int:
        """Edit every admin's alert that shows this message (single or batch).
        Returns how many were edited."""
        edited = 0
        for copy in list(self.copies.get(eid, [])):
            rendered = self.render(copy)
            if rendered is None:
                continue
            body, keyboard = rendered
            try:
                await with_retry(bot.edit_message_text, body, chat_id=copy.admin_id,
                                 message_id=copy.message_id, parse_mode="HTML",
                                 reply_markup=keyboard, log=log)
                edited += 1
            except TelegramError as e:  # e.g. "message is not modified", chat deleted
                log.info("alert not edited: %s", type(e).__name__)
        return edited

    def now_hm(self) -> str:
        """The time now in Ethiopia, "14:52"."""
        return datetime.fromtimestamp(self.clock(), EAT).strftime("%H:%M")

    def record(self, eid: str, key: str, user, decided: bool = False, **extra) -> None:
        """Note who did what and when in the alert (every admin's copy is
        edited by on_action). A decision also takes the text out. `extra`
        fills other placeholders ("strike {n} of {max}")."""
        info = self.alert_info.get(eid)
        if info is not None:
            name = display_name(user) if user is not None else "Zebegna"
            info.events.append((key, name, self.now_hm(), extra) if extra
                               else (key, name, self.now_hm()))
            info.decided = info.decided or decided

    def _decided(self, eid: str, key: str, user, **extra) -> None:
        self.record(eid, key, user, decided=True, **extra)

    # ---------- buttons ----------

    async def is_admin(self, bot, chat_id: int, user_id: int) -> bool:
        try:
            member = await with_retry(bot.get_chat_member, chat_id, user_id, log=log)
        except BadRequest:
            return False
        return member.status in ADMIN_STATUSES

    def _state(self, eid: str):
        meta, info = self.evidence.meta(eid), self.alert_info.get(eid)
        if meta is None:
            return None
        return meta.status, len(info.events) if info else 0, self._banned(eid)

    def _banned(self, eid: str) -> bool:
        meta, record = self.evidence.meta(eid), self.evidence.get(eid)
        return meta is not None and (meta.chat_id, sender_of(record)[0]) in self.banned

    async def on_action(self, bot, user, action: str, eid: str, lang: str):
        """An alert button pressed by `user`. Returns the reply text, or
        (text, keyboard) for the ⛔ Ban confirmation. Every recorded action
        edits every admin's alert ("🗑 Removed by @admin · 14:52"); a
        decision also takes the text out."""
        meta = self.evidence.meta(eid)
        if meta is None:
            return t("button.expired", lang)
        if not await self.is_admin(bot, meta.chat_id, user.id):
            return t("button.not_admin", lang)
        before = self._state(eid)
        reply = await self._act(bot, user, action, eid, meta, lang)
        after = self._state(eid)
        if after is not None and after != before:
            await self.refresh(bot, eid)
        if after is not None and after[2] != before[2]:  # (un)banned: their other alerts too
            await self._refresh_sender(bot, eid)
        return reply

    async def _refresh_sender(self, bot, eid: str) -> None:
        """Edit the other alerts about the same sender in the same group, so
        they show 🔓 Unban / ⛔ Ban too."""
        meta, record = self.evidence.meta(eid), self.evidence.get(eid)
        key = (meta.chat_id, sender_of(record)[0])
        for other in list(self.alert_info):
            m, r = self.evidence.meta(other), self.evidence.get(other)
            if other != eid and m is not None and (m.chat_id, sender_of(r)[0]) == key:
                await self.refresh(bot, other)

    async def _act(self, bot, user, action: str, eid: str, meta, lang: str) -> str:
        name = display_name(user)

        def already() -> str:
            return t("button.already", lang, status=t(f"reviewed.{meta.status}", lang))

        if action == alerts.KEEP:
            if meta.status != PENDING:
                return already()
            self.evidence.set_status(eid, KEPT, user.id)
            self._decided(eid, "kept", user)
            return t("button.kept", lang, name=name)

        if action == alerts.REMOVE:
            if meta.status in (REMOVED, AUTO_REMOVED, RESTORED):
                return already()
            return await self._remove(bot, eid, meta, user, name, lang)

        if action == alerts.KEEP_REMOVED:
            if meta.status == AUTO_REMOVED:
                self.evidence.set_status(eid, REMOVED, user.id)
                self._decided(eid, "kept_removed", user)
                return t("button.kept_removed", lang, name=name)
            if meta.status in (PENDING, KEPT):
                return t("button.not_removed", lang)
            return already()

        if action == alerts.RESTORE:
            if meta.status in (PENDING, KEPT):
                return t("button.not_removed", lang)
            if meta.status == RESTORED:
                return already()
            return await self._restore(bot, eid, meta, user, name, lang)

        if action == alerts.SUPPORT:
            record = self.evidence.get(eid)
            code = self.handoff.create(eid, handoff_item(record) if record else None)
            self.record(eid, "support", user)  # not a decision: the text stays
            return t("button.support", lang, link=handoff_link(code))

        if action == alerts.REPORT:
            reply = self.report_guidance(eid, meta, lang)
            self.record(eid, "report_guide", user)  # not a decision: the text stays
            return reply

        if action == alerts.BAN:
            return await self._ban_prompt(bot, eid, meta, lang)
        if action in (alerts.BAN_ANNOUNCE, alerts.BAN_SILENT):
            return await self._ban(bot, eid, meta, user, lang, announce=action == alerts.BAN_ANNOUNCE)
        if action == alerts.BAN_CANCEL:
            return t("ban.cancelled", lang)
        if action == alerts.UNBAN:
            return await self._unban(bot, eid, meta, user, lang)
        if action == alerts.WARN:
            return await self._warn(bot, eid, meta, user, lang)
        if action == alerts.MUTE:
            return await self._mute(bot, eid, meta, user, lang)
        return t("button.expired", lang)

    # ---------- 🚩 Report guidance ----------

    def report_guidance(self, eid: str, meta, lang: str) -> str:
        """Steps to report the sender in the Telegram app, and a summary to
        copy. Never says the account was reported (bots cannot do it), never
        contains the message text or anything about the woman."""
        record = self.evidence.get(eid) or {}
        r = record.get("result") or {}
        sender_id, who = sender_of(record)
        parts = [t("report.intro", lang), t("report.note", lang)]
        if meta.status in (PENDING, KEPT):  # still in the group: report the message first
            parts.append(t("report.in_group", lang))
        parts += [t("report.steps", lang), t("report.summary_header", lang),
                  t("report.summary", lang, types=alerts.type_names(r, lang),
                    severity=text(f"severity.{r.get('severity', 'none')}", lang),
                    time=eat_time(record.get("time")),
                    group=(record.get("group") or {}).get("title") or "?",
                    user=who, user_id=sender_id if sender_id is not None else "?")]
        if r.get("severity") == "high" and {"threat", "blackmail"} & set(r.get("gbv_types") or ()):
            parts.append(t("report.help_her", lang))
        return "\n\n".join(parts)

    # ---------- ⛔ Ban ----------

    async def _ban_problem(self, bot, chat_id: int, sender_id: int | None) -> str | None:
        """Why the sender cannot be banned or muted now (a content key under
        zebegna.ban / zebegna.mute), or None. Checks the bot's "Ban users"
        right (can_restrict_members) first."""
        if sender_id is None:
            return "unknown_sender"
        me = await with_retry(bot.get_chat_member, chat_id, bot.id, log=log)
        if me.status != ChatMember.ADMINISTRATOR or not getattr(me, "can_restrict_members", False):
            return "no_right"
        try:
            member = await with_retry(bot.get_chat_member, chat_id, sender_id, log=log)
        except BadRequest:
            return None  # e.g. already left: can still be banned
        if member.status == ChatMember.OWNER:
            return "is_owner"
        if member.status == ChatMember.ADMINISTRATOR:
            return "is_admin"
        if member.status == ChatMember.BANNED:
            self.banned.add((chat_id, sender_id))
            return "already"
        return None

    async def _ban_prompt(self, bot, eid: str, meta, lang: str):
        """The confirmation, or why a ban is not possible (never silent)."""
        record = self.evidence.get(eid)
        sender_id, who = sender_of(record)
        if (meta.chat_id, sender_id) in self.banned:
            return t("ban.already", lang, user=who)
        problem = await self._ban_problem(bot, meta.chat_id, sender_id)
        if problem:
            return t(f"ban.{problem}", lang, user=who)
        group = (record.get("group") or {}).get("title") or "?"
        return (t("ban.confirm", lang, user=who, group=group),
                alerts.ban_confirm_keyboard(eid, lang))

    async def _ban(self, bot, eid: str, meta, user, lang: str, announce: bool) -> str:
        """Ban the sender (and delete the message if it is still in the
        group); optionally post the neutral announcement."""
        record = self.evidence.get(eid)
        sender_id, who = sender_of(record)
        if (meta.chat_id, sender_id) in self.banned:
            return t("ban.already", lang, user=who)
        problem = await self._ban_problem(bot, meta.chat_id, sender_id)
        if problem:
            return t(f"ban.{problem}", lang, user=who)
        try:
            await with_retry(bot.ban_chat_member, meta.chat_id, sender_id, log=log)
        except (BadRequest, Forbidden) as e:
            reason = str(e).lower()
            log.warning("ban failed: %s", type(e).__name__)
            if "owner" in reason:
                return t("ban.is_owner", lang, user=who)
            if "administrator" in reason or "admin" in reason:
                return t("ban.is_admin", lang, user=who)
            if "rights" in reason or isinstance(e, Forbidden):
                return t("ban.no_right", lang, user=who)
            return t("ban.failed", lang, user=who)
        except TelegramError as e:
            log.warning("ban failed: %s", type(e).__name__)
            return t("ban.failed", lang, user=who)
        self.banned.add((meta.chat_id, sender_id))

        deleted = False
        if meta.status in (PENDING, KEPT):  # still in the group: delete it as part of the ban
            try:
                await with_retry(bot.delete_message, meta.chat_id, meta.message_id, log=log)
                deleted = True
            except BadRequest as e:
                deleted = "not found" in str(e).lower()
            except TelegramError as e:
                log.info("message not deleted with the ban: %s", type(e).__name__)
            if deleted:
                self.evidence.set_status(eid, REMOVED, user.id)
        elif meta.status == AUTO_REMOVED:
            self.evidence.set_status(eid, REMOVED, user.id)  # banning = keeping it removed

        posted = False
        if announce:
            try:
                await with_retry(bot.send_message, meta.chat_id,
                                 group_text("ban.announcement", user=who), log=log)
                posted = True
            except TelegramError as e:
                log.warning("ban announcement not posted: %s", type(e).__name__)
        self._decided(eid, "banned_announced" if posted else "banned_silent", user)
        reply = t("ban.done_announced" if posted else
                  "ban.announce_failed" if announce else "ban.done_silent", lang, user=who)
        if deleted:
            reply += "\n" + t("ban.message_deleted", lang)
        return reply

    # ---------- ⚠️ Warn, 🔇 Mute ----------

    def _until_hm(self, until: float) -> str:
        return datetime.fromtimestamp(until, EAT).strftime("%H:%M")

    async def _warn(self, bot, eid: str, meta, user, lang: str) -> str:
        """Remove the message (if still there), add a strike and post a
        neutral line that mentions the sender (no quote). At MAX_STRIKES,
        mute for 24 h if auto-mute is ON."""
        record = self.evidence.get(eid)
        sender_id, who = sender_of(record)
        if sender_id is None:
            return t("warn.unknown_sender", lang)
        if eid in self.warned:
            return t("warn.already", lang, user=who)
        if meta.status == RESTORED:
            return t("warn.restored", lang)
        if meta.status in (PENDING, KEPT):  # "was removed" must be true: remove it first
            problem = await self._delete_problem(bot, meta.chat_id, record.get("time"))
            if problem:
                return t(f"button.{problem}", lang)
            try:
                await with_retry(bot.delete_message, meta.chat_id, meta.message_id, log=log)
            except BadRequest as e:
                if "not found" not in str(e).lower():
                    log.warning("delete before warning failed: %s", type(e).__name__)
                    return t("button.failed", lang)
        self.evidence.set_status(eid, REMOVED, user.id)

        key = (meta.chat_id, sender_id)
        n = self.strikes[key] = self.strikes.get(key, 0) + 1
        self.warned.add(eid)
        self._decided(eid, "warned", user, n=n, max=MAX_STRIKES)
        try:
            await with_retry(bot.send_message, meta.chat_id, self._warning(record, n),
                             parse_mode="HTML", log=log)
            reply = t("warn.done", lang, user=who, n=n, max=MAX_STRIKES)
        except TelegramError as e:
            log.warning("warning not posted: %s", type(e).__name__)
            reply = t("warn.post_failed", lang, user=who, n=n, max=MAX_STRIKES)

        if n >= MAX_STRIKES and self.auto_mute(meta.chat_id) and not self._is_muted(key):
            problem = await self._do_mute(bot, eid, meta.chat_id, sender_id, who, None)
            if problem is None:
                reply += "\n" + t("warn.auto_muted", lang, user=who, max=MAX_STRIKES)
            else:
                reply += ("\n" + t("warn.auto_mute_failed", lang, user=who, max=MAX_STRIKES)
                          + " " + t(f"mute.{problem}", lang, user=who))
        return reply

    def _warning(self, record: dict, n: int) -> str:
        """The ⚠️ Warn line for the group (HTML, Amharic then English): it
        mentions the sender (a link to the user when there is no @username)
        and never quotes or describes the message."""
        sender = (record or {}).get("sender") or {}
        sender_id, who = sender_of(record)
        name = html.escape(who, quote=False)
        mention = name if sender.get("username") else f'<a href="tg://user?id={int(sender_id)}">{name}</a>'
        key = "warn.group" if n <= MAX_STRIKES else "warn.group_over"
        return "\n\n".join(html.escape(t(key, lg, user="\x00", n=n, max=MAX_STRIKES), quote=False)
                           .replace("\x00", mention)
                           for lg in ("am", "en"))

    def _is_muted(self, key: tuple[int, int]) -> bool:
        return self.muted.get(key, 0) > self.clock()

    async def _mute(self, bot, eid: str, meta, user, lang: str) -> str:
        sender_id, who = sender_of(self.evidence.get(eid))
        if sender_id is None:
            return t("mute.unknown_sender", lang)
        key = (meta.chat_id, sender_id)
        if key in self.banned:
            return t("ban.already", lang, user=who)
        if self._is_muted(key):
            return t("mute.already", lang, user=who, until=self._until_hm(self.muted[key]))
        problem = await self._do_mute(bot, eid, meta.chat_id, sender_id, who, user)
        if problem == "already":
            return t("ban.already", lang, user=who)
        if problem:
            return t(f"mute.{problem}", lang, user=who)
        return t("mute.done", lang, user=who, until=self._until_hm(self.muted[key]))

    async def _do_mute(self, bot, eid: str, chat_id: int, sender_id: int, who: str, user) -> str | None:
        """Restrict the sender for MUTE_SECONDS. None when done, else a
        content key under zebegna.mute (or "already": banned). `user` None =
        automatic (3 strikes)."""
        problem = await self._ban_problem(bot, chat_id, sender_id)
        if problem:
            return problem
        until = self.clock() + MUTE_SECONDS
        try:
            await with_retry(bot.restrict_chat_member, chat_id, sender_id,
                             ChatPermissions.no_permissions(),
                             until_date=datetime.fromtimestamp(until, timezone.utc), log=log)
        except (BadRequest, Forbidden) as e:
            reason = str(e).lower()
            log.warning("mute failed: %s", type(e).__name__)
            if "owner" in reason:
                return "is_owner"
            if "admin" in reason:
                return "is_admin"
            if "rights" in reason or isinstance(e, Forbidden):
                return "no_right"
            return "failed"
        except TelegramError as e:
            log.warning("mute failed: %s", type(e).__name__)
            return "failed"
        self.muted[(chat_id, sender_id)] = until
        if user is None:
            self.record(eid, "auto_muted", None, max=MAX_STRIKES)
        else:
            self.record(eid, "muted", user)  # not a decision: the text stays
        return None

    async def _unban(self, bot, eid: str, meta, user, lang: str) -> str:
        """Undo a ban made by mistake (the message stays removed)."""
        sender_id, who = sender_of(self.evidence.get(eid))
        if (meta.chat_id, sender_id) not in self.banned:
            return t("ban.not_banned", lang, user=who)
        try:
            await with_retry(bot.unban_chat_member, meta.chat_id, sender_id,
                             only_if_banned=True, log=log)
        except (BadRequest, Forbidden) as e:
            log.warning("unban failed: %s", type(e).__name__)
            if "rights" in str(e).lower() or isinstance(e, Forbidden):
                return t("ban.no_right", lang, user=who)
            return t("ban.unban_failed", lang, user=who)
        except TelegramError as e:
            log.warning("unban failed: %s", type(e).__name__)
            return t("ban.unban_failed", lang, user=who)
        self.banned.discard((meta.chat_id, sender_id))
        self.record(eid, "unbanned", user)
        return t("ban.unbanned", lang, user=who)

    async def _restore(self, bot, eid: str, meta, user, name: str, lang: str) -> str:
        """Re-post the saved text in the group as the bot (bots cannot
        un-delete), prefixed with who wrote it."""
        record = self.evidence.get(eid)
        if record is None:
            return t("button.expired", lang)
        username = (record.get("sender") or {}).get("username")

        def prefix(lg: str) -> str:
            who = f"@{username}" if username else t("restored_someone", lg)
            return t("restored_prefix", lg, who=who)

        head = prefix("am") + "\n" + prefix("en")
        body = record["text"]
        try:
            if len(head) + 2 + len(body) <= TELEGRAM_MAX_TEXT:
                await with_retry(bot.send_message, meta.chat_id, f"{head}\n\n{body}", log=log)
            else:
                await with_retry(bot.send_message, meta.chat_id, head, log=log)
                await with_retry(bot.send_message, meta.chat_id, body, log=log)
        except TelegramError as e:
            log.warning("restore failed: %s", type(e).__name__)
            return t("button.restore_failed", lang)
        self.evidence.set_status(eid, RESTORED, user.id)
        self._decided(eid, "restored", user)
        reply = t("button.restored", lang, name=name)
        if record.get("media"):
            reply += "\n" + t("button.restored_media", lang)
        return reply

    async def _remove(self, bot, eid: str, meta, user, name: str, lang: str) -> str:
        record = self.evidence.get(eid)
        problem = await self._delete_problem(bot, meta.chat_id, record.get("time") if record else None)
        if problem:
            return t(f"button.{problem}", lang)
        try:
            await with_retry(bot.delete_message, meta.chat_id, meta.message_id, log=log)
        except BadRequest as e:
            msg = str(e).lower()
            if "not found" in msg:
                self.evidence.set_status(eid, REMOVED, user.id)
                self._decided(eid, "gone", user)
                return t("button.gone", lang)
            log.warning("delete failed: %s", type(e).__name__)
            return t("button.failed", lang)
        self.evidence.set_status(eid, REMOVED, user.id)
        self._decided(eid, "removed", user)
        return t("button.removed", lang, name=name)

    # ---------- commands ----------

    async def report(self, bot, cmd_msg, reporter, lang: str) -> str:
        """/report, kept private: delete the command message at once, flag the
        replied-to message (alert even if severity is low; serious cases are
        auto-removed as usual), then confirm to the reporter. Returns the
        content key of the confirmation."""
        chat = cmd_msg.chat
        try:
            await with_retry(bot.delete_message, chat.id, cmd_msg.message_id, log=log)
        except TelegramError as e:
            log.info("/report command not deleted: %s", type(e).__name__)
        target = cmd_msg.reply_to_message
        if target is None or not (target.text or target.caption):
            key = "report_usage"
        else:
            body = target.text or target.caption
            result = await asyncio.to_thread(functools.partial(classify, body, context="zebegna"))
            outcome = await self.flag(bot, target, result, forced=True)
            key = {SAFE: "report_safe", DUPLICATE: "report_already",
                   UNREACHED: "report_no_admin"}.get(outcome, "report_sent")
        await self._confirm_report(bot, chat.id, reporter, key, lang)
        return key

    async def _confirm_report(self, bot, chat_id: int, reporter, key: str, lang: str) -> None:
        """Privately if the reporter has pressed Start; otherwise a neutral
        line in the group (no names, not a reply) that deletes itself."""
        if reporter is not None and not getattr(reporter, "is_bot", False):
            try:
                await with_retry(bot.send_message, reporter.id, t(key, lang), log=log)
                return
            except (Forbidden, BadRequest):
                pass  # has not started the bot
        try:
            sent = await with_retry(bot.send_message, chat_id,
                                    group_text(GROUP_REPORT_KEY.get(key, key)), log=log)
        except TelegramError as e:
            log.info("/report confirmation not posted: %s", type(e).__name__)
            return
        self._later(self._delete_after(bot, chat_id, sent.message_id, self.report_ttl))

    def _later(self, coro) -> None:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _delete_after(self, bot, chat_id: int, message_id: int, delay: float) -> None:
        await asyncio.sleep(delay)
        try:
            await with_retry(bot.delete_message, chat_id, message_id, log=log)
        except TelegramError as e:
            log.info("could not delete our own message: %s", type(e).__name__)

    async def status_text(self, bot, chat_id: int, lang: str) -> str:
        me = await with_retry(bot.get_chat_member, chat_id, bot.id, log=log)
        admin = me.status == ChatMember.ADMINISTRATOR
        can_delete = admin and bool(getattr(me, "can_delete_messages", False))
        auto = self.auto_remove(chat_id)
        return t("status", lang,
                 protection=t("protection_on" if admin else "protection_off", lang),
                 delete=t("yes" if can_delete else "no", lang),
                 level=t(f"levels.{self.level(chat_id)}", lang),
                 auto=alerts.on_off(auto, lang)
                 + (t("auto_needs_right", lang) if auto and not can_delete else ""))

    def sweep(self) -> None:
        """Drop expired evidence, handoff codes and the alert details of
        evidence that is gone."""
        self.evidence.expire()
        self.handoff.expire()
        for eid in [e for e in self.alert_info if self.evidence.meta(e) is None]:
            self.alert_info.pop(eid, None)
            self.copies.pop(eid, None)


# ---------- handlers ----------

def _guard(context: ContextTypes.DEFAULT_TYPE) -> Guard:
    return context.application.bot_data[GUARD]


def _lang(update: Update) -> str:
    user = update.effective_user
    return admin_lang(user.language_code if user else None)


async def _reply(update: Update, body: str, **kw) -> None:
    await with_retry(update.effective_message.reply_text, body, log=log, **kw)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if _is_group(update.effective_chat):
        await _reply(update, group_text("start_group"))
    else:
        await _reply(update, t("start_private", _lang(update)))


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _reply(update, t("help", _lang(update)))


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = _lang(update)
    if not _is_group(update.effective_chat):
        await _reply(update, t("group_only", lang))
        return
    await _reply(update, await _guard(context).status_text(context.bot, update.effective_chat.id, lang))


async def cmd_report(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = _lang(update)
    if not _is_group(update.effective_chat):
        await _reply(update, t("group_only", lang))
        return
    await _guard(context).report(context.bot, update.effective_message, update.effective_user, lang)


async def _sender_is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    chat, msg = update.effective_chat, update.effective_message
    if msg.sender_chat is not None and msg.sender_chat.id == chat.id:
        return True  # anonymous admin
    user = update.effective_user
    return user is not None and await _guard(context).is_admin(context.bot, chat.id, user.id)


async def cmd_settings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = _lang(update)
    if not _is_group(update.effective_chat):
        await _reply(update, t("group_only", lang))
        return
    if not await _sender_is_admin(update, context):
        await _reply(update, t("admins_only", lang))
        return
    body, keyboard = _guard(context).settings_view(update.effective_chat.id, lang)
    await _reply(update, body, reply_markup=keyboard)


async def on_group_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _guard(context).check_message(context.bot, update.effective_message)


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    parsed = alerts.parse_callback(q.data)
    lang = _lang(update)
    guard = _guard(context)
    if parsed is None:
        await q.answer()
        return
    action, arg = parsed

    if action in (alerts.LEVEL, alerts.TOGGLE):  # /settings buttons, pressed in the group
        chat_id = q.message.chat.id if q.message else None
        valid = arg in (LEVELS if action == alerts.LEVEL else alerts.TOGGLES)
        if not valid or chat_id is None or not await guard.is_admin(context.bot, chat_id, q.from_user.id):
            await q.answer(t("admins_only", lang), show_alert=True)
            return
        if action == alerts.LEVEL:
            guard.levels[chat_id] = arg
        else:
            guard.toggle(chat_id, arg)
        await q.answer(t("settings_saved", lang))
        body, keyboard = guard.settings_view(chat_id, lang)
        try:
            await with_retry(q.edit_message_text, body, reply_markup=keyboard, log=log)
        except BadRequest:
            pass  # "message is not modified"
        return

    reply = await guard.on_action(context.bot, q.from_user, action, arg, lang)
    await q.answer()
    reply, keyboard = reply if isinstance(reply, tuple) else (reply, None)
    if action in alerts.CONFIRM and q.message:
        try:  # the confirmation message turns into the outcome (no buttons left)
            await with_retry(q.edit_message_text, reply, log=log)
            return
        except BadRequest:
            pass
    await with_retry(context.bot.send_message, q.from_user.id, reply, reply_markup=keyboard,
                     reply_to_message_id=q.message.message_id if q.message else None, log=log)


# TimedOut/NetworkError -> one-line WARNING, anything else ERROR; error type only.
on_error = make_error_handler(log)


# ---------- lifecycle ----------

def bot_commands(scope: str, lang: str) -> list[BotCommand]:
    return [BotCommand(c, t(f"commands.{c}", lang)) for c in COMMANDS[scope]]


async def post_init(app: Application) -> None:
    scopes = {"private": BotCommandScopeAllPrivateChats(), "group": BotCommandScopeAllGroupChats(),
              "admin": BotCommandScopeAllChatAdministrators()}
    for lang in LANGS:
        for name, scope in scopes.items():
            await app.bot.set_my_commands(bot_commands(name, lang), scope=scope,
                                          language_code=None if lang == "en" else lang)
    await asyncio.to_thread(classify, "warm up", context="zebegna")

    async def sweep() -> None:
        while True:
            await asyncio.sleep(SWEEP_EVERY)
            app.bot_data[GUARD].sweep()

    app.bot_data["sweeper"] = asyncio.create_task(sweep())


async def post_shutdown(app: Application) -> None:
    guard = app.bot_data[GUARD]
    tasks = [app.bot_data.get("sweeper"), *guard.batch_tasks.values(), *guard.tasks]
    for task in tasks:
        if task:
            task.cancel()


def build_app(token: str, fernet_key: bytes | None = None,
              handoff: HandoffStore | None = None) -> Application:
    app = application_builder(token).post_init(post_init).post_shutdown(post_shutdown).build()
    app.bot_data[GUARD] = Guard(EvidenceStore(fernet_key), handoff if handoff is not None else default_store())
    groups = filters.ChatType.GROUPS
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("report", cmd_report))
    app.add_handler(CommandHandler("settings", cmd_settings))
    app.add_handler(MessageHandler(
        groups & filters.UpdateType.MESSAGES & (filters.TEXT | filters.CAPTION) & ~filters.COMMAND,
        on_group_message))
    app.add_handler(CallbackQueryHandler(on_button, pattern=r"^zb:"))
    app.add_error_handler(on_error)
    return app


def fernet_key_from_env() -> bytes:
    """FERNET_KEY from .env (loaded by require_token); temporary key if missing."""
    return load_key(os.getenv("FERNET_KEY"))


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    token = require_token("ZEBEGNA_TOKEN", "Zebegna")
    app = build_app(token, fernet_key_from_env())
    print("Zebegna bot running (long polling). Press Ctrl+C to stop.")
    app.run_polling(allowed_updates=ALLOWED_UPDATES)


if __name__ == "__main__":
    main()
