"""Evaluate the trained models and the full engine; write models/RESULTS.md.

    .venv/bin/python -m training.evaluate

1. Public test split (data/processed/split_test.csv) and a Latin-script copy
   of it: macro-F1 and per-class F1 for each candidate model (plain,
   augmented; plus the transformer if models/transformer/ exists).
2. Picks the best model by mean dev macro-F1 (Ge'ez + Latin copy), so the test
   split stays untouched by the choice. Copies the best TF-IDF model to
   models/abuse.joblib (always kept as the fallback) and writes the chosen
   backend to models/model.yaml, which engine/model.py reads.
3. Runs engine.classify() on data/gbv/team_messages.csv; accuracy per type and
   per language, separately for source=human (final test) and AI-written rows
   (development only), with the list of mistakes.
4. data/lexicon_suggestions.csv: frequent words per type in the AI-written
   rows that the lexicon does not cover. For human review; nothing is added
   automatically. Human rows are left out so the final test stays clean.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import pandas as pd
from sklearn.metrics import f1_score, precision_score, recall_score

from training.train import CANDIDATES, PROCESSED, VERSIONS, latin_copy, load_split

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"
RESULTS_PATH = MODELS / "RESULTS.md"
TEAM_CSV = ROOT / "data" / "gbv" / "team_messages.csv"
SUGGESTIONS_CSV = ROOT / "data" / "lexicon_suggestions.csv"
NOTEBOOK_METRICS = "gasha_metrics.json"  # written by the Colab notebook into the model folder

GBV_TYPES = ("threat", "blackmail", "doxxing", "sexual_harassment", "gendered_insult")
LEXICON_CATEGORIES = (*GBV_TYPES, "insult", "exposure_words", "money_words", "share_threat")
MIN_DOCS = 3  # a suggested word must appear in at least this many messages of the type


# --- 1. public test split ---------------------------------------------------

def metrics(y_true, proba, threshold: float = 0.5) -> dict:
    y_pred = [int(p >= threshold) for p in proba]
    per_class = f1_score(y_true, y_pred, average=None, labels=[0, 1])
    return {"macro_f1": f1_score(y_true, y_pred, average="macro"),
            "f1_normal": per_class[0], "f1_abusive": per_class[1]}


def evaluate_scorer(predict, splits) -> dict:
    """predict(list[str]) -> list[float]. Metrics on dev/test, Ge'ez and Latin copy."""
    out = {}
    for name in ("dev", "test"):
        for variant, df in (("geez", splits[name]), ("latin", latin_copy(splits[name]))):
            proba = predict(df["text_norm"].tolist())
            out[f"{name}_{variant}"] = metrics(df["y"].tolist(), proba)
            out[f"{name}_{variant}_proba"] = proba
    out["dev_mean_macro_f1"] = (out["dev_geez"]["macro_f1"] + out["dev_latin"]["macro_f1"]) / 2
    return out


def evaluate_candidates(splits) -> dict[str, dict]:
    import joblib

    results = {}
    for version in VERSIONS:
        path = CANDIDATES / f"{version}.joblib"
        if not path.exists():
            sys.exit(f"{path} missing: run `python -m training.train` first.")
        pipe = joblib.load(path)
        results[f"tfidf_{version}"] = evaluate_scorer(
            lambda texts, pipe=pipe: pipe.predict_proba(texts)[:, 1].tolist(), splits)
    return results


def evaluate_transformer(splits) -> dict | None:
    """Score models/transformer/ locally if possible, else read the notebook's metrics."""
    from engine import model as engine_model

    folder = engine_model.TRANSFORMER_DIR
    if not (folder / "config.json").exists():
        return None
    try:
        scorer = engine_model.TransformerModel(folder)
        print("Scoring models/transformer/ on CPU (may take a few minutes)...")
        res = evaluate_scorer(scorer.predict_proba, splits)
        res["origin"] = "scored locally"
        return res
    except ImportError:
        path = folder / NOTEBOOK_METRICS
        if not path.exists():
            print("models/transformer/ found, but torch/transformers are not installed and "
                  f"{NOTEBOOK_METRICS} is missing: transformer not evaluated.")
            return None
        res = json.loads(path.read_text())
        res["origin"] = f"from {NOTEBOOK_METRICS} (Colab run; torch not installed here)"
        return res


def choose_best(results: dict[str, dict]) -> tuple[str, str]:
    """(best overall, best tfidf) by mean dev macro-F1."""
    best = max(results, key=lambda k: results[k]["dev_mean_macro_f1"])
    best_tfidf = max((k for k in results if k.startswith("tfidf_")),
                     key=lambda k: results[k]["dev_mean_macro_f1"])
    return best, best_tfidf


