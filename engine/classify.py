"""classify(text) -> dict, the single public engine entry point.

Try it by hand:  .venv/bin/python -m engine.classify "some text"
"""

from __future__ import annotations

import json
import sys

from engine import labels, model, rules
from engine.explain import explain
from engine.normalize import prepare


def classify(text: str) -> dict:
    """Label abuse type and severity of `text`, with reasons and explanations."""
    p = prepare(text or "")
    detection = rules.detect(p)
    model_score = model.score(p.clean)
    reasons = list(detection.reasons)
    is_abusive = detection.is_abusive
    # The model never sets a GBV type. Alone, a confident score makes the message
    # abusive (severity low), unless the rules recognised news/reporting.
    if (not is_abusive and labels.model_flags(model_score)
            and "reporting_context" not in reasons):
        is_abusive = True
        reasons.append("model_score")
    return {
        "is_abusive": is_abusive,
        "gbv_types": detection.gbv_types,
        "severity": labels.severity(is_abusive, detection.gbv_types),
        "confidence": labels.confidence(detection.is_abusive, model_score),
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
