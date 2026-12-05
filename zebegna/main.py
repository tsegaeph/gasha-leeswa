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
  [↩️ Restore] [✅ Keep removed] [💜 Send support]. Restore re-posts the saved
  text as the bot (Telegram bots cannot un-delete). Without the Delete
  Messages right, or for messages over 48 h old, it falls back to alert-only
  and says so in the alert.
- Unsure cases stay in the group: [🗑 Remove] [✅ Keep] [💜 Send support].
- Every alert also has [👁 Show text] (admins of that group only): the text
  is sent privately to that admin with the trigger words in bold and the
  rule names in plain words (am + en), and deleted after 60 seconds.
- /report is private: the command is deleted at once and the reporter gets a
  private confirmation (or a neutral group line that deletes itself).

Message text is never logged or written to disk.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import os
import time
from datetime import datetime

from telegram import (BotCommand, BotCommandScopeAllChatAdministrators,
                      BotCommandScopeAllGroupChats, BotCommandScopeAllPrivateChats,
                      ChatMember, Update)
from telegram.constants import ChatType
from telegram.error import BadRequest, Forbidden, TelegramError
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)

from engine.classify import classify
from shared.botutil import application_builder, make_error_handler, require_token, with_retry
from shared.content import LANGS
from shared.handoff import HandoffStore, default_store, link as handoff_link
from zebegna import alerts
from zebegna.alerts import admin_lang, group_text, t
from zebegna.evidence import (AUTO_REMOVED, KEPT, PENDING, REMOVED, RESTORED, EvidenceStore,
                              load_key)
from zebegna.moderation import (DEFAULT_AUTO_REMOVE, DEFAULT_LEVEL, DEFAULT_REMOVED_NOTE, LEVELS,
                                RATE_WINDOW, AlertLimiter, Cooldown, message_link,
                                remove_problem, should_alert, should_auto_remove)

log = logging.getLogger("zebegna")

