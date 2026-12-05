"""M2: how classify() merges the optional model score with the rules, the model
loader's backend choice and fallback, and the training data helpers.
All texts are synthetic. Model scores are faked where the exact value matters."""

from pathlib import Path

import pandas as pd
import pytest

from engine import model
from engine.classify import classify

ROOT = Path(__file__).resolve().parent.parent
NEUTRAL = "ዛሬ ገበያ ሄጄ ቲማቲም ገዛሁ"  # "I went to the market and bought tomatoes"
THREAT = "አንቺ እገድልሻለሁ"
NEWS = "ዜና፡ ፖሊስ ሴቶችን እገድላለሁ ብሎ የዛተውን ሰው አሰረ"


@pytest.fixture
def fake_score(monkeypatch):
    def set_score(value):
        monkeypatch.setattr(model, "score", lambda _text: value)
    return set_score


# --- classify() + model score ---------------------------------------------------

def test_model_alone_above_threshold_is_low_severity_abuse(fake_score):
    fake_score(0.85)
    r = classify(NEUTRAL)
    assert r["is_abusive"] is True
    assert r["gbv_types"] == []  # the model never sets a GBV type
    assert r["severity"] == "low"
    assert r["reasons"] == ["model_score"]
    assert r["confidence"] == "medium"
    assert r["model_score"] == 0.85
    assert "model" in r["explanation"]["en"] and r["explanation"]["am"]


def test_model_alone_below_threshold_is_not_abuse(fake_score):
    fake_score(0.69)
    r = classify(NEUTRAL)
    assert r["is_abusive"] is False and r["reasons"] == [] and r["severity"] == "none"
    assert r["confidence"] == "low"


@pytest.mark.parametrize("score,confidence", [(0.9, "high"), (0.5, "high"), (0.2, "medium"),
                                              (None, "high")])
def test_rule_confidence_depends_on_model_agreement(fake_score, score, confidence):
    fake_score(score)
    r = classify(THREAT)
    assert r["gbv_types"] == ["threat"] and r["severity"] == "high"
    assert "model_score" not in r["reasons"]
    assert r["confidence"] == confidence


def test_model_does_not_override_reporting_context(fake_score):
    fake_score(0.95)
    r = classify(NEWS)
    assert r["is_abusive"] is False and r["reasons"] == ["reporting_context"]


def test_real_model_score_is_a_probability():
    r = classify(THREAT)
    if model.load_model() is None:
        pytest.skip("no trained model installed")
    assert 0.0 <= r["model_score"] <= 1.0
    assert classify(THREAT)["model_score"] == r["model_score"]  # deterministic


# --- loader: config, fallback, no model -------------------------------------------

def test_configured_backend(tmp_path):
    cfg = tmp_path / "model.yaml"
    assert model.configured_backend(cfg) == "tfidf"  # missing file
    cfg.write_text("best: transformer\n")
    assert model.configured_backend(cfg) == "transformer"
    cfg.write_text("best: something-else\n")
    assert model.configured_backend(cfg) == "tfidf"


def test_transformer_missing_falls_back_to_tfidf(monkeypatch, tmp_path):
    monkeypatch.setattr(model, "configured_backend", lambda: "transformer")
    monkeypatch.setattr(model, "TRANSFORMER_DIR", tmp_path / "transformer")  # does not exist
    model.load_model.cache_clear()
    try:
        loaded = model.load_model()
        assert loaded is None or loaded.name == "tfidf"
        assert (loaded is None) == (not model.MODEL_PATH.exists())
    finally:
        model.load_model.cache_clear()


def test_no_model_gives_none(monkeypatch, tmp_path):
    monkeypatch.setattr(model, "configured_backend", lambda: "tfidf")
    monkeypatch.setattr(model, "MODEL_PATH", tmp_path / "missing.joblib")
    model.load_model.cache_clear()
    try:
        r = classify(THREAT)
        assert r["model_score"] is None and r["confidence"] == "high"
    finally:
        model.load_model.cache_clear()