def install(best: str, best_tfidf: str) -> None:
    shutil.copyfile(CANDIDATES / f"{best_tfidf.removeprefix('tfidf_')}.joblib",
                    MODELS / "abuse.joblib")
    backend = "transformer" if best == "transformer" else "tfidf"
    (MODELS / "model.yaml").write_text(
        "# Which model engine/model.py uses. Written by training/evaluate.py;\n"
        "# see models/RESULTS.md. tfidf -> models/abuse.joblib,\n"
        "# transformer -> models/transformer/ (falls back to tfidf if missing).\n"
        f"best: {backend}\n")


def threshold_table(res: dict) -> list[dict]:
    """Precision/recall of the abusive class at the agree and alone thresholds."""
    from engine.labels import MODEL_AGREE_THRESHOLD, MODEL_ALONE_THRESHOLD

    rows = []
    for variant in ("geez", "latin"):
        y = load_split()["test"]["y"].tolist()
        proba = res[f"test_{variant}_proba"]
        for t in (MODEL_AGREE_THRESHOLD, MODEL_ALONE_THRESHOLD):
            pred = [int(p >= t) for p in proba]
            rows.append({"variant": variant, "threshold": t,
                         "precision": precision_score(y, pred, zero_division=0),
                         "recall": recall_score(y, pred, zero_division=0),
                         "flagged": sum(pred) / len(pred)})
    return rows


# --- 3. team messages through classify() ------------------------------------

def run_team(classify) -> pd.DataFrame:
    df = pd.read_csv(TEAM_CSV, keep_default_na=False)
    rows = []
    for rec in df.to_dict("records"):
        r = classify(rec["text"])
        expected = rec["type"]
        rules_abusive = r["is_abusive"] and r["reasons"] != ["model_score"]
        rows.append({
            **rec,
            "group": "human" if rec["source"].strip().lower() == "human" else "ai",
            "pred_types": ",".join(r["gbv_types"]),
            "pred_abusive": r["is_abusive"],
            "pred_severity": r["severity"],
            "pred_lang": r["lang"],
            "reasons": ",".join(r["reasons"]),
            "model_score": r["model_score"],
            "type_ok": (not r["is_abusive"]) if expected == "safe" else expected in r["gbv_types"],
            "abusive_ok": r["is_abusive"] == (expected != "safe"),
            "rules_abusive_ok": rules_abusive == (expected != "safe"),
            "severity_ok": r["severity"] == rec["severity"],
        })
    return pd.DataFrame(rows)


def accuracy_table(df: pd.DataFrame, by: str) -> str:
    g = df.groupby(by)
    table = pd.DataFrame({
        "n": g.size(),
        "type acc": g["type_ok"].mean(),
        "abusive-flag acc": g["abusive_ok"].mean(),
        "flag acc, rules only": g["rules_abusive_ok"].mean(),
        "severity acc": g["severity_ok"].mean(),
    })
    table.loc["ALL"] = [len(df), df["type_ok"].mean(), df["abusive_ok"].mean(),
                        df["rules_abusive_ok"].mean(), df["severity_ok"].mean()]
    return md_table(table.reset_index().rename(columns={"index": by}))


# --- 4. lexicon suggestions -------------------------------------------------

_WORD = re.compile(r"[ሀ-ፚ]+|[a-z']+")


def _covered(word: str) -> bool:
    """True if the word already matches some abuse category of the lexicon."""
    from engine.normalize import prepare
    from engine.wordlists import TextView

    p = prepare(word)
    view = TextView(p.clean, p.geez)
    return any(view.has(cat) for cat in LEXICON_CATEGORIES)


