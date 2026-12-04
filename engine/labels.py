"""GBV types and severity rules (single source of truth)."""

from __future__ import annotations

GBV_TYPES = ("threat", "blackmail", "doxxing", "stalking_control", "sexual_harassment",
             "gendered_insult")
SEVERITIES = ("none", "low", "medium", "high")
CONFIDENCES = ("low", "medium", "high")

HIGH_TYPES = frozenset({"threat", "blackmail", "doxxing"})
# stalking_control (cyberstalking, controlling behaviour) is medium; with a threat
# it is high, because threat is a high type.
MEDIUM_TYPES = frozenset({"stalking_control", "sexual_harassment", "gendered_insult"})

# Model agrees with a rule at >= 0.5; on its own (no rule) it flags at >= 0.7.
MODEL_AGREE_THRESHOLD = 0.5
MODEL_ALONE_THRESHOLD = 0.7
# The GBV type model sets a type (when no GBV-type rule fires) at >= 0.6.
TYPE_MODEL_THRESHOLD = 0.6

# Context-aware sensitivity: classify(text, context=...).
# - None (default): unchanged behaviour, type model at 0.6.
# - "gasha": she forwarded the message, so it was unwanted. Subtle requests and
#   stalking/control count (confidence medium); type model at 0.45.
# - "zebegna": public group, avoid false accusations. Subtle-only matches get
#   confidence "low" (admin review, never automatic action); type model at 0.6.
CONTEXTS = (None, "gasha", "zebegna")
CONTEXT_TYPE_THRESHOLD = {None: TYPE_MODEL_THRESHOLD, "gasha": 0.45, "zebegna": 0.6}


def order_types(types) -> list[str]:
    """Deduplicate and sort GBV types in canonical order."""
    found = set(types)
    unknown = found - set(GBV_TYPES)
    if unknown:
        raise ValueError(f"unknown GBV types: {sorted(unknown)}")
    return [t for t in GBV_TYPES if t in found]


def severity(is_abusive: bool, gbv_types) -> str:
    """high: threat/blackmail/doxxing; medium: stalking/control, sexual harassment
    or gendered abuse;
    low: abusive only; none otherwise."""
    types = set(gbv_types)
    if types & HIGH_TYPES:
        return "high"
    if types & MEDIUM_TYPES:
        return "medium"
    return "low" if is_abusive else "none"


def confidence(rules_fired: bool, model_score: float | None, type_model: bool = False) -> str:
    """high: rules fire (and the model agrees, if present);
    medium: only one signal fires (rules without the model, or a model alone:
    the abuse model or the GBV type model);
    low otherwise."""
    if rules_fired:
        agrees = model_score is None or model_score >= MODEL_AGREE_THRESHOLD
        return "high" if agrees else "medium"
    if type_model or model_flags(model_score):
        return "medium"
    return "low"


# Reasons that come from a trained model, not a rule.
MODEL_REASONS = frozenset({"type_model", "model_score"})


def model_only(result: dict) -> bool:
    """A classify() result flagged only by a model (no rule fired): a
    "possible concern", not stated as abuse; its severity is low."""
    reasons = result.get("reasons") or []
    return bool(result.get("is_abusive")) and bool(reasons) and set(reasons) <= MODEL_REASONS


def model_flags(model_score: float | None) -> bool:
    """True when the model alone is confident enough to call a message abusive."""
    return model_score is not None and model_score >= MODEL_ALONE_THRESHOLD
