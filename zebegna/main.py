"""Zebegna bot entry point (M0: replies hello to /start)."""

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

from shared.botutil import require_token
from shared.content import text


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(text("start"))


def main() -> None:
    token = require_token("ZEBEGNA_TOKEN", "Zebegna")
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    print("Zebegna bot running (long polling). Press Ctrl+C to stop.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