def lexicon_suggestions(team: pd.DataFrame) -> pd.DataFrame:
    from engine.normalize import normalize

    ai = team[team["group"] == "ai"]
    docs = defaultdict(Counter)  # (type, lang) -> word -> number of messages
    example = {}
    for rec in ai.to_dict("records"):
        for w in set(_WORD.findall(normalize(rec["text"])[0])):
            if len(w) < 3 and not re.match(r"[ሀ-ፚ]", w):
                continue
            docs[(rec["type"], rec["language"])][w] += 1
            example.setdefault((rec["type"], rec["language"], w), rec["id"])
    rows, cover_cache = [], {}
    for (gbv_type, lang), counter in docs.items():
        if gbv_type == "safe":
            continue
        for w, n in counter.items():
            if n < MIN_DOCS:
                continue
            elsewhere = sum(c[w] for (t, l), c in docs.items() if l == lang and t != gbv_type)
            if elsewhere >= n:  # not distinctive for this type (function words etc.)
                continue
            if w not in cover_cache:
                cover_cache[w] = _covered(w)
            if cover_cache[w]:
                continue
            rows.append({"type": gbv_type, "lang": lang, "word": w, "messages_with_type": n,
                         "messages_other_types": elsewhere,
                         "example_id": example[(gbv_type, lang, w)],
                         "add_to_lexicon": "", "reviewer_note": ""})
    cols = ["type", "lang", "word", "messages_with_type", "messages_other_types",
            "example_id", "add_to_lexicon", "reviewer_note"]
    out = pd.DataFrame(rows, columns=cols)
    return out.sort_values(["type", "lang", "messages_with_type", "messages_other_types"],
                           ascending=[True, True, False, True]).reset_index(drop=True)


# --- report -----------------------------------------------------------------

def fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:.3f}"
    return str(v).replace("|", "\\|").replace("\n", " ")


def md_table(df: pd.DataFrame) -> str:
    head = "| " + " | ".join(map(str, df.columns)) + " |"
    sep = "|" + "---|" * len(df.columns)
    body = ["| " + " | ".join(fmt(v) for v in row) + " |" for row in df.itertuples(index=False)]
    return "\n".join([head, sep, *body])


def model_table(results: dict[str, dict], best: str) -> str:
    rows = []
    for name, res in results.items():
        for variant in ("geez", "latin"):
            m = res[f"test_{variant}"]
            rows.append({"model": name + (" **(best)**" if name == best else ""),
                         "test set": "Ge'ez" if variant == "geez" else "Latin copy",
                         "macro-F1": m["macro_f1"], "F1 normal": m["f1_normal"],
                         "F1 abusive": m["f1_abusive"],
                         "dev mean macro-F1": res["dev_mean_macro_f1"]})
    return md_table(pd.DataFrame(rows))


def team_section(team: pd.DataFrame, group: str, title: str) -> list[str]:
    part = team[team["group"] == group]
    lines = [f"### {title}", ""]
    if part.empty:
        lines += ["No rows yet. Add human-written messages with `source=human` to "
                  "data/gbv/team_messages.csv and re-run `python -m training.evaluate`.", ""]
        return lines
    lines += ["By type:", "", accuracy_table(part, "type"), "",
              "By language:", "", accuracy_table(part, "language"), ""]
    wrong = part[~part["type_ok"]]
    lines += [f"Mistakes ({len(wrong)} of {len(part)}; type acc criterion):", ""]
    if not wrong.empty:
        show = wrong.assign(text=wrong["text"].str.slice(0, 70))[
            ["id", "language", "type", "pred_types", "pred_abusive", "reasons", "model_score", "text"]]
        lines += [md_table(show.rename(columns={"type": "expected"})), ""]
    return lines


