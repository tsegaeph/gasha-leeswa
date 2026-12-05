"""Gasha bot (@QIMEMBot): recipe-bot disguise, secret menu, forward → summary.

Language first: on /start, /random or the first message, a new user is asked
for her language (አማርኛ / English); every screen after that is in her choice,
which is kept in memory only. "🌐 ቋንቋ / Language" in the recipe menu changes it.

Run: .venv/bin/python -m gasha.main

After every summary: [📄 Evidence report] [🤝 Get support] [🧹 Clear]
(gasha/support.py). /start <code> redeems a Zebegna handoff link: the saved
message is loaded as one item (summary only, never its text).

Privacy: sessions live in memory only. Forwarded text is kept in the session
(memory only) for her evidence report and is dropped on /clear or after 30
minutes; it is never logged or written to disk. Evidence PDFs are built in
memory, sent, and dropped. The secret word is never logged.

Contact consent (🤝 Get support): her @username or phone number is read
only if she chooses to share it; the message with a typed or shared number
is deleted from the chat at once (like the secret word), the number is kept
in the check-in (memory only) and sent only in the referral's "contact"
field. Never in the PDF, never in logs.
"""

from __future__ import annotations

import asyncio
import functools
import logging
from datetime import datetime, timezone

from telegram import (BotCommand, InlineKeyboardButton, InlineKeyboardMarkup,
                      Message, ReplyKeyboardRemove, Update)
from telegram.error import TelegramError
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)

from engine.classify import classify
from gasha import disguise, flows, referral, support
from gasha.report import ReportItem, build_pdf
from gasha.session import BATCH_WAIT, Session, SessionStore
from shared.botutil import (application_builder, make_error_handler, require_secret,
                            require_token, with_retry)
from shared.content import LANGS, text
from shared.handoff import HandoffStore, default_store

log = logging.getLogger("gasha")

SWEEP_EVERY = 60  # seconds between inactivity sweeps
DELETE_CHUNK = 100  # Telegram's limit for deleteMessages

STORE = "store"
SECRET = "secret"
HANDOFF = "handoff"  # Zebegna -> Gasha one-time codes
ROUTES = "routes"  # ref -> her chat, for caseworker replies (support.RefRoutes)
REFERRAL = "referral"  # options for gasha.referral: base_url, transport, backoff
REPORT_FILENAME = "recipe_notes.pdf"  # neutral name: the disguise holds in her files


# ---------- helpers ----------

def _store(context: ContextTypes.DEFAULT_TYPE) -> SessionStore:
    return context.application.bot_data[STORE]


def _routes(bot_data: dict) -> support.RefRoutes:
    return bot_data.setdefault(ROUTES, support.RefRoutes())


def _chosen(context: ContextTypes.DEFAULT_TYPE, s: Session) -> str | None:
    """Her language choice, or None if she has not chosen yet."""
    return _store(context).lang_of(s.chat_id)


def _lang(context: ContextTypes.DEFAULT_TYPE, s: Session, update: Update) -> str:
    """Her chosen language; before she chooses, Telegram's app language."""
    user = update.effective_user
    return disguise.disguise_lang(_chosen(context, s), user.language_code if user else None)


LANG_MENU = "langmenu"  # callback: show the language question again


def recipe_keyboard(lang: str) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(disguise.recipe_title(k, lang), callback_data=f"recipe:{k}")]
            for k in disguise.RECIPE_KEYS]
    rows.append([InlineKeyboardButton(text("random_button", lang), callback_data="random")])
    rows.append([InlineKeyboardButton(text("lang_change_button", lang), callback_data=LANG_MENU)])
    return InlineKeyboardMarkup(rows)


def lang_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(text("lang_button", l), callback_data=f"lang:{l}")
                                  for l in LANGS]])


def done_keyboard(lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(text("done_button", lang), callback_data="done")]])


async def send(context: ContextTypes.DEFAULT_TYPE, s: Session, body: str, **kw) -> Message:
    """Send a message and track its id for /clear."""
    msg = await with_retry(context.bot.send_message, s.chat_id, body, log=log, **kw)
    s.track(msg.message_id)
    if _store(context).peek(s.chat_id) is not s:  # wiped (/clear) while sending
        await delete_all(context, s.chat_id, [msg.message_id])
    return msg


