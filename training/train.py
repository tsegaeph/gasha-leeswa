"""Train the optional TF-IDF + LogisticRegression abuse model (CPU, ~1 minute).

    .venv/bin/python -m training.train

1. Reads data/processed/public.csv (run training.load_public first).
2. Scrubs personal details (training.load_public.scrub: @handles -> @USER,
   links -> URL, phone numbers -> PHONE; also for a public.csv made before
   scrubbing existed), then normalizes every text with engine.normalize (the
   same cleanup classify() applies before calling the model) after dropping
   those placeholders, so the model never sees them.
3. Splits 80/10/10 stratified by label (seed 42) and SAVES the split to
   data/processed/split_{train,dev,test}.csv. The Colab notebook reads these
   files, so both models are compared on exactly the same test rows.
4. Trains two versions, choosing C on the dev split:
   - plain:     Ge'ez training rows only
   - augmented: plus a Latin-script copy of every training row
                (engine.translit.geez_to_latin), for Amharic typed in Latin.
5. Saves both to models/candidates/{plain,augmented}.joblib.
   training.evaluate picks the best one and copies it to models/abuse.joblib.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import joblib
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline

from engine.normalize import normalize
from engine.translit import geez_to_latin
from training.load_public import scrub

ROOT = Path(__file__).resolve().parent.parent
PROCESSED = ROOT / "data" / "processed"
PUBLIC_CSV = PROCESSED / "public.csv"
CANDIDATES = ROOT / "models" / "candidates"
VERSIONS = ("plain", "augmented")
SEED = 42
C_GRID = (0.5, 1.0, 2.0, 4.0)
LABELS = ("normal", "abusive")  # model class 1 = abusive

_PLACEHOLDERS = re.compile(r"@USER\b|\bURL\b|\bPHONE\b")


def split_path(name: str) -> Path:
    return PROCESSED / f"split_{name}.csv"


def prep_text(text: str) -> str:
    """Training-time cleanup: scrub, drop the placeholders, then engine normalization."""
    return normalize(_PLACEHOLDERS.sub(" ", scrub(text)))[0]


def make_split(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """80/10/10 stratified split, seed 42. Adds text_norm and y (1 = abusive)."""
    df = df.copy()
    df["text"] = df["text"].map(scrub)  # the saved split files hold scrubbed text only
    df["text_norm"] = df["text"].map(prep_text)
    df = df[df["text_norm"].str.len() > 0]
    df["y"] = (df["label"] == "abusive").astype(int)
    train, rest = train_test_split(df, test_size=0.2, stratify=df["y"], random_state=SEED)
    dev, test = train_test_split(rest, test_size=0.5, stratify=rest["y"], random_state=SEED)
    return {"train": train, "dev": dev, "test": test}


def save_split(splits: dict[str, pd.DataFrame]) -> None:
    cols = ["text", "text_norm", "label", "y", "orig_label", "source"]
    for name, part in splits.items():
        part[cols].to_csv(split_path(name), index=False)


def load_split() -> dict[str, pd.DataFrame]:
    return {n: pd.read_csv(split_path(n), keep_default_na=False) for n in ("train", "dev", "test")}


def latin_copy(df: pd.DataFrame) -> pd.DataFrame:
    """Same rows with text_norm transliterated Ge'ez -> Latin."""
    out = df.copy()
    out["text_norm"] = out["text_norm"].map(geez_to_latin)
    return out


def make_pipeline(c: float) -> Pipeline:
    return Pipeline([
        ("tfidf", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), min_df=2,
                                  sublinear_tf=True, max_features=300_000)),
        ("clf", LogisticRegression(C=c, class_weight="balanced", max_iter=2000)),
    ])


def macro_f1(model: Pipeline, df: pd.DataFrame) -> float:
    return f1_score(df["y"], model.predict(df["text_norm"]), average="macro")


def train_version(version: str, splits: dict[str, pd.DataFrame]) -> tuple[Pipeline, dict]:
    train, dev = splits["train"], splits["dev"]
    if version == "augmented":
        train = pd.concat([train, latin_copy(train)], ignore_index=True)
    dev_latin = latin_copy(dev)
    best = None
    for c in C_GRID:
        model = make_pipeline(c).fit(train["text_norm"], train["y"])
        # choose C on the dev split (Ge'ez and Latin copy count equally)
        score = (macro_f1(model, dev) + macro_f1(model, dev_latin)) / 2
        print(f"  {version} C={c}: dev mean macro-F1 {score:.4f}")
        if best is None or score > best[1]["dev_mean_macro_f1"]:
            best = (model, {"C": c, "dev_mean_macro_f1": round(score, 4),
                            "train_rows": len(train)})
    return best


def main() -> int:
    start = time.time()
    if not PUBLIC_CSV.exists():
        sys.exit(f"{PUBLIC_CSV} missing: run `python -m training.load_public` first.")
    splits = make_split(pd.read_csv(PUBLIC_CSV, keep_default_na=False))
    save_split(splits)
    for name, part in splits.items():
        print(f"split_{name}.csv: {len(part)} rows, abusive {part['y'].mean():.1%}")
    splits = load_split()  # train from the saved files, exactly as the notebook will

    CANDIDATES.mkdir(parents=True, exist_ok=True)
    meta = {}
    for version in VERSIONS:
        model, info = train_version(version, splits)
        joblib.dump(model, CANDIDATES / f"{version}.joblib", compress=3)
        meta[version] = info
        print(f"  -> {version}: C={info['C']}, saved models/candidates/{version}.joblib")
    (CANDIDATES / "train_meta.json").write_text(json.dumps(meta, indent=2))
    print(f"Done in {time.time() - start:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
