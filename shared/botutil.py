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