async def delete_all(context: ContextTypes.DEFAULT_TYPE, chat_id: int, ids: list[int]) -> None:
    """Best-effort delete (bots may delete private messages < 48 h old)."""
    for i in range(0, len(ids), DELETE_CHUNK):
        try:
            await context.bot.delete_messages(chat_id, ids[i:i + DELETE_CHUNK])
        except TelegramError as e:
            log.warning("delete_messages failed: %s", type(e).__name__)


async def delete_secret_word(context: ContextTypes.DEFAULT_TYPE, s: Session, message_id: int,
                             what: str = "secret-word") -> bool:
    """Delete her message that held the secret word (or her phone number).
    Returns True if deleted; on failure it stays tracked, so /clear tries again."""
    try:
        await with_retry(context.bot.delete_message, s.chat_id, message_id, log=log)
    except TelegramError as e:
        log.warning("%s message not deleted: %s", what, type(e).__name__)
        return False
    if message_id in s.message_ids:
        s.message_ids.remove(message_id)
    return True


async def ask_language(context: ContextTypes.DEFAULT_TYPE, s: Session) -> None:
    """The language question (both languages) with [አማርኛ] [English]."""
    await send(context, s, flows.choose_lang(), reply_markup=lang_keyboard())


async def open_menu(context: ContextTypes.DEFAULT_TYPE, s: Session, lang: str) -> None:
    """After the secret word (language known): the first time in a session a
    warm welcome, then "Before you start"; later just the short menu."""
    if not s.intro_seen:
        s.intro_seen = True
        await send(context, s, flows.welcome(lang))
        await send(context, s, flows.intro(lang))
    else:
        await send(context, s, text("menu", lang))
    await show_handoff(context, s, lang)


async def show_handoff(context: ContextTypes.DEFAULT_TYPE, s: Session, lang: str) -> None:
    """The summary of a message saved by Zebegna (if a handoff code was just
    redeemed): what it was about, never its words."""
    if s.handoff_waiting:
        results, s.handoff_waiting = list(s.handoff_waiting), []
        await send_results(context, s, results, lang, header=text("handoff_loaded", lang))


# ---------- disguise commands ----------

def _parse_time(value) -> datetime:
    try:
        dt = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        dt = None
    return dt or datetime.now(timezone.utc)


def redeem_handoff(context: ContextTypes.DEFAULT_TYPE, s: Session, code: str | None) -> bool:
    """/start <code>: a valid, unused Zebegna code opens the real menu and
    loads the saved message as one item (result + fingerprint, no text)."""
    entry = context.application.bot_data[HANDOFF].redeem_entry(code)
    if entry is None or not entry.item or not entry.item.get("result"):
        return False
    item = entry.item
    s.unlocked = True
    s.evidence.append(ReportItem(_parse_time(item.get("time")), None, item["result"],
                                 digest=item.get("sha256")))
    s.handoff_waiting.append(item["result"])
    return True


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    s = _store(context).get(update.effective_chat.id)
    s.track(update.effective_message.message_id)
    args = getattr(context, "args", None) or []
    if args and redeem_handoff(context, s, args[0]):
        if _chosen(context, s) is None:
            await ask_language(context, s)  # welcome, intro and summary follow her choice
        else:
            await open_menu(context, s, _lang(context, s, update))
        return
    if _chosen(context, s) is None:
        await ask_language(context, s)
        return
    lang = _lang(context, s, update)
    await send(context, s, text("recipe_menu", lang), reply_markup=recipe_keyboard(lang))