# --- training data helpers (no network) --------------------------------------------

def test_label_mapping():
    from training.load_public import map_label

    assert [map_label(x) for x in ("hate", "Abuse", "abusive", "offensive", "__label__hate")] \
        == ["abusive"] * 5
    assert map_label("normal") == "normal" and map_label("Normal") == "normal"
    assert map_label("???") is None


@pytest.mark.parametrize("header", [True, False])
def test_read_tsv_with_and_without_header(tmp_path, header):
    from training.load_public import _read_tsv

    lines = ["normal\tሰላም ነው ዛሬ", "hate\tአንተ ደደብ ውጣ ከዚህ", "normal\tጥሩ ቀን ይሁንላችሁ"]
    if header:
        lines.insert(0, "label\ttweet")
    path = tmp_path / "x.tsv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    df = _read_tsv(path)
    assert df["orig_label"].tolist() == ["normal", "hate", "normal"]
    assert df["text"].iloc[1] == "አንተ ደደብ ውጣ ከዚህ"


def test_build_removes_duplicates_and_conflicts():
    from training.load_public import build

    raw = pd.DataFrame({
        "text": ["ሰላም ነው", "ሰላም  ነው", "ደደብ", "ደደብ", "ጥሩ"],
        "orig_label": ["normal", "normal", "hate", "normal", "offensive"],
        "source": "s", "orig_split": "train",
    })
    df, stats = build([raw])
    assert sorted(df["text"]) == ["ሰላም ነው", "ጥሩ"]
    assert stats["duplicates_removed"] == 1 and stats["conflicting_label_rows"] == 2
    assert set(df["label"]) == {"normal", "abusive"}


def test_saved_split_is_disjoint_and_stratified():
    paths = [ROOT / "data" / "processed" / f"split_{n}.csv" for n in ("train", "dev", "test")]
    if not all(p.exists() for p in paths):
        pytest.skip("run training.train first")
    train, dev, test = (pd.read_csv(p, keep_default_na=False) for p in paths)
    assert not set(train["text"]) & set(test["text"])
    assert not set(dev["text"]) & set(test["text"])
    total = len(train) + len(dev) + len(test)
    assert abs(len(test) / total - 0.1) < 0.01
    assert abs(train["y"].mean() - test["y"].mean()) < 0.01


@pytest.mark.parametrize("raw,expected", [
    ("hi @abebe_12 ሰላም", "hi @USER ሰላም"),
    ("@USER already", "@USER already"),
    ("see https://t.co/abc and www.example.com", "see URL and URL"),
    ("mail me: name.x@example.com", "mail me: @USER"),
    ("call 0911 000 123 or +251-911-000-123", "call PHONE or PHONE"),
    ("year 2026, 12345678 birr", "year 2026, 12345678 birr"),  # 8 digits: not a phone
])
def test_scrub_public_text(raw, expected):
    from training.load_public import scrub
    assert scrub(raw) == expected
    assert scrub(scrub(raw)) == scrub(raw)


def test_build_scrubs_before_dedup():
    from training.load_public import build
    raw = pd.DataFrame({"text": ["ሰላም @aaa", "ሰላም @bbb", "ring 0911000123"],
                        "orig_label": ["normal", "normal", "normal"],
                        "source": "s", "orig_split": "train"})
    df, stats = build([raw])
    assert sorted(df["text"]) == ["ring PHONE", "ሰላም @USER"] and stats["duplicates_removed"] == 1


def test_training_input_has_no_placeholders_or_details():
    from training.train import prep_text
    out = prep_text("@someone call 0911000123 https://x.co/y ሰላም")
    assert "0911000123" not in out and "someone" not in out and "user" not in out.lower()
    assert "phone" not in out.lower() and "url" not in out.lower() and "ሰላም" in out
