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
    """Load .env and return the secret word in `var` (never printed or logged)."""
    load_dotenv(env_path)
    secret = os.getenv(var, "").strip()
    if not secret or secret.startswith("replace-with"):
        sys.exit(f"Error: {var} is not set. Put a secret word in {var} in .env.")
    return secret