async def cmd_random(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    s = _store(context).get(update.effective_chat.id)
    s.track(update.effective_message.message_id)
    if _chosen(context, s) is None:
        await ask_language(context, s)
        return
    await send(context, s, disguise.random_recipe(_lang(context, s, update)))


async def cmd_clear(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """The exit: delete every tracked message, wipe the session, show a recipe."""
    s = _store(context).get(update.effective_chat.id)
    s.track(update.effective_message.message_id)
    await clear_chat(context, s, _lang(context, s, update))


async def clear_chat(context: ContextTypes.DEFAULT_TYPE, s: Session, lang: str) -> None:
    """/clear and the 🧹 Clear button: delete every tracked message, forget
    the session and her referral refs, answer with a recipe."""
    store = _store(context)
    chat_id = s.chat_id
    ids = list(s.message_ids)
    store.wipe(chat_id)
    _routes(context.application.bot_data).remove_chat(chat_id)
    await delete_all(context, chat_id, ids)
    await with_retry(context.bot.send_message, chat_id,
                     disguise.random_recipe(lang) + "\n\n" + text("cleared", lang),
                     reply_markup=ReplyKeyboardRemove(), log=log)  # the phone keyboard, if shown


# ---------- messages ----------

async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    store = _store(context)
    msg = update.effective_message
    s = store.get(update.effective_chat.id)
    s.track(msg.message_id)
    forwarded = getattr(msg, "forward_origin", None) is not None
    if s.unlocked and s.checkin is not None and s.checkin.step == support.PHONE and not forwarded:
        await on_phone_input(update, context, s)
        return
    body = msg.text or msg.caption
    action = disguise.route(body, context.application.bot_data[SECRET], s.unlocked,
                            forwarded=forwarded)

    if action == disguise.UNLOCK:
        s.unlocked = True
        # Delete her secret-word message at once, so it is not left on screen
        # (bots may delete incoming private messages < 48 h old; best effort).
        await delete_secret_word(context, s, msg.message_id)
        if _chosen(context, s) is None:
            await ask_language(context, s)  # welcome follows her choice
        else:
            await open_menu(context, s, _lang(context, s, update))
        return

    if action == disguise.RECIPE:
        if _chosen(context, s) is None:
            await ask_language(context, s)  # first message from a new user
        else:
            await send(context, s, disguise.random_recipe(_lang(context, s, update)))
        return

    # COLLECT: classify now, keep only the result, never the text.
    if not body:
        return  # sticker / photo without caption: nothing to analyse
    # context="gasha": she forwarded it, so it was unwanted (sensitive mode).
    result = await asyncio.to_thread(functools.partial(classify, body, context="gasha"))
    if store.peek(s.chat_id) is not s:
        return  # wiped meanwhile
    s.add_result(result, ReportItem(received_time(msg), body, result))
    if not s.ack_sent:
        s.ack_sent = True
        lang = _lang(context, s, update)
        await send(context, s, text("ack", lang), reply_markup=done_keyboard(lang))
    schedule_summary(context, s, update)


def received_time(msg) -> datetime:
    """When the forwarded message was first sent (else when it reached us)."""
    origin = getattr(msg, "forward_origin", None)
    dt = getattr(origin, "date", None) or getattr(msg, "date", None)
    return dt if isinstance(dt, datetime) else datetime.now(timezone.utc)


def schedule_summary(context: ContextTypes.DEFAULT_TYPE, s: Session, update: Update) -> None:
    """(Re)start the 4-second quiet timer."""
    s.cancel_timer()
    lang = _lang(context, s, update)

    async def later() -> None:
        await asyncio.sleep(BATCH_WAIT)
        s.timer = None
        await send_summary(context, s, lang)

    s.timer = asyncio.create_task(later())


async def send_summary(context: ContextTypes.DEFAULT_TYPE, s: Session, lang: str) -> None:
    if _store(context).peek(s.chat_id) is not s or not s.pending:
        return
    await send_results(context, s, s.take_pending(), lang)


async def send_results(context: ContextTypes.DEFAULT_TYPE, s: Session, results: list[dict],
                       lang: str, header: str | None = None) -> None:
    """Summary, then guidance with [📄 Evidence report] [🤝 Get support] [🧹 Clear]."""
    summary = flows.build_summary(results, lang)
    await send(context, s, f"{header}\n\n{summary}" if header else summary)
    await send(context, s, flows.build_guidance(results, lang),
               reply_markup=support.actions_keyboard(lang))


# ---------- buttons ----------

async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    s = _store(context).get(update.effective_chat.id)
    data = q.data or ""
    lang = _lang(context, s, update)

    if data.startswith("recipe:") and data[7:] in disguise.RECIPE_KEYS:
        await q.answer()
        await send(context, s, disguise.recipe(data[7:], lang))
    elif data == "random":
        await q.answer()
        await send(context, s, disguise.random_recipe(lang))
    elif data.startswith("lang:") and data[5:] in LANGS:
        await q.answer()
        await on_language(context, s, q, data[5:])
    elif data == LANG_MENU:
        await q.answer()
        await ask_language(context, s)
    elif data == "done" and s.unlocked:
        if not s.pending:
            await q.answer(text("nothing_pending", lang))
            return
        await q.answer()
        s.cancel_timer()
        await send_summary(context, s, lang)
    elif not s.unlocked:
        await q.answer()  # stale real-menu button after /clear or expiry: stay a recipe bot
    elif data == support.ACT_CLEAR:
        await q.answer()
        await clear_chat(context, s, lang)
    elif data == support.ACT_REPORT:
        await q.answer()
        if not s.evidence:
            await send(context, s, text("evidence.nothing", lang))
        else:
            await send(context, s, text("evidence.ask", lang), reply_markup=support.evidence_keyboard(lang))
    elif data in (support.EV_TEXT, support.EV_HASH, support.EV_NO):
        await q.answer()
        await on_evidence_choice(context, s, q, data, lang)
    elif data == support.ACT_SUPPORT:
        await q.answer()
        s.checkin = support.Checkin()
        body, kb = support.question(s.checkin, lang)
        await send(context, s, body, reply_markup=kb)
    elif data.startswith(support.SUP):
        await on_checkin(context, s, q, data, lang)
    else:
        await q.answer()


# ---------- evidence report ----------

async def on_evidence_choice(context: ContextTypes.DEFAULT_TYPE, s: Session, q, data: str,
                             lang: str) -> None:
    """Build the PDF in memory, send it under a neutral name, keep nothing."""
    if data == support.EV_NO:
        await with_retry(q.edit_message_text, text("evidence.cancelled", lang), log=log)
        return
    if not s.evidence:
        await with_retry(q.edit_message_text, text("evidence.nothing", lang), log=log)
        return
    await with_retry(q.edit_message_text, text("evidence.making", lang), log=log)
    items = list(s.evidence)
    try:
        pdf = await asyncio.to_thread(build_pdf, items, include_text=data == support.EV_TEXT)
    except Exception as e:  # noqa: BLE001 - tell her kindly; log the type only
        log.error("evidence PDF failed: %s", type(e).__name__)
        await send(context, s, text("evidence.failed", lang))
        return
    await send_document(context, s, pdf, text("evidence.caption", lang))
    del pdf  # nothing kept


async def send_document(context: ContextTypes.DEFAULT_TYPE, s: Session, pdf: bytes,
                        caption: str) -> None:
    msg = await with_retry(context.bot.send_document, s.chat_id, pdf, filename=REPORT_FILENAME,
                           caption=caption, log=log)
    s.track(msg.message_id)
    if _store(context).peek(s.chat_id) is not s:  # wiped (/clear) while sending
        await delete_all(context, s.chat_id, [msg.message_id])


# ---------- support check-in and referral ----------

async def on_checkin(context: ContextTypes.DEFAULT_TYPE, s: Session, q, data: str, lang: str) -> None:
    c = s.checkin
    if c is None:
        await q.answer(text("actions.expired", lang))
        return
    if data == support.RETRY:
        if c.step != support.FAILED or c.request is None:
            await q.answer(text("actions.expired", lang))
            return
        await q.answer()
        c.step = support.SENDING
        await with_retry(q.edit_message_text, text("support.sending", lang), log=log)
        await deliver_referral(context, s, lang)
        return
    if c.step in (support.SENDING,):
        await q.answer()
        return
    was_phone = c.step == support.PHONE
    user = getattr(q, "from_user", None)
    outcome = support.answer(c, data, has_evidence=bool(s.evidence),
                             username=getattr(user, "username", None))
    if outcome == support.STALE:
        await q.answer(text("actions.expired", lang))
        return
    await q.answer()
    if outcome == support.DECLINED:
        s.checkin = None  # her answers (and any contact) are dropped: nothing is sent
        await with_retry(q.edit_message_text, text("support.declined", lang), log=log)
        if was_phone:  # take the phone keyboard away
            await send(context, s, text("support.declined", lang), reply_markup=ReplyKeyboardRemove())
        return
    if outcome == support.SEND:
        await with_retry(q.edit_message_text, text("support.sending", lang), log=log)
        await deliver_referral(context, s, lang)
        return
    if outcome == support.ASK_PHONE:  # a reply keyboard needs a new message
        await with_retry(q.edit_message_text, text("support.phone_chosen", lang), log=log)
        body, kb = support.question(c, lang)
        await send(context, s, body, reply_markup=kb)
        return
    body, kb = support.question(c, lang, s.results())
    if outcome == support.DANGER_NOW:  # police 991 first, then go on
        await with_retry(q.edit_message_text, text("support.danger_now", lang), log=log)
        await send(context, s, body, reply_markup=kb)
    else:
        await with_retry(q.edit_message_text, body, reply_markup=kb, log=log)


async def on_phone_input(update: Update, context: ContextTypes.DEFAULT_TYPE, s: Session) -> None:
    """Her answer at the phone step: a shared contact, a typed number, or a
    reply-keyboard button. The message is deleted at once (it may hold her
    number); the number is never logged."""
    msg = update.effective_message
    lang = _lang(context, s, update)
    contact = getattr(msg, "contact", None)
    raw = getattr(contact, "phone_number", None) if contact is not None else msg.text
    await delete_secret_word(context, s, msg.message_id, what="phone-number")
    c = s.checkin
    outcome = support.phone_input(c, raw, lang)
    raw = None  # noqa: F841 - nothing kept but the check-in's copy
    if outcome == support.DECLINED:
        s.checkin = None
        await send(context, s, text("support.declined", lang), reply_markup=ReplyKeyboardRemove())
        return
    if outcome == support.PHONE_INVALID:
        await send(context, s, text("support.phone_invalid", lang), reply_markup=support.phone_keyboard(lang))
        return
    key = "support.phone_ok" if outcome == support.PHONE_OK else "support.phone_gasha_instead"
    await send(context, s, text(key, lang), reply_markup=ReplyKeyboardRemove())
    body, kb = support.question(c, lang)
    await send(context, s, body, reply_markup=kb)


def _referral_opts(context: ContextTypes.DEFAULT_TYPE) -> dict:
    return dict(context.application.bot_data.get(REFERRAL) or {})


async def deliver_referral(context: ContextTypes.DEFAULT_TYPE, s: Session, lang: str) -> None:
    """Send the referral (both consents given). Dashboard down: tell her
    kindly with EWLA 7711 / police 991 and keep her answers for 🔁 Try again.
    Then, with evidence consent, upload the PDF; if that fails the referral
    still counts and she is told."""
    c = s.checkin
    if c.request is None:
        c.request = referral.build_request(
            s.results(), c.need, c.urgency, support.WINDOWS[c.window], contact=c.contact,
            referral_consent=True, evidence_consent=c.share_evidence,
            evidence_shared=c.share_evidence, ref=referral.new_ref())
    req = c.request
    opts = _referral_opts(context)
    try:
        await referral.send_request(req, **opts)
    except (referral.ReferralError, ValueError) as e:
        log.warning("referral not delivered: %s", type(e).__name__)  # type only: never the request
        c.step = support.FAILED  # answers kept for Try again
        if _store(context).peek(s.chat_id) is s:
            await send(context, s, text("support.down", lang), reply_markup=support.retry_keyboard(lang))
        return
    ref = req["ref"]
    if _store(context).peek(s.chat_id) is not s:
        return  # wiped (/clear) while sending: the request went, she chose to forget it
    _routes(context.application.bot_data).add(ref, s.chat_id, lang)
    lines = [support.sent_text(c, ref, lang)]
    if c.share_evidence and s.evidence:
        try:
            pdf = await asyncio.to_thread(build_pdf, list(s.evidence), include_text=True)
            await referral.upload_evidence(ref, pdf, **opts)
            lines.append(text("support.evidence_shared", lang))
        except Exception as e:  # noqa: BLE001 - the referral still counts
            log.warning("evidence upload failed: %s", type(e).__name__)
            lines.append(text("support.evidence_failed", lang))
        pdf = None  # nothing kept
    s.checkin = None
    await send(context, s, "\n\n".join(lines))


# ---------- caseworker replies (the dashboard will call this) ----------

async def deliver_caseworker_message(app: Application, ref: str, message: str) -> bool:
    """Send a caseworker's message to the woman behind `ref`, in her
    language: "💬 Message about your request <ref>:" + the message.
    False if the ref is unknown, expired or removed by /clear (or the send fails)."""
    route = _routes(app.bot_data).get(ref)
    if route is None:
        return False
    store: SessionStore = app.bot_data[STORE]
    lang = store.lang_of(route.chat_id) or route.lang
    try:
        msg = await with_retry(app.bot.send_message, route.chat_id,
                               text("caseworker_message", lang, ref=ref, text=message), log=log)
    except TelegramError as e:
        log.warning("caseworker message not delivered: %s", type(e).__name__)
        return False
    s = store.peek(route.chat_id)
    if s is not None:
        s.track(msg.message_id)  # /clear deletes it too
    return True


async def on_language(context: ContextTypes.DEFAULT_TYPE, s: Session, q, lang: str) -> None:
    """She picked a language: remember it (memory only), turn the question
    into the next screen in that language. Unlocked: the welcome and "Before
    you start" (first time in this session) or the menu; otherwise the
    recipe menu."""
    _store(context).set_lang(s.chat_id, lang)
    if s.unlocked and not s.intro_seen:
        s.intro_seen = True
        await with_retry(q.edit_message_text, flows.welcome(lang), log=log)
        await send(context, s, flows.intro(lang))
        await show_handoff(context, s, lang)
    elif s.unlocked:
        await with_retry(q.edit_message_text, text("menu", lang), log=log)
        await show_handoff(context, s, lang)
    else:
        await with_retry(q.edit_message_text, text("recipe_menu", lang),
                         reply_markup=recipe_keyboard(lang), log=log)


# TimedOut/NetworkError -> one-line WARNING, anything else ERROR; error type only,
# never the update (it may contain her messages).
on_error = make_error_handler(log)


# ---------- lifecycle ----------

async def post_init(app: Application) -> None:
    for lang in LANGS:
        cmds = [BotCommand(c, d) for c, d in disguise.commands(lang)]
        await app.bot.set_my_commands(cmds, language_code=None if lang == "en" else lang)
    await asyncio.to_thread(classify, "warm up", context="gasha")  # load word lists / model once

    async def sweep() -> None:
        while True:
            await asyncio.sleep(SWEEP_EVERY)
            app.bot_data[STORE].expire()
            _routes(app.bot_data).expire()

    app.bot_data["sweeper"] = asyncio.create_task(sweep())


async def post_shutdown(app: Application) -> None:
    task = app.bot_data.get("sweeper")
    if task:
        task.cancel()


ALLOWED_UPDATES = [Update.MESSAGE, Update.CALLBACK_QUERY]


def build_app(token: str, secret: str, handoff: HandoffStore | None = None,
              dashboard_url: str | None = None) -> Application:
    app = application_builder(token).post_init(post_init).post_shutdown(post_shutdown).build()
    app.bot_data[STORE] = SessionStore()
    app.bot_data[ROUTES] = support.RefRoutes()
    app.bot_data[REFERRAL] = {"base_url": dashboard_url}  # None -> DASHBOARD_URL / .env
    app.bot_data[SECRET] = disguise.parse_secrets(secret)  # folded; never logged
    app.bot_data[HANDOFF] = handoff if handoff is not None else default_store()
    private = filters.ChatType.PRIVATE
    app.add_handler(CommandHandler("start", cmd_start, filters=private))
    app.add_handler(CommandHandler("random", cmd_random, filters=private))
    app.add_handler(CommandHandler("clear", cmd_clear, filters=private))
    app.add_handler(MessageHandler(private & ~filters.COMMAND, on_message))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_error_handler(on_error)
    return app


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    token = require_token("GASHA_TOKEN", "Gasha")
    secret = require_secret()
    app = build_app(token, secret)
    print("Gasha bot running (long polling). Press Ctrl+C to stop.")
    app.run_polling(allowed_updates=ALLOWED_UPDATES)


if __name__ == "__main__":
    main()
