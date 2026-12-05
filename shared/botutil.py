"""Small helpers shared by the bot entry points."""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def require_token(var: str, bot_name: str, env_path: Path = ENV_PATH) -> str:
    """Load .env and return the token in `var`, or exit with a clear error."""
    load_dotenv(env_path)
    token = os.getenv(var, "").strip()
    if not token or token.startswith("replace-with"):
        sys.exit(
            f"Error: {var} is not set. Copy .env.example to .env and put the "
            f"{bot_name} bot token from @BotFather in {var}."
        )
    return token


def require_secret(var: str = "SECRET_WORD", env_path: Path = ENV_PATH) -> str:
    """Load .env and return `var` (never printed or logged): one secret word,
    or several separated by commas ("berbere,በርበሬ")."""
    load_dotenv(env_path)
    secret = os.getenv(var, "").strip()
    if not any(w.strip() for w in secret.split(",")) or secret.startswith("replace-with"):
        sys.exit(f"Error: {var} is not set. Put one or more secret words "
                 f"(comma-separated) in {var} in .env.")
    return secret


# ---------- slow connections: timeouts, retry, error logging ----------

CONNECT_TIMEOUT = READ_TIMEOUT = WRITE_TIMEOUT = POOL_TIMEOUT = 30.0  # seconds
GET_UPDATES_READ_TIMEOUT = 60.0
SEND_ATTEMPTS = 3
BACKOFF = 1.0  # seconds; doubles after each failed attempt (1, 2)


def application_builder(token: str):
    """Application builder with long timeouts for slow connections."""
    from telegram.ext import Application

    return (Application.builder().token(token)
            .connect_timeout(CONNECT_TIMEOUT).read_timeout(READ_TIMEOUT)
            .write_timeout(WRITE_TIMEOUT).pool_timeout(POOL_TIMEOUT)
            .get_updates_read_timeout(GET_UPDATES_READ_TIMEOUT))


def is_network_error(err: BaseException) -> bool:
    """TimedOut / NetworkError from a slow connection (not BadRequest, which
    python-telegram-bot also derives from NetworkError but which never heals)."""
    from telegram.error import BadRequest, NetworkError

    return isinstance(err, NetworkError) and not isinstance(err, BadRequest)


async def with_retry(call, *args, attempts: int = SEND_ATTEMPTS, backoff: float = BACKOFF,
                     log=None, **kwargs):
    """await call(*args, **kwargs), retrying on TimedOut/NetworkError (and
    Telegram's RetryAfter) up to `attempts` times with exponential backoff.
    Note: a timed-out send may in fact have arrived, so a retry can duplicate it."""
    import asyncio
    import logging

    from telegram.error import RetryAfter

    log = log or logging.getLogger("bot")
    for attempt in range(1, attempts + 1):
        try:
            return await call(*args, **kwargs)
        except RetryAfter as e:
            if attempt == attempts:
                raise
            wait = e.retry_after.total_seconds() if hasattr(e.retry_after, "total_seconds") else e.retry_after
        except Exception as e:  # noqa: BLE001 - re-raised below unless it is a network error
            if not is_network_error(e) or attempt == attempts:
                raise
            wait = backoff * 2 ** (attempt - 1)
            log.warning("%s on attempt %d/%d, retrying in %.0fs",
                        type(e).__name__, attempt, attempts, wait)
        await asyncio.sleep(wait)


CONFLICT_MESSAGE = "Another copy of this bot is running with the same token — stop it."


def is_conflict(err: BaseException) -> bool:
    """Telegram's Conflict: two processes poll getUpdates with one token."""
    from telegram.error import Conflict

    return isinstance(err, Conflict)


def make_polling_error_callback(log):
    """error_callback for Updater.start_polling (errors while fetching updates)."""
    def on_polling_error(err) -> None:
        if is_conflict(err):
            log.error(CONFLICT_MESSAGE)
        elif is_network_error(err):
            log.warning("network: %s (slow connection; will keep polling)", type(err).__name__)
        else:
            log.error("polling error: %s", type(err).__name__)
    return on_polling_error


def make_error_handler(log):
    """Error handler: network trouble is a one-line WARNING, anything else ERROR.
    Logs the error type only, never the update (it may contain her messages)."""
    async def on_error(update: object, context) -> None:
        err = context.error
        if is_conflict(err):
            log.error(CONFLICT_MESSAGE)
        elif is_network_error(err):
            log.warning("network: %s (slow connection; will keep polling)", type(err).__name__)
        else:
            log.error("handler error: %s", type(err).__name__)
    return on_error
