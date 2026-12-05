"""classify(text) -> dict, the single public engine entry point.

Try it by hand:  .venv/bin/python -m engine.classify "some text"

Order of decisions:
1. Rules (engine/rules.py). Safe exemptions (own number, hotline, news,
   quoted-for-help) always win: no model can flag an exempt message.
2. If no GBV-type rule fired, the GBV type model (models/gbv_types.joblib)
   sets a type when its top class is not "safe" with probability >= 0.6.
3. If still not abusive, the abuse model alone flags at >= 0.7 (severity low,
   no GBV type).
4. Model-only flags (no rule fired, only a model): severity stays "low" even
   when the type model names a high type; Gasha calls it a "possible concern"
   (engine.labels.model_only).

Context-aware sensitivity, classify(text, context=...):
- None (default): unchanged behaviour (type model at 0.6).
- "gasha": the woman forwarded the message, so it was unwanted (sensitive).
  Subtle requests and stalking/control count; a photo request counts even
  without "you"; type model at 0.45.
- "zebegna": public group, avoid false accusations (cautious). Only clear
  cases trigger: when every abuse reason is subtle, or a model alone flagged
  the message, confidence is "low" (admin review, never automatic action);
  type model at 0.6.
Subtle-only matches get confidence "medium" in the other contexts.
"""

from __future__ import annotations

import json
import sys
from typing import Callable

from engine import highlight, labels, model, rules
from engine.explain import explain
from engine.normalize import prepare

Scorer = Callable[[str], "float | None"]
TypeScorer = Callable[[str], "dict[str, float] | None"]


def classify(text: str, context: str | None = None, highlights: bool = False) -> dict:
    """Label abuse type and severity of `text`, with reasons and explanations.
    context: None (default), "gasha" (sensitive) or "zebegna" (cautious).
    highlights=True adds "highlights": [[start, end], ...], character spans of
    the words that made the rules fire (engine/highlight.py); off by default
    so results never point into the text unless a caller asks."""
    return classify_with(text, score=model.score, type_proba=model.type_proba, context=context,
                         highlights=highlights)


def top_type(probs: dict[str, float] | None,
             threshold: float = labels.TYPE_MODEL_THRESHOLD) -> str | None:
    """The type model's GBV type, if its top class is a GBV type at >= threshold."""
    if not probs:
        return None
    best = max(probs, key=probs.get)
    if best != "safe" and probs[best] >= threshold:
        return best
    return None


def _confidence(detection: rules.Detection, model_score, type_fired: bool,
                context: str | None) -> str:
    if detection.subtle_only:
        return "low" if context == "zebegna" else "medium"
    if context == "zebegna" and not detection.is_abusive:
        return "low"  # a model alone is never a clear case in a public group
    return labels.confidence(detection.is_abusive, model_score, type_fired)


def classify_with(text: str, score: Scorer, type_proba: TypeScorer,
                  context: str | None = None, highlights: bool = False) -> dict:
    """classify() with the model functions passed in (for evaluation and tests)."""
    if context not in labels.CONTEXTS:
        raise ValueError(f"unknown context {context!r}; use one of {labels.CONTEXTS}")
    p = prepare(text or "")
    detection = rules.detect(p, context)
    model_score = score(p.clean)
    reasons = list(detection.reasons)
    is_abusive = detection.is_abusive
    gbv_types = list(detection.gbv_types)
    type_fired = False
    if not detection.exempt and not gbv_types:
        model_type = top_type(type_proba(p.clean), labels.CONTEXT_TYPE_THRESHOLD[context])
        if model_type:
            gbv_types, is_abusive, type_fired = [model_type], True, True
            reasons.append("type_model")
    # The abuse model never sets a GBV type. Alone, a confident score makes the
    # message abusive (severity low), unless a safe exemption applies.
    if not is_abusive and not detection.exempt and labels.model_flags(model_score):
        is_abusive = True
        reasons.append("model_score")
    # No rule fired, only a model: a possible concern, never above "low".
    model_only = is_abusive and not detection.is_abusive
    result = {
        "is_abusive": is_abusive,
        "gbv_types": gbv_types,
        "severity": "low" if model_only else labels.severity(is_abusive, gbv_types),
        "confidence": _confidence(detection, model_score, type_fired, context),
        "reasons": reasons,
        "explanation": explain(reasons),
        "lang": p.lang,
        "model_score": model_score,
    }
    if highlights:
        spans = highlight.trigger_spans(text or "", context) if detection.is_abusive else []
        result["highlights"] = [list(sp) for sp in spans]
    return result


def main(argv: list[str]) -> int:
    context = None
    if argv and argv[0].startswith("--context="):
        context = argv.pop(0).split("=", 1)[1] or None
    text = " ".join(argv) if argv else sys.stdin.read()
    if not text.strip():
        print('Usage: python -m engine.classify [--context=gasha|zebegna] "some text"',
              file=sys.stderr)
        return 2
    print(json.dumps(classify(text, context=context), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
