"""Load user-facing bot text from content/<lang>.yaml."""

from functools import lru_cache
from pathlib import Path

import yaml

CONTENT_DIR = Path(__file__).resolve().parent.parent / "content"


@lru_cache(maxsize=None)
def _load(lang: str) -> dict:
    with open(CONTENT_DIR / f"{lang}.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def text(key: str, lang: str = "en") -> str:
    """Return the text for `key` in `lang`."""
    return _load(lang)[key]