def write_results(meta, train_meta, results, best, best_tfidf, thresholds, team, suggestions):
    splits = {n: pd.read_csv(PROCESSED / f"split_{n}.csv", usecols=["y"]) for n in ("train", "dev", "test")}
    L = [
        "# M2 results: trained models",
        "",
        f"Generated by `python -m training.evaluate` on {date.today().isoformat()}.",
        "",
        "## Data",
        "",
        f"- `data/processed/public.csv`: {meta['rows']} rows after removing "
        f"{meta['duplicates_removed']} duplicates and {meta['conflicting_label_rows']} rows with "
        "conflicting labels. Labels: hate / abusive / offensive → **abusive**, normal → **normal**.",
    ]
    for key, n in meta["counts"].items():
        src, lab = key.split("|")
        L.append(f"  - {src}, {lab}: {n}")
    L.append("- Licenses:")
    for repo, lic in meta["licenses"].items():
        skipped = " — **skipped: gated repo, not downloaded** (see below)" if repo in meta["skipped"] else ""
        L.append(f"  - {repo}: {lic}{skipped}")
    L += [
        "- Split 80/10/10, stratified, seed 42, saved as `data/processed/split_{train,dev,test}.csv` "
        "(the Colab notebook uses the same files): "
        + ", ".join(f"{n} {len(d)} rows ({d['y'].mean():.0%} abusive)" for n, d in splits.items()) + ".",
        "- \"Latin copy\" = the same rows passed through `engine.translit.geez_to_latin`, to measure "
        "Amharic typed in Latin letters. Real Latin-script Amharic is spelled less regularly than "
        "this, so these numbers are an upper bound for `am_latn`.",
        "",
        "## Models on the public test split",
        "",
        "TF-IDF char_wb (2–5) + LogisticRegression(class_weight=balanced); C chosen on dev "
        f"(plain C={train_meta['plain']['C']}, augmented C={train_meta['augmented']['C']}). "
        "Threshold 0.5. The best model is chosen by mean dev macro-F1 (Ge'ez + Latin copy), "
        "not by the test numbers below.",
        "",
        model_table(results, best),
        "",
        f"**Best: `{best}`.** `models/model.yaml` → `best: "
        f"{'transformer' if best == 'transformer' else 'tfidf'}`; `models/abuse.joblib` = `{best_tfidf}` "
        "(TF-IDF fallback).",
        "",
    ]
    if "transformer" in results:
        L += [f"Transformer metrics: {results['transformer']['origin']}.", ""]
    else:
        L += ["Transformer (`Davlan/afro-xlmr-base`): not trained yet. Run "
              "`notebooks/train_transformer_colab.ipynb` on Colab, unzip into `models/transformer/`, "
              "then re-run this script.", ""]
    L += [
        f"### Thresholds for `{best}` (public test, abusive class)",
        "",
        "classify(): the model *agrees* with a rule at ≥ 0.5; with no rule it marks a message "
        "abusive (severity low, reason `model_score`) at ≥ 0.7.",
        "",
        md_table(pd.DataFrame(thresholds)),
        "",
        "## Engine (`classify()`) on data/gbv/team_messages.csv",
        "",
        "- **type acc**: safe rows must not be abusive; other rows must have the expected type in "
        "`gbv_types` (types come only from rules).",
        "- **abusive-flag acc**: `is_abusive` matches (safe vs not safe). "
        "**rules only** ignores the model-only flags, to show what the model adds.",
        "- **severity acc**: `severity` equals the row's expected severity.",
        "",
    ]
    L += team_section(team, "human", "source=human — FINAL TEST")
    L += team_section(team, "ai", "AI-written rows (chatgpt / claude / gemini) — development only")
    L += [
        "## Lexicon suggestions",
        "",
        f"`data/lexicon_suggestions.csv`: {len(suggestions)} words that appear in ≥ {MIN_DOCS} "
        "AI-written messages of a type, more often than in the other types of the same language, "
        "and that no lexicon entry matches. **Not added automatically**: a native speaker marks "
        "`add_to_lexicon` and copies good ones into `engine/lexicon/*.yaml`. Human rows are excluded.",
        "",
        "## Notes and limits",
        "",
        "- The public data is political / ethnic hate and offense on Twitter, not gender-based "
        "abuse; the model is a generic \"abusive language\" signal. GBV types come from rules only.",
        "- The model was trained on Amharic (Ge'ez + Latin copy); English input gets a score but "
        "the model has seen no English training data.",
        "- uhhlt inter-annotator agreement is moderate (Cohen's κ 0.48, per the paper), which "
        "caps achievable F1.",
    ]
    if meta["skipped"]:
        L += ["- AfriHate (Amharic) is gated on Hugging Face. To add it: accept the terms at "
              "https://huggingface.co/datasets/afrihate/afrihate, run `huggingface-cli login`, then "
              "re-run `training.load_public`, `training.train`, `training.evaluate` (and re-upload "
              "the new split files to Colab)."]
    RESULTS_PATH.write_text("\n".join(L) + "\n", encoding="utf-8")


def main() -> int:
    splits = load_split()
    meta = json.loads((PROCESSED / "public_meta.json").read_text())
    train_meta = json.loads((CANDIDATES / "train_meta.json").read_text())

    results = evaluate_candidates(splits)
    transformer = evaluate_transformer(splits)
    if transformer:
        results["transformer"] = transformer
    best, best_tfidf = choose_best(results)
    install(best, best_tfidf)
    print(f"Best: {best} (TF-IDF fallback: {best_tfidf})")
    thresholds = threshold_table(results[best]) if "test_geez_proba" in results[best] else []

    from engine.classify import classify  # after install(), so the chosen model is loaded

    team = run_team(classify)
    suggestions = lexicon_suggestions(team)
    suggestions.to_csv(SUGGESTIONS_CSV, index=False)
    write_results(meta, train_meta, results, best, best_tfidf, thresholds, team, suggestions)
    print(f"Wrote {RESULTS_PATH.relative_to(ROOT)} and {SUGGESTIONS_CSV.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
