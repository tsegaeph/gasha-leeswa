"""Load user-facing bot text from content/<lang>.yaml."""

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

CONTENT_DIR = Path(__file__).resolve().parent.parent / "content"
LANGS = ("am", "en")


@lru_cache(maxsize=None)
def _load(lang: str) -> dict:
    with open(CONTENT_DIR / f"{lang}.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def get(key: str, lang: str = "en") -> Any:
    """Return the raw value at a dotted `key` (e.g. "types.threat.guidance")."""
    node: Any = _load(lang)
    for part in key.split("."):
        node = node[part]
    return node


def text(key: str, lang: str = "en", **fmt) -> str:
    """Return the text at a dotted `key` in `lang`, formatted with `fmt`."""
    value = get(key, lang)
    if not isinstance(value, str):
        raise TypeError(f"content key {key!r} is not text")
    return value.format(**fmt) if fmt else value
