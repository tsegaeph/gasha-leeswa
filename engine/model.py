"""Optional trained model loader (extra signal only). Returns None if no model exists."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

MODEL_PATH = Path(__file__).resolve().parent.parent / "models" / "abuse.joblib"


@lru_cache(maxsize=1)
def load_model(path: Path = MODEL_PATH):
    """The trained pipeline, or None when models/abuse.joblib does not exist."""
    if not path.exists():
        return None
    import joblib

    return joblib.load(path)


def score(clean_text: str) -> float | None:
    """Probability that the text is abusive, or None without a model."""
    model = load_model()
    if model is None:
        return None
    return float(model.predict_proba([clean_text])[0][1])
