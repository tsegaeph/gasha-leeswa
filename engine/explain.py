"""Explanation templates (am, om, en), loaded from engine/explanations.yaml."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

EXPLANATIONS_PATH = Path(__file__).resolve().parent / "explanations.yaml"
LANGS = ("am", "om", "en")


@lru_cache(maxsize=1)
def templates() -> dict[str, dict[str, str]]:
    with open(EXPLANATIONS_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


def explain(reasons: list[str]) -> dict[str, str]:
    """One short sentence per reason, joined, in each language."""
    t = templates()
    keys = [r for r in reasons if r in t] or ["no_signal"]
    return {lang: " ".join(t[k][lang] for k in keys) for lang in LANGS}
