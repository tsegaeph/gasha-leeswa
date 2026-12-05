"""Gasha bot (@QIMEMBot): recipe-bot disguise, secret menu, forward → summary.

Language first: on /start, /random or the first message, a new user is asked
for her language (አማርኛ / English); every screen after that is in her choice,
which is kept in memory only. "🌐 ቋንቋ / Language" in the recipe menu changes it.

Run: .venv/bin/python -m gasha.main

Privacy: sessions live in memory only; message text is classified on arrival
and dropped, never logged or written to disk. The secret word is never logged.
"""

from __future__ import annotations

import asyncio
import functools
import logging

from telegram import (BotCommand, InlineKeyboardButton, InlineKeyboardMarkup,
                      Message, Update)
from telegram.error import TelegramError
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)

from engine.classify import classify
from gasha import disguise, flows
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
HANDOFF = "handoff"  # Zebegna -> Gasha codes (read on Dec 5)


# ---------- helpers ----------

def _store(context: ContextTypes.DEFAULT_TYPE) -> SessionStore:
    return context.application.bot_data[STORE]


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


async def delete_secret_word(context: ContextTypes.DEFAULT_TYPE, s: Session, message_id: int) -> bool:
    """Delete the message that held the secret word. Returns True if deleted;
    on failure it stays tracked, so /clear tries again."""
    try:
        await with_retry(context.bot.delete_message, s.chat_id, message_id, log=log)
    except TelegramError as e:
        log.warning("secret-word message not deleted: %s", type(e).__name__)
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


# ---------- disguise commands ----------

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    s = _store(context).get(update.effective_chat.id)
    s.track(update.effective_message.message_id)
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
    store = _store(context)
    chat_id = update.effective_chat.id
    s = store.get(chat_id)
    s.track(update.effective_message.message_id)
    lang = _lang(context, s, update)
    ids = list(s.message_ids)
    store.wipe(chat_id)
    await delete_all(context, chat_id, ids)
    await with_retry(context.bot.send_message, chat_id,
                     disguise.random_recipe(lang) + "\n\n" + text("cleared", lang), log=log)


# ---------- messages ----------

async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    store = _store(context)
    msg = update.effective_message
    s = store.get(update.effective_chat.id)
    s.track(msg.message_id)
    body = msg.text or msg.caption
    action = disguise.route(body, context.application.bot_data[SECRET], s.unlocked,
                            forwarded=msg.forward_origin is not None)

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
    s.add_result(result)
    if not s.ack_sent:
        s.ack_sent = True
        lang = _lang(context, s, update)
        await send(context, s, text("ack", lang), reply_markup=done_keyboard(lang))
    schedule_summary(context, s, update)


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
    results = s.take_pending()
    await send(context, s, flows.build_summary(results, lang))
    await send(context, s, flows.build_guidance(results, lang))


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
    else:
        await q.answer()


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
    elif s.unlocked:
        await with_retry(q.edit_message_text, text("menu", lang), log=log)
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

    app.bot_data["sweeper"] = asyncio.create_task(sweep())


async def post_shutdown(app: Application) -> None:
    task = app.bot_data.get("sweeper")
    if task:
        task.cancel()


ALLOWED_UPDATES = [Update.MESSAGE, Update.CALLBACK_QUERY]


def build_app(token: str, secret: str, handoff: HandoffStore | None = None) -> Application:
    app = application_builder(token).post_init(post_init).post_shutdown(post_shutdown).build()
    app.bot_data[STORE] = SessionStore()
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
