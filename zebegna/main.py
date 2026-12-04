"""Zebegna bot entry point (M0: replies hello to /start)."""

import logging

from telegram import Update
from telegram.ext import CommandHandler, ContextTypes

from shared.botutil import application_builder, make_error_handler, require_token, with_retry
from shared.content import text

log = logging.getLogger("zebegna")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await with_retry(update.message.reply_text, text("start"), log=log)


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    token = require_token("ZEBEGNA_TOKEN", "Zebegna")
    app = application_builder(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_error_handler(make_error_handler(log))
    print("Zebegna bot running (long polling). Press Ctrl+C to stop.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
