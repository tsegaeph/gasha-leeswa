"""classify(text) -> dict, the single public engine entry point.

Try it by hand:  .venv/bin/python -m engine.classify "some text"

Order of decisions:
1. Rules (engine/rules.py). Safe exemptions (own number, hotline, news,
   quoted-for-help) always win: no model can flag an exempt message.
2. If no GBV-type rule fired, the GBV type model (models/gbv_types.joblib)
   sets a type when its top class is not "safe" with probability >= 0.6.
3. If still not abusive, the abuse model alone flags at >= 0.7 (severity low,
   no GBV type).
"""

from __future__ import annotations

import json
import sys
from typing import Callable

from engine import labels, model, rules
from engine.explain import explain
from engine.normalize import prepare

Scorer = Callable[[str], "float | None"]
TypeScorer = Callable[[str], "dict[str, float] | None"]


def classify(text: str) -> dict:
    """Label abuse type and severity of `text`, with reasons and explanations."""
    return classify_with(text, score=model.score, type_proba=model.type_proba)


def top_type(probs: dict[str, float] | None) -> str | None:
    """The type model's GBV type, if its top class is a GBV type at >= threshold."""
    if not probs:
        return None
    best = max(probs, key=probs.get)
    if best != "safe" and probs[best] >= labels.TYPE_MODEL_THRESHOLD:
        return best
    return None


def classify_with(text: str, score: Scorer, type_proba: TypeScorer) -> dict:
    """classify() with the model functions passed in (for evaluation and tests)."""
    p = prepare(text or "")
    detection = rules.detect(p)
    model_score = score(p.clean)
    reasons = list(detection.reasons)
    is_abusive = detection.is_abusive
    gbv_types = list(detection.gbv_types)
    type_fired = False
    if not detection.exempt and not gbv_types:
        model_type = top_type(type_proba(p.clean))
        if model_type:
            gbv_types, is_abusive, type_fired = [model_type], True, True
            reasons.append("type_model")
    # The abuse model never sets a GBV type. Alone, a confident score makes the
    # message abusive (severity low), unless a safe exemption applies.
    if not is_abusive and not detection.exempt and labels.model_flags(model_score):
        is_abusive = True
        reasons.append("model_score")
    return {
        "is_abusive": is_abusive,
        "gbv_types": gbv_types,
        "severity": labels.severity(is_abusive, gbv_types),
        "confidence": labels.confidence(detection.is_abusive, model_score, type_fired),
        "reasons": reasons,
        "explanation": explain(reasons),
        "lang": p.lang,
        "model_score": model_score,
    }


def main(argv: list[str]) -> int:
    text = " ".join(argv) if argv else sys.stdin.read()
    if not text.strip():
        print('Usage: python -m engine.classify "some text"', file=sys.stderr)
        return 2
    print(json.dumps(classify(text), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