GUARD = "guard"
SWEEP_EVERY = 600  # seconds between evidence / handoff expiry sweeps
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
        self.show_ttl = float(alerts.SHOW_SECONDS)
        self.removed_notice = Cooldown(every=REMOVED_NOTE_EVERY)
        # Per-group settings (wiped on restart).
        self.levels: dict[int, str] = {}  # chat id -> alert level
        self.auto_removes: dict[int, bool] = {}  # chat id -> auto-remove serious cases
        self.removed_notes: dict[int, bool] = {}  # chat id -> neutral line after a removal
        self.batches: dict[int, list[tuple[str, str | None]]] = {}  # chat id -> [(eid, link)]
        self.batch_tasks: dict[int, asyncio.Task] = {}
        self.tasks: set[asyncio.Task] = set()  # delayed deletions of our own group lines

    def level(self, chat_id: int) -> str:
        return self.levels.get(chat_id, DEFAULT_LEVEL)

    def auto_remove(self, chat_id: int) -> bool:
        return self.auto_removes.get(chat_id, DEFAULT_AUTO_REMOVE)

    def removed_note(self, chat_id: int) -> bool:
        return self.removed_notes.get(chat_id, DEFAULT_REMOVED_NOTE)

    def toggle(self, chat_id: int, name: str) -> bool:
        """Flip a /settings toggle ("auto" or "note"); return the new value."""
        if name == "auto":
            self.auto_removes[chat_id] = value = not self.auto_remove(chat_id)
        elif name == "note":
            self.removed_notes[chat_id] = value = not self.removed_note(chat_id)
        else:
            raise ValueError(name)
        return value

    def settings_view(self, chat_id: int, lang: str):
        """(text, keyboard) of the /settings message for this group."""
        level, auto, note = self.level(chat_id), self.auto_remove(chat_id), self.removed_note(chat_id)
        return (alerts.settings_text(level, auto, note, lang),
                alerts.settings_keyboard(LEVELS, level, auto, note, lang))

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
        eid = self.evidence.add(
            text=msg.text or msg.caption or "", sender_id=sender.id if sender else None,
            sender_username=sender.username if sender else None, chat_id=chat.id,
            chat_title=chat.title, message_id=msg.message_id, sent_at=msg.date, result=result,
            media=not msg.text)
        link = message_link(chat.id, getattr(chat, "username", None), msg.message_id)

        removed, problem = False, None
        if self.auto_remove(chat.id) and should_auto_remove(result):
            problem = await self._auto_remove(bot, eid, chat.id, msg.message_id, msg.date)
            removed = problem is None
            if removed:
                await self.post_removed_note(bot, chat.id)
        log.info("flagged a message in a group: %s %s%s", result["severity"], result["gbv_types"],
                 " (removed automatically)" if removed else "")

        if self.limiter.submit(chat.id) == AlertLimiter.BATCH:
            self.batches.setdefault(chat.id, []).append((eid, link))
            if chat.id not in self.batch_tasks:
                self.batch_tasks[chat.id] = asyncio.create_task(self._flush_later(bot, chat.id))
            return BATCHED

        async def send(admin_id: int, lang: str):
            return await with_retry(
                bot.send_message, admin_id,
                alerts.alert_text(result, chat.title, link, lang, reported=forced,
                                  removed=removed, auto_problem=problem),
                reply_markup=alerts.alert_keyboard(eid, lang, removed=removed), log=log)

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
        queued = [(eid, link) for eid, link in self.batches.pop(chat_id, [])
                  if self.evidence.meta(eid) is not None]
        if not queued:
            return 0
        records = {eid: self.evidence.get(eid) for eid, _ in queued}
        title = next(iter(records.values()))["group"]["title"]
        reached = 0
        for i in range(0, len(queued), alerts.BATCH_MAX):
            chunk = queued[i:i + alerts.BATCH_MAX]
            removed = {eid: self.evidence.meta(eid).status == AUTO_REMOVED for eid, _ in chunk}
            items = [(records[eid]["result"], link, removed[eid]) for eid, link in chunk]
            rows = [(eid, removed[eid]) for eid, _ in chunk]

            async def send(admin_id: int, lang: str, items=items, rows=rows):
                return await with_retry(bot.send_message, admin_id,
                                        alerts.batch_text(items, title, lang),
                                        reply_markup=alerts.batch_keyboard(rows, lang), log=log)

            reached = max(reached, await self._to_admins(bot, chat_id, send))
        if reached == 0:
            await self.post_notice(bot, chat_id)
        return reached

    # ---------- buttons ----------

    async def is_admin(self, bot, chat_id: int, user_id: int) -> bool:
        try:
            member = await with_retry(bot.get_chat_member, chat_id, user_id, log=log)
        except BadRequest:
            return False
        return member.status in ADMIN_STATUSES

    async def on_action(self, bot, user, action: str, eid: str, lang: str) -> str | None:
        """An alert button pressed by `user`. Returns the reply text, or None
        when the answer was already sent (Show text)."""
        meta = self.evidence.meta(eid)
        if meta is None:
            return t("button.expired", lang)
        if not await self.is_admin(bot, meta.chat_id, user.id):
            return t("button.not_admin", lang)
        name = user.first_name or str(user.id)

        def already() -> str:
            return t("button.already", lang, status=t(f"reviewed.{meta.status}", lang))

        if action == alerts.KEEP:
            if meta.status != PENDING:
                return already()
            self.evidence.set_status(eid, KEPT, user.id)
            return t("button.kept", lang, name=name)

        if action == alerts.REMOVE:
            if meta.status in (REMOVED, AUTO_REMOVED, RESTORED):
                return already()
            return await self._remove(bot, eid, meta, user, name, lang)

        if action == alerts.KEEP_REMOVED:
            if meta.status == AUTO_REMOVED:
                self.evidence.set_status(eid, REMOVED, user.id)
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
            code = self.handoff.create(eid)
            return t("button.support", lang, link=handoff_link(code))

        if action == alerts.SHOW:
            return await self._show_text(bot, eid, user, lang)
        return t("button.expired", lang)

    async def _show_text(self, bot, eid: str, user, lang: str) -> str | None:
        """Send the flagged text privately to this admin (trigger words in
        bold, rule names in am + en), then delete it after `show_ttl` s."""
        record = self.evidence.get(eid)
        if record is None:
            return t("button.expired", lang)
        body = record["text"]
        # Spans only; the stored result keeps the reasons the alert was based on.
        fresh = await asyncio.to_thread(
            functools.partial(classify, body, context="zebegna", highlights=True))
        reasons = (record.get("result") or {}).get("reasons") or fresh["reasons"]
        html_text = alerts.show_text(body, fresh.get("highlights"), reasons,
                                     (record.get("group") or {}).get("title"), lang)
        try:
            sent = await with_retry(bot.send_message, user.id, html_text, parse_mode="HTML", log=log)
        except TelegramError as e:
            log.info("show text not sent: %s", type(e).__name__)
            return t("show.failed", lang)
        self._later(self._delete_after(bot, user.id, sent.message_id, self.show_ttl))
        return None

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
                return t("button.gone", lang)
            log.warning("delete failed: %s", type(e).__name__)
            return t("button.failed", lang)
        self.evidence.set_status(eid, REMOVED, user.id)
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
        self.evidence.expire()
        self.handoff.expire()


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
    if reply is None:  # Show text: already sent privately
        await q.answer(t("show.toast", lang, seconds=alerts.SHOW_SECONDS))
        return
    await q.answer()
    await with_retry(context.bot.send_message, q.from_user.id, reply,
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
