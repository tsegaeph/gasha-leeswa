"""Evaluate the trained models and the full engine; write models/RESULTS.md.

    .venv/bin/python -m training.evaluate

1. Public test split (data/processed/split_test.csv) and a Latin-script copy
   of it: macro-F1 and per-class F1 for each candidate model (plain,
   augmented; plus the transformer if models/transformer/ exists).
   Also: CPU time per message, and the model alone on the team messages.
   The transformer is scored locally and checked against the probabilities
   saved by the training notebook (gasha_metrics.json).
2. Picks the best model by mean dev macro-F1 (Ge'ez + Latin copy), so the test
   split stays untouched by the choice. The transformer must beat the best
   TF-IDF model by at least MIN_GAIN to be chosen (it is ~1 GB and far slower
   on CPU). Copies the best TF-IDF model to
   models/abuse.joblib (always kept as the fallback) and writes the chosen
   backend to models/model.yaml, which engine/model.py reads.
3. Runs the engine on data/gbv/team_messages.csv; accuracy per type and per
   language, separately for source=human (final test) and AI-written rows
   (development only), with the list of mistakes. On AI rows the GBV type
   model's probabilities are its out-of-fold (grouped CV) predictions from
   training/train_gbv.py, so no row is scored by a model trained on it.
   BEFORE vs AFTER: models/team_before_m2c.csv holds the predictions of the
   engine at commit 82bb638 (before M2c), ids only.
4. data/lexicon_suggestions.csv: frequent words per type in the AI-written
   rows that the lexicon does not cover. For human review; nothing is added
   automatically. Rows already reviewed (a `keep` value) are preserved.
   Human rows are left out so the final test stays clean.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import time
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import pandas as pd
from sklearn.metrics import f1_score, precision_score, recall_score, roc_auc_score

from training.train import CANDIDATES, PROCESSED, VERSIONS, latin_copy, load_split

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"
RESULTS_PATH = MODELS / "RESULTS.md"
TEAM_CSV = ROOT / "data" / "gbv" / "team_messages.csv"
SUGGESTIONS_CSV = ROOT / "data" / "lexicon_suggestions.csv"
NOTEBOOK_METRICS = "gasha_metrics.json"  # written by the Colab notebook into the model folder
BEFORE_CSV = MODELS / "team_before_m2c.csv"
TYPE_CV_CSV = MODELS / "gbv_types_cv.csv"
TYPE_CV_JSON = MODELS / "gbv_types_cv.json"
TYPE_CV_SCHEME = "grouped"
MIN_GAIN = 0.01  # dev mean macro-F1 the transformer must gain over TF-IDF
TIMING_MESSAGES = 200
REVIEW_COLUMNS = ("add_to_lexicon", "reviewer_note", "keep")

GBV_TYPES = ("threat", "blackmail", "doxxing", "sexual_harassment", "gendered_insult")
LEXICON_CATEGORIES = (*GBV_TYPES, "insult", "exposure_words", "blackmail_condition",
                      "blackmail_demand")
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
        import torch
        import transformers

        start = time.time()
        scorer = engine_model.TransformerModel(folder)
        load_s = time.time() - start
        print("Scoring models/transformer/ on CPU (may take a few minutes)...")
        res = evaluate_scorer(scorer.predict_proba, splits)
        res["origin"] = (f"scored locally on CPU (transformers {transformers.__version__}, "
                         f"torch {torch.__version__}; trained with transformers "
                         f"{scorer.model.config.transformers_version or '?'})")
        res["load_seconds"] = load_s
        res["scorer"] = scorer
        notebook = folder / NOTEBOOK_METRICS
        if notebook.exists():
            ref = json.loads(notebook.read_text())
            diffs = [abs(a - b) for key in ("test_geez_proba", "test_latin_proba")
                     for a, b in zip(res[key], ref.get(key, []))]
            if diffs:
                res["max_diff_vs_notebook"] = max(diffs)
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
    """(best overall, best tfidf) by mean dev macro-F1; the transformer must
    beat the best TF-IDF model by MIN_GAIN to be chosen."""
    best_tfidf = max((k for k in results if k.startswith("tfidf_")),
                     key=lambda k: results[k]["dev_mean_macro_f1"])
    best = best_tfidf
    if ("transformer" in results and results["transformer"]["dev_mean_macro_f1"]
            >= results[best_tfidf]["dev_mean_macro_f1"] + MIN_GAIN):
        best = "transformer"
    return best, best_tfidf


def cpu_ms_per_message(predict, texts: list[str]) -> float:
    """Median wall time of predict([one message]) in ms (one message at a time,
    as a bot would call it)."""
    predict(texts[:2])  # warm-up
    times = []
    for t in texts[:TIMING_MESSAGES]:
        start = time.perf_counter()
        predict([t])
        times.append((time.perf_counter() - start) * 1000)
    return float(pd.Series(times).median())


def team_model_metrics(predict, team_texts: list[str], is_abusive: list[int]) -> dict:
    """The abuse model ALONE on the team messages (safe vs any GBV type)."""
    proba = predict(team_texts)
    y = pd.Series(is_abusive)
    p = pd.Series(proba)
    return {
        "auc": roc_auc_score(y, p),
        "recall_0.5": float((p[y == 1] >= 0.5).mean()),
        "recall_0.7": float((p[y == 1] >= 0.7).mean()),
        "safe_flagged_0.5": int((p[y == 0] >= 0.5).sum()),
        "safe_flagged_0.7": int((p[y == 0] >= 0.7).sum()),
        "n_safe": int((y == 0).sum()),
    }


def compare_backends(results: dict[str, dict], splits) -> None:
    """Add CPU time and team-message metrics to each candidate's results."""
    import joblib

    from engine.normalize import prepare

    team = pd.read_csv(TEAM_CSV, keep_default_na=False)
    team = team[team["source"].str.strip().str.lower() != "human"]
    texts = [prepare(t).clean for t in team["text"]]
    y = [int(t != "safe") for t in team["type"]]
    timing_texts = splits["test"]["text_norm"].tolist()
    for name, res in results.items():
        if name == "transformer":
            if "scorer" not in res:
                continue
            predict = res.pop("scorer").predict_proba
            res["disk_mb"] = sum(f.stat().st_size for f in
                                 (MODELS / "transformer").iterdir()) / 1e6
        else:
            path = CANDIDATES / f"{name.removeprefix('tfidf_')}.joblib"
            start = time.time()
            pipe = joblib.load(path)
            res["load_seconds"] = time.time() - start
            res["disk_mb"] = path.stat().st_size / 1e6
            predict = lambda t, pipe=pipe: pipe.predict_proba(t)[:, 1].tolist()  # noqa: E731
        print(f"Timing {name}...")
        res["ms_per_message"] = cpu_ms_per_message(predict, timing_texts)
        res["team"] = team_model_metrics(predict, texts, y)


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

