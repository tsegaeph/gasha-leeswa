"""GBV types and severity rules (single source of truth)."""

from __future__ import annotations

GBV_TYPES = ("threat", "blackmail", "doxxing", "sexual_harassment", "gendered_insult")
SEVERITIES = ("none", "low", "medium", "high")
CONFIDENCES = ("low", "medium", "high")

HIGH_TYPES = frozenset({"threat", "blackmail", "doxxing"})
MEDIUM_TYPES = frozenset({"sexual_harassment", "gendered_insult"})

MODEL_THRESHOLD = 0.5


def order_types(types) -> list[str]:
    """Deduplicate and sort GBV types in canonical order."""
    found = set(types)
    unknown = found - set(GBV_TYPES)
    if unknown:
        raise ValueError(f"unknown GBV types: {sorted(unknown)}")
    return [t for t in GBV_TYPES if t in found]


def severity(is_abusive: bool, gbv_types) -> str:
    """high: threat/blackmail/doxxing; medium: sexual harassment or gendered abuse;
    low: abusive only; none otherwise."""
    types = set(gbv_types)
    if types & HIGH_TYPES:
        return "high"
    if types & MEDIUM_TYPES:
        return "medium"
    return "low" if is_abusive else "none"


def confidence(rules_fired: bool, model_score: float | None) -> str:
    """high: rules fire (and the model agrees, if present);
    medium: only one signal fires; low otherwise."""
    model_fired = model_score is not None and model_score >= MODEL_THRESHOLD
    if rules_fired and (model_score is None or model_fired):
        return "high"
    if rules_fired or model_fired:
        return "medium"
    return "low"
