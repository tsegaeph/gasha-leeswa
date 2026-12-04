"""Train the small GBV type model and measure it honestly (CPU, ~2 minutes).

    .venv/bin/python -m training.train_gbv

Data: the AI-written rows of data/gbv/team_messages.csv (source != human;
human rows are the final test and are never used here). Classes: the five
GBV types + "safe". Text goes through engine.normalize, exactly as classify()
does before calling the model.

Model: TF-IDF char_wb (2-5) + LogisticRegression(class_weight=balanced).
Hyperparameters are FIXED (not tuned), so cross-validation stays honest.
Augmentation: a Latin-script copy (engine.translit.geez_to_latin) of every
Amharic (Ge'ez) training row, added inside each training fold only.

Cross-validation (5 folds, seed 42), never testing on training rows:
- "stratified":  StratifiedKFold by type.
- "grouped":     StratifiedGroupKFold. The team rows are translations of one
                 another (an am row, its am_latn version and its en version);
                 grouped folds keep all translations of a message in the same
                 fold, so a test row's translation is never in training. This is
                 the stricter, more honest number; training.evaluate uses its
                 out-of-fold predictions for the engine before/after table.

Outputs:
- models/gbv_types.joblib     final model, trained on all AI rows (+ augmentation)
- models/gbv_types_cv.csv     out-of-fold probabilities per row (ids only, no text)
- models/gbv_types_cv.json    accuracy per type and per language, both CV schemes
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedGroupKFold, StratifiedKFold
from sklearn.pipeline import Pipeline

from engine.labels import GBV_TYPES, TYPE_MODEL_THRESHOLD
from engine.normalize import normalize
from engine.translit import geez_to_latin

ROOT = Path(__file__).resolve().parent.parent
TEAM_CSV = ROOT / "data" / "gbv" / "team_messages.csv"
MODELS = ROOT / "models"
MODEL_PATH = MODELS / "gbv_types.joblib"
CV_CSV = MODELS / "gbv_types_cv.csv"
CV_JSON = MODELS / "gbv_types_cv.json"
CLASSES = ("safe", *GBV_TYPES)
SEED = 42
N_FOLDS = 5
C = 10.0  # fixed; small data, char n-grams


def make_pipeline() -> Pipeline:
    return Pipeline([
        ("tfidf", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True)),
        ("clf", LogisticRegression(C=C, class_weight="balanced", max_iter=5000)),
    ])


def translation_group(row_id: str) -> str:
    """Rows that are translations of each other share a group.

    Layout of data/gbv/team_messages.csv: GBV-001..120 come in blocks of 20
    (5 am, 5 am_latn, 5 Afaan Oromoo [removed], 5 en; the k-th row of each
    language is the same message); GBV-121..300 come in triples (am, am_latn,
    en); GBV-301 and later are independent messages.
    """
    n = int(row_id.split("-")[1])
    if n <= 120:
        return f"b{(n - 1) // 20}-{(n - 1) % 5}"
    if n <= 300:
        return f"t{(n - 121) // 3}"
    return f"s{n}"


def load_rows() -> pd.DataFrame:
    df = pd.read_csv(TEAM_CSV, keep_default_na=False)
    df = df[df["source"].str.strip().str.lower() != "human"].copy()
    df["text_norm"] = df["text"].map(lambda t: normalize(t)[0])
    df["group"] = df["id"].map(translation_group)
    return df.reset_index(drop=True)


def augment(train: pd.DataFrame) -> pd.DataFrame:
    """Add a Latin-script copy of every Amharic (Ge'ez) row."""
    am = train[train["language"] == "am"]
    copy = am.assign(text_norm=am["text_norm"].map(geez_to_latin), language="am_latn_aug")
    return pd.concat([train, copy], ignore_index=True)


def fit(train: pd.DataFrame) -> Pipeline:
    train = augment(train)
    return make_pipeline().fit(train["text_norm"], train["type"])


def out_of_fold(df: pd.DataFrame, scheme: str) -> pd.DataFrame:
    """Probabilities for every row from a model that never saw it (or its translations)."""
    if scheme == "grouped":
        splitter = StratifiedGroupKFold(N_FOLDS, shuffle=True, random_state=SEED)
        folds = splitter.split(df, df["type"], df["group"])
    else:
        folds = StratifiedKFold(N_FOLDS, shuffle=True, random_state=SEED).split(df, df["type"])
    proba = np.zeros((len(df), len(CLASSES)))
    fold_of = np.zeros(len(df), dtype=int)
    for k, (tr, te) in enumerate(folds):
        assert not set(tr) & set(te)
        if scheme == "grouped":
            assert not set(df["group"].iloc[tr]) & set(df["group"].iloc[te])
        pipe = fit(df.iloc[tr])
        cols = [list(pipe.classes_).index(c) for c in CLASSES]
        proba[te] = pipe.predict_proba(df["text_norm"].iloc[te])[:, cols]
        fold_of[te] = k
    out = pd.DataFrame(proba, columns=CLASSES)
    out.insert(0, "fold", fold_of)
    out.insert(0, "id", df["id"].values)
    return out


def summarize(df: pd.DataFrame, oof: pd.DataFrame) -> dict:
    """Top-class accuracy, and how the 0.6 rule in classify() behaves."""
    probs = oof[list(CLASSES)].to_numpy()
    pred = np.array(CLASSES)[probs.argmax(1)]
    top = probs.max(1)
    fires = (pred != "safe") & (top >= TYPE_MODEL_THRESHOLD)
    t = df.assign(pred=pred, ok=pred == df["type"].values, fires=fires,
                  fires_ok=fires & (pred == df["type"].values))
    res = {"accuracy": float(t["ok"].mean()), "n": len(t)}
    for by in ("type", "language"):
        res[f"by_{by}"] = {
            k: {"n": int(len(g)), "accuracy": float(g["ok"].mean()),
                "fires_at_0.6": float(g["fires"].mean()),
                "fires_correct_at_0.6": float(g["fires_ok"].mean())}
            for k, g in t.groupby(by)}
    safe = t[t["type"] == "safe"]
    res["safe_false_alarms_at_0.6"] = int(safe["fires"].sum())
    fired = t[t["fires"]]
    res["precision_when_fires"] = float(fired["fires_ok"].mean()) if len(fired) else None
    return res


def main() -> int:
    df = load_rows()
    if df.empty:
        sys.exit("No AI-written rows in data/gbv/team_messages.csv.")
    print(f"{len(df)} AI-written rows, {df['group'].nunique()} translation groups")
    report = {"rows": len(df), "groups": int(df["group"].nunique()), "C": C,
              "folds": N_FOLDS, "seed": SEED, "threshold": TYPE_MODEL_THRESHOLD}
    cv_frames = []
    for scheme in ("stratified", "grouped"):
        oof = out_of_fold(df, scheme)
        report[scheme] = summarize(df, oof)
        cv_frames.append(oof.assign(scheme=scheme))
        print(f"  {scheme:10s} 5-fold accuracy {report[scheme]['accuracy']:.3f}")
    pd.concat(cv_frames).to_csv(CV_CSV, index=False, float_format="%.4f")
    CV_JSON.write_text(json.dumps(report, indent=2))
    joblib.dump(fit(df), MODEL_PATH, compress=3)
    print(f"Saved {MODEL_PATH.relative_to(ROOT)}, {CV_CSV.relative_to(ROOT)}, "
          f"{CV_JSON.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