def type_ok(expected: str, is_abusive: bool, types: list[str]) -> bool:
    """safe rows must not be abusive; other rows must have the expected type."""
    return (not is_abusive) if expected == "safe" else expected in types


def cv_type_proba():
    """type_proba(id, clean) for the engine: out-of-fold probabilities on the
    AI-written rows (no row scored by a model trained on it or its
    translations), the deployed type model for any other row (human rows)."""
    from engine import model as engine_model

    if not TYPE_CV_CSV.exists():
        sys.exit(f"{TYPE_CV_CSV} missing: run `python -m training.train_gbv` first.")
    cv = pd.read_csv(TYPE_CV_CSV)
    cv = cv[cv["scheme"] == TYPE_CV_SCHEME].set_index("id")
    classes = [c for c in cv.columns if c not in ("fold", "scheme")]
    oof = {i: {c: float(row[c]) for c in classes} for i, row in cv.iterrows()}

    def lookup(row_id: str, clean: str):
        return oof[row_id] if row_id in oof else engine_model.type_proba(clean)
    return lookup


def run_team(predict) -> pd.DataFrame:
    """predict(record) -> classify() result dict."""
    df = pd.read_csv(TEAM_CSV, keep_default_na=False)
    rows = []
    for rec in df.to_dict("records"):
        r = predict(rec)
        expected = rec["type"]
        rules_abusive = r["is_abusive"] and r["reasons"] not in (["model_score"], ["type_model"])
        rows.append({
            **rec,
            "group": "human" if rec["source"].strip().lower() == "human" else "ai",
            "pred_types": ",".join(r["gbv_types"]),
            "pred_abusive": r["is_abusive"],
            "pred_severity": r["severity"],
            "pred_lang": r["lang"],
            "reasons": ",".join(r["reasons"]),
            "model_score": r["model_score"],
            "type_ok": type_ok(expected, r["is_abusive"], r["gbv_types"]),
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


def before_after(team_rules: pd.DataFrame, team_full: pd.DataFrame) -> dict[str, str] | None:
    """Type accuracy BEFORE (commit 82bb638) vs AFTER, rules only and full engine,
    by type and by language (AI-written rows)."""
    if not BEFORE_CSV.exists():
        return None
    before = pd.read_csv(BEFORE_CSV, keep_default_na=False)
    base = team_full[team_full["group"] == "ai"][["id", "type", "language"]]
    base = base.merge(before, on="id")

    def ok(abusive_col, types_col, frame):
        return [type_ok(t, str(a) == "True", s.split(",") if s else [])
                for t, a, s in zip(frame["type"], frame[abusive_col], frame[types_col])]
    base["before_rules"] = ok("rules_abusive", "rules_types", base)
    base["before_full"] = ok("full_abusive", "full_types", base)
    base = base.merge(team_rules[["id", "type_ok"]].rename(columns={"type_ok": "after_rules"}), on="id")
    base = base.merge(team_full[["id", "type_ok"]].rename(columns={"type_ok": "after_full"}), on="id")
    cols = {"before_rules": "BEFORE rules only", "before_full": "BEFORE full engine",
            "after_rules": "AFTER rules only", "after_full": "AFTER full engine"}
    out = {}
    for by in ("type", "language"):
        g = base.groupby(by)
        table = pd.DataFrame({"n": g.size(), **{v: g[k].mean() for k, v in cols.items()}})
        table.loc["ALL"] = [len(base), *(base[k].mean() for k in cols)]
        out[by] = md_table(table.reset_index().rename(columns={"index": by}))
    safe = base[base["type"] == "safe"]
    out["safe_false_alarms"] = {v: int((~safe[k]).sum()) for k, v in cols.items()}
    out["n_safe"] = len(safe)
    return out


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
            "example_id", *REVIEW_COLUMNS]
    out = pd.DataFrame(rows, columns=cols)
    out = merge_reviews(out, SUGGESTIONS_CSV)
    return out.sort_values(["type", "lang", "messages_with_type", "messages_other_types"],
                           ascending=[True, True, False, True]).reset_index(drop=True)


def merge_reviews(new: pd.DataFrame, path: Path) -> pd.DataFrame:
    """Keep the human review of the existing CSV: every reviewed row (a `keep`
    or `add_to_lexicon` value) stays as it is, even if its word is now in the
    lexicon; new suggestions are added unreviewed."""
    if not path.exists():
        return new
    old = pd.read_csv(path, keep_default_na=False, dtype=str)
    for col in REVIEW_COLUMNS:
        if col not in old.columns:
            old[col] = ""
    reviewed = old[(old["keep"].str.strip() != "") | (old["add_to_lexicon"].str.strip() != "")]
    if reviewed.empty:
        return new
    key = ["type", "lang", "word"]
    seen = set(map(tuple, reviewed[key].to_numpy()))
    fresh = new[[tuple(r) not in seen for r in new[key].to_numpy()]]
    for col in ("messages_with_type", "messages_other_types"):
        reviewed[col] = pd.to_numeric(reviewed[col])
    return pd.concat([reviewed[new.columns], fresh], ignore_index=True)


# --- report -----------------------------------------------------------------

def _cpu_note() -> str:
    import os
    import platform

    note = f"{os.cpu_count()} logical CPUs ({platform.processor() or platform.machine()})"
    try:
        import torch
        note += f", torch threads {torch.get_num_threads()}"
    except ImportError:
        pass
    return note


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


def comparison_table(results: dict[str, dict], best: str) -> str:
    rows = []
    for name, res in results.items():
        if "ms_per_message" not in res:
            continue
        t = res["team"]
        rows.append({
            "model": name + (" **(chosen)**" if name == best else ""),
            "dev mean macro-F1": res["dev_mean_macro_f1"],
            "test Ge'ez macro-F1": res["test_geez"]["macro_f1"],
            "test Latin macro-F1": res["test_latin"]["macro_f1"],
            "team AUC": t["auc"],
            "team recall ≥0.7": t["recall_0.7"],
            f"team safe flagged ≥0.7 (of {t['n_safe']})": t["safe_flagged_0.7"],
            "CPU ms / message": res["ms_per_message"],
            "load s": res["load_seconds"],
            "disk MB": res["disk_mb"],
        })
    return md_table(pd.DataFrame(rows))


def type_model_section(cv: dict) -> list[str]:
    L = ["## GBV type model (M2c)", "",
         f"`models/gbv_types.joblib`: TF-IDF char_wb (2–5) + LogisticRegression "
         f"(class_weight=balanced, C={cv['C']} fixed, not tuned), 6 classes (safe + 5 GBV "
         f"types), trained on the {cv['rows']} AI-written rows of `data/gbv/team_messages.csv`, "
         "plus a Latin-script copy of every Ge'ez row (`geez_to_latin`, added inside each "
         "training fold only). `python -m training.train_gbv`.", "",
         f"Honest accuracy: {cv['folds']}-fold cross-validation (seed {cv['seed']}), every row "
         "predicted by a model that never saw it. **stratified** = StratifiedKFold by type. "
         "**grouped** = StratifiedGroupKFold: the team rows are translations of each other "
         f"(am / am_latn / en; {cv['groups']} groups), and grouped folds keep all translations "
         "of a message in the same fold. Grouped is the stricter number and the one used "
         "below.", "",
         '"acc" = top class is the expected class. "fires ok" = the classify() rule '
         f"(top class is a GBV type with p ≥ {cv['threshold']}) fires with the right type.", ""]
    for by, label in (("by_type", "type"), ("by_language", "language")):
        rows = []
        for k in cv["grouped"][by]:
            g, st = cv["grouped"][by][k], cv["stratified"][by][k]
            rows.append({label: k, "n": g["n"], "acc stratified": st["accuracy"],
                         "acc grouped": g["accuracy"],
                         "fires ok grouped": g["fires_correct_at_0.6"]})
        rows.append({label: "ALL", "n": cv["rows"], "acc stratified": cv["stratified"]["accuracy"],
                     "acc grouped": cv["grouped"]["accuracy"], "fires ok grouped": ""})
        L += [md_table(pd.DataFrame(rows)), ""]
    g = cv["grouped"]
    L += [f"When it fires (grouped CV) it is right {g['precision_when_fires']:.1%} of the time; "
          f"it fires on {g['safe_false_alarms_at_0.6']} of the "
          f"{g['by_type']['safe']['n']} safe rows. \"safe\" as a top class is weak "
          "(acc above), which is why only GBV classes at ≥ 0.6 are used.", "",
          "**Caveat:** these are AI-written messages, often parallel and formulaic; real "
          "messages (source=human) will score lower.", ""]
    return L


def before_after_section(ba: dict | None, team: pd.DataFrame) -> list[str]:
    L = ["## M2c: BEFORE vs AFTER on the team messages (AI-written rows)", ""]
    if ba is None:
        return L + [f"{BEFORE_CSV.name} missing: no BEFORE numbers.", ""]
    L += ["Type accuracy (safe rows: not flagged; other rows: expected type in `gbv_types`). "
          "BEFORE = engine at commit 82bb638 (`models/team_before_m2c.csv`). **Rules only** = "
          "no models. **Full engine** = rules + abuse model + GBV type model; AFTER uses the "
          "type model's out-of-fold (grouped CV) predictions, BEFORE had no type model.", "",
          "By type:", "", ba["type"], "", "By language:", "", ba["language"], "",
          f"False alarms on the {ba['n_safe']} safe rows: "
          + ", ".join(f"{k}: {v}" for k, v in ba["safe_false_alarms"].items()) + ".", ""]
    ai = team[team["group"] == "ai"]
    fa = ai[(ai["type"] == "safe") & ai["pred_abusive"]]
    L += [f"Remaining false alarms on safe rows (AFTER full engine): {len(fa)}.", ""]
    if not fa.empty:
        show = fa.assign(text=fa["text"].str.slice(0, 80))[
            ["id", "language", "pred_types", "reasons", "model_score", "text"]]
        L += [md_table(show), ""]
    return L


def write_results(meta, train_meta, results, best, best_tfidf, thresholds, team, suggestions,
                  type_cv, ba):
    splits = {n: pd.read_csv(PROCESSED / f"split_{n}.csv", usecols=["y"]) for n in ("train", "dev", "test")}
    L = [
        "# Results: trained models (M2) and GBV-aware engine (M2c)",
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
        "Transformer: `Davlan/afro-xlmr-base` fine-tuned on Kaggle on the same split (3 epochs, "
        "max length 128). Threshold 0.5. The best model is chosen by mean dev macro-F1 (Ge'ez + "
        f"Latin copy), not by the test numbers below; the transformer must gain ≥ {MIN_GAIN} "
        "over the best TF-IDF model to be chosen.",
        "",
        model_table(results, best),
        "",
        f"**Best: `{best}`.** `models/model.yaml` → `best: "
        f"{'transformer' if best == 'transformer' else 'tfidf'}`; `models/abuse.joblib` = `{best_tfidf}` "
        "(TF-IDF fallback).",
        "",
    ]
    if "transformer" in results:
        tr = results["transformer"]
        L += [f"Transformer metrics: {tr['origin']}."]
        if "max_diff_vs_notebook" in tr:
            L += [f"Local CPU probabilities match the notebook's saved test probabilities "
                  f"(max abs difference {tr['max_diff_vs_notebook']:.4f}), so the model loads "
                  "and predicts correctly here."]
        L += [""]
    if any("ms_per_message" in r for r in results.values()):
        L += ["### Comparison: TF-IDF vs transformer", "",
              "Team columns: the abuse model ALONE on the AI-written team messages (safe vs any "
              "GBV type). CPU ms / message: median of one-message calls (as the bots call it) "
              f"over {TIMING_MESSAGES} test messages, {_cpu_note()}.", "",
              comparison_table(results, best), ""]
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
    ]
    L += type_model_section(type_cv)
    L += before_after_section(ba, team)
    L += [
        "## Engine (`classify()`) on data/gbv/team_messages.csv",
        "",
        "- **type acc**: safe rows must not be abusive; other rows must have the expected type in "
        "`gbv_types` (types from rules, else the GBV type model; out-of-fold on AI rows).",
        "- **abusive-flag acc**: `is_abusive` matches (safe vs not safe). "
        "**rules only** ignores flags from a model alone (abuse model or type model).",
        "- **severity acc**: `severity` equals the row's expected severity.",
        "",
    ]
    L += team_section(team, "human", "source=human — FINAL TEST")
    L += team_section(team, "ai", "AI-written rows (chatgpt / claude / gemini) — development only")
    L += [
        "## Lexicon suggestions",
        "",
        f"`data/lexicon_suggestions.csv`: {len(suggestions)} rows — words that appear in ≥ "
        f"{MIN_DOCS} AI-written messages of a type, more often than in the other types of the "
        "same language, and that no lexicon entry matched when suggested. **Not added "
        "automatically**: a native speaker sets `keep` and good ones are copied into "
        "`engine/lexicon/*.yaml` (marked `keep=yes` there). Reviewed rows are kept when the "
        "file is regenerated. Human rows are excluded.",
        "",
        "## Notes and limits",
        "",
        "- The public data is political / ethnic hate and offense on Twitter, not gender-based "
        "abuse; the abuse model is a generic \"abusive language\" signal. GBV types come from "
        "rules, else the small GBV type model.",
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

    compare_backends(results, splits)

    from engine import model as engine_model
    from engine.classify import classify_with  # after install(), so the chosen model is loaded

    engine_model.load_model.cache_clear()
    type_proba = cv_type_proba()
    team = run_team(lambda rec: classify_with(
        rec["text"], score=engine_model.score,
        type_proba=lambda clean: type_proba(rec["id"], clean)))
    team_rules = run_team(lambda rec: classify_with(
        rec["text"], score=lambda _: None, type_proba=lambda _: None))
    ba = before_after(team_rules, team)
    type_cv = json.loads(TYPE_CV_JSON.read_text())
    suggestions = lexicon_suggestions(team)
    suggestions.to_csv(SUGGESTIONS_CSV, index=False)
    write_results(meta, train_meta, results, best, best_tfidf, thresholds, team, suggestions,
                  type_cv, ba)
    print(f"Wrote {RESULTS_PATH.relative_to(ROOT)} and {SUGGESTIONS_CSV.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
