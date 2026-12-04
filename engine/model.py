"""Optional trained model (extra signal only). score() returns None without a model.

Which model is used is set in models/model.yaml (`best: tfidf` or
`best: transformer`), written by training/evaluate.py from RESULTS.md:
- tfidf:       models/abuse.joblib (scikit-learn pipeline)
- transformer: models/transformer/ (Hugging Face folder, CPU inference;
               needs `torch` and `transformers` installed). If the folder or
               the packages are missing, falls back to tfidf.
Models are loaded once and cached. Input is the normalized text from
engine.normalize (the same cleanup used at training time).
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

import yaml

MODELS_DIR = Path(__file__).resolve().parent.parent / "models"
MODEL_PATH = MODELS_DIR / "abuse.joblib"
TRANSFORMER_DIR = MODELS_DIR / "transformer"
CONFIG_PATH = MODELS_DIR / "model.yaml"
BACKENDS = ("tfidf", "transformer")
MAX_LENGTH = 128

log = logging.getLogger(__name__)


class TfidfModel:
    name = "tfidf"

    def __init__(self, path: Path = MODEL_PATH):
        import joblib

        self.pipeline = joblib.load(path)

    def predict_proba(self, texts: list[str]) -> list[float]:
        return [float(p) for p in self.pipeline.predict_proba(texts)[:, 1]]


class TransformerModel:
    name = "transformer"

    def __init__(self, path: Path = TRANSFORMER_DIR):
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(path)
        self.model = AutoModelForSequenceClassification.from_pretrained(path).to("cpu").eval()
        label2id = {k.lower(): v for k, v in (self.model.config.label2id or {}).items()}
        self.abusive_index = label2id.get("abusive", 1)

    def predict_proba(self, texts: list[str], batch_size: int = 16) -> list[float]:
        out: list[float] = []
        with self.torch.no_grad():
            for i in range(0, len(texts), batch_size):
                enc = self.tokenizer(texts[i:i + batch_size], truncation=True, padding=True,
                                     max_length=MAX_LENGTH, return_tensors="pt")
                probs = self.torch.softmax(self.model(**enc).logits, dim=-1)
                out += probs[:, self.abusive_index].tolist()
        return out


def configured_backend(path: Path = CONFIG_PATH) -> str:
    """The backend named in models/model.yaml (default tfidf)."""
    if path.exists():
        with open(path, encoding="utf-8") as f:
            best = (yaml.safe_load(f) or {}).get("best", "tfidf")
        if best in BACKENDS:
            return best
        log.warning("models/model.yaml: unknown best=%r, using tfidf", best)
    return "tfidf"


def load_backend(backend: str):
    """Load one backend, or None if its files/packages are missing."""
    if backend == "transformer":
        if not (TRANSFORMER_DIR / "config.json").exists():
            return None
        try:
            return TransformerModel(TRANSFORMER_DIR)
        except ImportError:
            log.warning("models/transformer/ needs torch + transformers; using tfidf instead")
            return None
    return TfidfModel(MODEL_PATH) if MODEL_PATH.exists() else None


@lru_cache(maxsize=1)
def load_model():
    """The configured model (falls back to tfidf), or None when no model exists."""
    backend = configured_backend()
    model = load_backend(backend)
    if model is None and backend != "tfidf":
        model = load_backend("tfidf")
    return model


def backend_name() -> str | None:
    model = load_model()
    return model.name if model else None


def score(clean_text: str) -> float | None:
    """Probability that the text is abusive, or None without a model."""
    model = load_model()
    if model is None or not clean_text.strip():
        return None
    return model.predict_proba([clean_text])[0]
