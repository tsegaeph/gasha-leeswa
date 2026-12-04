"""Train the small GBV type model and measure it honestly (CPU, ~1 minute).

    .venv/bin/python -m training.train_gbv

Data: the split=train rows of data/gbv/team_messages.csv, from every source
(AI-written, source=human and source=human_translated). split=test rows are
the final test: never trained on, never used for any choice here. Classes:
the GBV types (engine.labels.GBV_TYPES, incl. stalking_control) + "safe".
Text goes through engine.normalize, exactly as classify() does before calling
the model.

Model: TF-IDF char_wb (2-5) + LogisticRegression(class_weight=balanced).
Hyperparameters are FIXED (not tuned), so cross-validation stays honest.
Augmentation: a Latin-script copy (engine.translit.geez_to_latin) of every
Amharic (Ge'ez) training row, added inside each training fold only, so an
augmented copy always stays in its original row's fold.

Cross-validation: GroupKFold(5) on the "group" column. Rows with the same
group are one message in different languages (translations); a group is
always in one fold, so a test row's translation is never in training.
Accuracy is reported overall, per type, per language, per source and for
source=human rows (real human writing) separately. training.evaluate uses the
out-of-fold predictions for the engine before/after tables.

Outputs:
- models/gbv_types.joblib     final model, trained on all split=train rows (+ augmentation)
- models/gbv_types_cv.csv     out-of-fold probabilities per row (ids only, no text)
- models/gbv_types_cv.json    accuracy per type / language / source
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
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import Pipeline

from engine.labels import CONTEXT_TYPE_THRESHOLD, GBV_TYPES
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
SCHEME = "grouped"  # GroupKFold on the group column
THRESHOLDS = {"gasha": CONTEXT_TYPE_THRESHOLD["gasha"], "zebegna": CONTEXT_TYPE_THRESHOLD["zebegna"]}
C = 10.0  # fixed; small data, char n-grams


def make_pipeline() -> Pipeline:
    return Pipeline([
        ("tfidf", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True)),
        ("clf", LogisticRegression(C=C, class_weight="balanced", max_iter=5000)),
    ])


def load_rows(path: Path = TEAM_CSV) -> pd.DataFrame:
    """split=train rows (all sources), normalized like classify() does."""
    df = pd.read_csv(path, keep_default_na=False)
    df = df[df["split"].str.strip().str.lower() == "train"].copy()
    df["text_norm"] = df["text"].map(lambda t: normalize(t)[0])
    return df.reset_index(drop=True)


def augment(train: pd.DataFrame) -> pd.DataFrame:
    """Add a Latin-script copy of every Amharic (Ge'ez) row."""
    am = train[train["language"] == "am"]
    copy = am.assign(text_norm=am["text_norm"].map(geez_to_latin), language="am_latn_aug")
    return pd.concat([train, copy], ignore_index=True)


def fit(train: pd.DataFrame) -> Pipeline:
    train = augment(train)
    return make_pipeline().fit(train["text_norm"], train["type"])


def out_of_fold(df: pd.DataFrame) -> pd.DataFrame:
    """Probabilities for every row from a model that never saw it or its translations."""
    proba = np.zeros((len(df), len(CLASSES)))
    fold_of = np.zeros(len(df), dtype=int)
    for k, (tr, te) in enumerate(GroupKFold(N_FOLDS).split(df, df["type"], df["group"])):
        assert not set(df["group"].iloc[tr]) & set(df["group"].iloc[te])
        pipe = fit(df.iloc[tr])
        cols = [list(pipe.classes_).index(c) for c in CLASSES]
        proba[te] = pipe.predict_proba(df["text_norm"].iloc[te])[:, cols]
        fold_of[te] = k
    out = pd.DataFrame(proba, columns=CLASSES)
    out.insert(0, "fold", fold_of)
    out.insert(0, "id", df["id"].values)
    return out


def _stats(g: pd.DataFrame) -> dict:
    out = {"n": int(len(g)), "accuracy": float(g["ok"].mean())}
    for ctx in THRESHOLDS:
        out[f"fires_correct_{ctx}"] = float(g[f"fires_ok_{ctx}"].mean())
    return out


def summarize(df: pd.DataFrame, oof: pd.DataFrame) -> dict:
    """Top-class accuracy, and how the type model rule in classify() behaves at
    the gasha (0.45) and zebegna (0.6) thresholds."""
    probs = oof[list(CLASSES)].to_numpy()
    pred = np.array(CLASSES)[probs.argmax(1)]
    top = probs.max(1)
    t = df.assign(pred=pred, ok=pred == df["type"].values)
    for ctx, thr in THRESHOLDS.items():
        fires = (pred != "safe") & (top >= thr)
        t[f"fires_{ctx}"] = fires
        t[f"fires_ok_{ctx}"] = fires & (pred == df["type"].values)
    res = {"accuracy": float(t["ok"].mean()), "n": len(t)}
    for by in ("type", "language", "source"):
        res[f"by_{by}"] = {k: _stats(g) for k, g in t.groupby(by)}
    res["human"] = _stats(t[t["source"] == "human"]) if (t["source"] == "human").any() else None
    safe = t[t["type"] == "safe"]
    for ctx in THRESHOLDS:
        res[f"safe_false_alarms_{ctx}"] = int(safe[f"fires_{ctx}"].sum())
        fired = t[t[f"fires_{ctx}"]]
        res[f"precision_when_fires_{ctx}"] = (float(fired[f"fires_ok_{ctx}"].mean())
                                              if len(fired) else None)
    return res


def main() -> int:
    df = load_rows()
    if df.empty:
        sys.exit("No split=train rows in data/gbv/team_messages.csv.")
    all_rows = pd.read_csv(TEAM_CSV, keep_default_na=False)
    n_test = int((all_rows["split"].str.strip().str.lower() == "test").sum())
    print(f"{len(df)} split=train rows, {df['group'].nunique()} translation groups "
          f"({n_test} split=test rows left out)")
    report = {"rows": len(df), "groups": int(df["group"].nunique()), "test_rows": n_test,
              "C": C, "folds": N_FOLDS, "scheme": "GroupKFold(group)", "thresholds": THRESHOLDS,
              "classes": list(CLASSES)}
    oof = out_of_fold(df)
    report[SCHEME] = summarize(df, oof)
    print(f"  GroupKFold({N_FOLDS}) accuracy {report[SCHEME]['accuracy']:.3f}"
          + (f", source=human {report[SCHEME]['human']['accuracy']:.3f}"
             if report[SCHEME]["human"] else ""))
    oof.assign(scheme=SCHEME).to_csv(CV_CSV, index=False, float_format="%.4f")
    CV_JSON.write_text(json.dumps(report, indent=2))
    joblib.dump(fit(df), MODEL_PATH, compress=3)
    print(f"Saved {MODEL_PATH.relative_to(ROOT)}, {CV_CSV.relative_to(ROOT)}, "
          f"{CV_JSON.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
