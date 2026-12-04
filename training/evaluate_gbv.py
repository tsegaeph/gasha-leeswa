"""M2d: evaluate the GBV engine per context and update models/RESULTS.md (fast).

    .venv/bin/python -m training.evaluate_gbv

Runs data/gbv/team_messages.csv through classify_with() in both contexts
("gasha": sensitive, "zebegna": cautious), rules only and full engine, and
compares with BEFORE = the engine at commit 89be8f1 (models/team_before_m2d.csv,
ids and predictions only; that engine has no context, so BEFORE is the same for
both columns). It was made once by checking out 89be8f1 in a separate git
worktree and running its classify_with() on every row, rules only
(no models) and full (its deployed models).

Honesty:
- split=train rows: the GBV type model's probabilities are its out-of-fold
  GroupKFold predictions (models/gbv_types_cv.csv, training/train_gbv.py), so
  no row is scored by a model trained on it or on its translations.
- split=test rows (the final test, added later by teammates): the deployed
  model. Reported separately; never used for any choice.
- BEFORE full engine uses the old deployed type model, which was trained on
  318 of these rows (the AI-written ones), so BEFORE full is optimistic.
- The M2d rules were written while looking at split=train rows, so rule
  accuracy on them is optimistic too; split=test is the honest check.

The section between the M2d markers in models/RESULTS.md is replaced (the
rest of the file is left as it is); training.evaluate writes the same section
when it regenerates the whole file.

M2e (human-data fixes): a second section compares the M2d engine (commit
0353112, models/team_before_m2e.csv, made the same way as the M2d BEFORE file)
with the current engine, with the source=human rows first. A third section,
"Type model: TF-IDF vs transformer", is rebuilt from
models/gbv_transformer/gbv_cv_results.json (Kaggle, git-ignored) when that
file is present; the transformer itself is never loaded.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"
RESULTS_PATH = MODELS / "RESULTS.md"
TEAM_CSV = ROOT / "data" / "gbv" / "team_messages.csv"
BEFORE_CSV = MODELS / "team_before_m2d.csv"
BEFORE_COMMIT = "89be8f1"
TYPE_CV_CSV = MODELS / "gbv_types_cv.csv"
TYPE_CV_JSON = MODELS / "gbv_types_cv.json"
CONTEXTS = ("gasha", "zebegna")
START, END = "<!-- M2d:start -->", "<!-- M2d:end -->"
M2E_START, M2E_END = "<!-- M2e:start -->", "<!-- M2e:end -->"
TF_START, TF_END = "<!-- M2e-transformer:start -->", "<!-- M2e-transformer:end -->"
BEFORE_M2E_CSV = MODELS / "team_before_m2e.csv"
BEFORE_M2E_COMMIT = "0353112"
TRANSFORMER_DIR = MODELS / "gbv_transformer"
TRANSFORMER_CV_JSON = TRANSFORMER_DIR / "gbv_cv_results.json"
# Transformer CPU speed: not re-measured here (the transformer is never
# loaded). Same base model (afro-xlmr-base) measured in M2c on this machine:
# median of one-message calls, 16 logical CPUs, torch threads 8.
TRANSFORMER_MS = 86.9
HUMAN_SENTENCES = (
    "I'll post your nudes in the group", "Wey birrun laki wey photown lilkekew",
    "Mtnorew ezih new hiduna agignuat", "Seferua bezi bekul new yhew adrashawa",
)

SENTENCES = (
    "what are u wearing now", "send pictures", "are you alone? send a pic",
    "send me the wedding pictures", "I'm outside your house right now",
    "I'm outside your house, come out let's go 🚗", "you'll regret this",
    "I won't hurt you, I promise", "Mn lebseshal ahun konjit", "Ye sergun photo lakilgn",
)


def type_ok(expected: str, is_abusive: bool, types: list[str]) -> bool:
    """safe rows must not be abusive; other rows must have the expected type."""
    return (not is_abusive) if expected == "safe" else expected in types


def fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:.3f}"
    return str(v).replace("|", "\\|").replace("\n", " ")


def md_table(df: pd.DataFrame) -> str:
    head = "| " + " | ".join(map(str, df.columns)) + " |"
    sep = "|" + "---|" * len(df.columns)
    body = ["| " + " | ".join(fmt(v) for v in row) + " |" for row in df.itertuples(index=False)]
    return "\n".join([head, sep, *body])


def load_team() -> pd.DataFrame:
    df = pd.read_csv(TEAM_CSV, keep_default_na=False)
    df["split"] = df["split"].str.strip().str.lower()
    return df


def oof_type_proba():
    """type_proba(id, clean): out-of-fold probabilities for split=train rows,
    the deployed type model for any other row (split=test)."""
    from engine import model as engine_model

    if not TYPE_CV_CSV.exists():
        sys.exit(f"{TYPE_CV_CSV} missing: run `python -m training.train_gbv` first.")
    cv = pd.read_csv(TYPE_CV_CSV).set_index("id")
    classes = [c for c in cv.columns if c not in ("fold", "scheme")]
    oof = {i: {c: float(row[c]) for c in classes} for i, row in cv.iterrows()}

    def lookup(row_id: str, clean: str):
        return oof[row_id] if row_id in oof else engine_model.type_proba(clean)
    return lookup


def run(team: pd.DataFrame, context: str | None, full: bool, type_proba=None) -> pd.DataFrame:
    """classify_with() on every row; ids, predictions and correctness only."""
    from engine import model as engine_model
    from engine.classify import classify_with

    rows = []
    for rec in team.to_dict("records"):
        if full:
            r = classify_with(rec["text"], score=engine_model.score, context=context,
                              type_proba=lambda clean, i=rec["id"]: type_proba(i, clean))
        else:
            r = classify_with(rec["text"], score=lambda _: None, type_proba=lambda _: None,
                              context=context)
        rows.append({"id": rec["id"], "abusive": r["is_abusive"],
                     "types": ",".join(r["gbv_types"]), "confidence": r["confidence"],
                     "reasons": ",".join(r["reasons"]),
                     "ok": type_ok(rec["type"], r["is_abusive"], r["gbv_types"])})
    return pd.DataFrame(rows)


def before_columns(team: pd.DataFrame) -> dict[str, pd.Series] | None:
    if not BEFORE_CSV.exists():
        return None
    before = team[["id", "type"]].merge(pd.read_csv(BEFORE_CSV, keep_default_na=False),
                                        on="id", how="left")

    def ok(abusive_col, types_col):
        return pd.Series([type_ok(t, str(a) == "True", s.split(",") if s else [])
                          for t, a, s in zip(before["type"], before[abusive_col],
                                             before[types_col])], index=team.index)
    return {"BEFORE rules": ok("rules_abusive", "rules_types"),
            "BEFORE full": ok("full_abusive", "full_types")}


def evaluate(team: pd.DataFrame) -> dict:
    type_proba = oof_type_proba()
    runs = {}
    for ctx in CONTEXTS:
        runs[f"{ctx} rules"] = run(team, ctx, full=False)
        runs[f"{ctx} full"] = run(team, ctx, full=True, type_proba=type_proba)
    return {"runs": runs, "before": before_columns(team)}


def comparison(team: pd.DataFrame, ev: dict, rows: pd.Series) -> dict[str, str]:
    """Type accuracy tables (by type, by language) for the selected rows."""
    cols = dict(ev["before"] or {})
    cols.update({f"AFTER {k}": v["ok"].set_axis(team.index) for k, v in ev["runs"].items()})
    t = team[rows]
    out = {}
    for by in ("type", "language"):
        g = t.groupby(by)
        table = pd.DataFrame({"n": g.size(), **{k: g.apply(lambda x, c=c: c[x.index].mean())
                                                 for k, c in cols.items()}})
        table.loc["ALL"] = [len(t), *(c[t.index].mean() for c in cols.values())]
        out[by] = md_table(table.reset_index().rename(columns={"index": by}))
    safe = t[t["type"] == "safe"]
    out["safe_false_alarms"] = {k: int((~c[safe.index]).sum()) for k, c in cols.items()}
    out["n_safe"] = len(safe)
    return out


def false_alarm_table(team: pd.DataFrame, ev: dict, rows: pd.Series) -> dict[str, pd.DataFrame]:
    out = {}
    for ctx in CONTEXTS:
        r = ev["runs"][f"{ctx} full"].set_axis(team.index)
        fa = team[rows & (team["type"] == "safe") & r["abusive"]]
        out[ctx] = pd.DataFrame({
            "id": fa["id"], "lang": fa["language"], "types": r.loc[fa.index, "types"],
            "confidence": r.loc[fa.index, "confidence"], "reasons": r.loc[fa.index, "reasons"],
            "text": fa["text"].str.slice(0, 70)})
    return out


def zebegna_review(team: pd.DataFrame, ev: dict, rows: pd.Series) -> dict:
    """In zebegna, flags with confidence low go to admin review only."""
    r = ev["runs"]["zebegna full"].set_axis(team.index)[rows]
    flagged = r[r["abusive"]]
    safe = team[rows]["type"] == "safe"
    return {"flagged": len(flagged), "low": int((flagged["confidence"] == "low").sum()),
            "safe_flagged": int((r["abusive"] & safe).sum()),
            "safe_flagged_action": int((r["abusive"] & safe & (r["confidence"] != "low")).sum())}


def sentence_rows() -> pd.DataFrame:
    from engine.classify import classify

    rows = []
    for s in SENTENCES:
        for ctx in CONTEXTS:
            r = classify(s, context=ctx)
            rows.append({"sentence": s, "context": ctx, "abusive": r["is_abusive"],
                         "types": ",".join(r["gbv_types"]) or "–", "severity": r["severity"],
                         "confidence": r["confidence"], "reasons": ",".join(r["reasons"]) or "–"})
    return pd.DataFrame(rows)


def cv_section(cv: dict) -> list[str]:
    g = cv["grouped"]
    thr = cv["thresholds"]
    L = ["### GBV type model: GroupKFold cross-validation", "",
         f"`models/gbv_types.joblib`: TF-IDF char_wb (2–5) + LogisticRegression "
         f"(class_weight=balanced, C={cv['C']} fixed, not tuned), {len(cv['classes'])} classes "
         f"({', '.join(cv['classes'])}), trained on the {cv['rows']} split=train rows of "
         "`data/gbv/team_messages.csv` from all sources (AI-written, human, human_translated), "
         "plus a Latin-script copy of every Ge'ez row added inside each training fold only "
         "(a copy stays in its original row's fold). `python -m training.train_gbv`.", "",
         f"GroupKFold({cv['folds']}) on the `group` column ({cv['groups']} groups: rows of a "
         "group are the same message in different languages), so a row's translations are never "
         "in its training fold. \"acc\" = top class is the expected class; \"fires ok\" = the "
         f"classify() rule fires with the right type (gasha p ≥ {thr['gasha']}, zebegna p ≥ "
         f"{thr['zebegna']}).", ""]
    for by, label in (("by_type", "type"), ("by_language", "language"), ("by_source", "source")):
        rows = [{label: k, "n": v["n"], "acc": v["accuracy"],
                 "fires ok gasha": v["fires_correct_gasha"],
                 "fires ok zebegna": v["fires_correct_zebegna"]} for k, v in g[by].items()]
        rows.append({label: "ALL", "n": g["n"], "acc": g["accuracy"],
                     "fires ok gasha": "", "fires ok zebegna": ""})
        L += [md_table(pd.DataFrame(rows)), ""]
    h = g.get("human")
    if h:
        L += [f"**source=human rows (real human writing): acc {h['accuracy']:.3f}** "
              f"(n={h['n']}) vs {g['accuracy']:.3f} overall.", ""]
    L += [f"When it fires it is right {g['precision_when_fires_gasha']:.1%} (gasha) / "
          f"{g['precision_when_fires_zebegna']:.1%} (zebegna) of the time; on its own it would "
          f"fire on {g['safe_false_alarms_gasha']} (gasha) / {g['safe_false_alarms_zebegna']} "
          f"(zebegna) of the {g['by_type']['safe']['n']} safe rows (rules and safe exemptions "
          "stop some of these in the full engine, below).", ""]
    return L


def section(team: pd.DataFrame | None = None) -> list[str]:
    """The M2d markdown section (also used by training.evaluate)."""
    team = load_team() if team is None else team
    cv = json.loads(TYPE_CV_JSON.read_text())
    ev = evaluate(team)
    train = team["split"] == "train"
    test = team["split"] == "test"
    L = [START, "## M2d: subtle GBV, stalking/control, context-aware sensitivity", "",
         f"Data: `data/gbv/team_messages.csv`, {len(team)} rows ({int(train.sum())} split=train, "
         f"{int(test.sum())} split=test), 7 GBV types incl. the new `stalking_control`.", ""]
    L += cv_section(cv)

    ba = comparison(team, ev, train)
    L += ["### BEFORE vs AFTER, split=train rows, per context", "",
          f"Type accuracy (safe rows: not flagged; other rows: expected type in `gbv_types`). "
          f"BEFORE = engine at commit {BEFORE_COMMIT} (no context; `models/team_before_m2d.csv`); "
          "its **full** column uses the old deployed type model, which was trained on the 318 "
          "AI-written rows among these, so it is optimistic. AFTER **rules** = no models; "
          "AFTER **full** = rules + abuse model + GBV type model (out-of-fold). The M2d rules "
          "were written while reading split=train rows, so AFTER rules is optimistic too: "
          "split=test is the honest check.", "",
          "By type:", "", ba["type"], "", "By language:", "", ba["language"], "",
          f"False alarms on the {ba['n_safe']} safe rows: "
          + ", ".join(f"{k}: {v}" for k, v in ba["safe_false_alarms"].items()) + ".", ""]
    human = train & (team["source"] == "human")
    if human.any():
        hb = comparison(team, ev, human)
        L += ["source=human rows only (real human writing, also in split=train):", "",
              hb["type"], ""]
    zr = zebegna_review(team, ev, train)
    L += [f"Zebegna: {zr['flagged']} rows flagged, {zr['low']} of them with confidence low "
          "(subtle-only: admin review, never automatic action). Safe rows flagged: "
          f"{zr['safe_flagged']}, of which {zr['safe_flagged_action']} with confidence ≥ medium.",
          ""]
    for ctx, fa in false_alarm_table(team, ev, train).items():
        L += [f"Remaining false alarms on safe rows, AFTER full engine, context={ctx}: "
              f"{len(fa)}.", ""]
        if not fa.empty:
            L += [md_table(fa), ""]

    L += ["### Final test (split=test)", ""]
    if not test.any():
        L += ["**No split=test rows yet** — teammates will add them. Until then there is no "
              "final test number; every number above is development (split=train). Re-run "
              "`python -m training.evaluate_gbv` once they are added.", ""]
    else:
        tb = comparison(team, ev, test)
        L += ["Deployed type model (never trained on these rows).", "", "By type:", "",
              tb["type"], "", "By language:", "", tb["language"], "",
              "False alarms on safe rows: "
              + ", ".join(f"{k}: {v}" for k, v in tb["safe_false_alarms"].items()) + ".", ""]

    L += ["### The 10 check sentences (deployed models)", "", md_table(sentence_rows()), "", END]
    return L


def m2e_before(team: pd.DataFrame) -> dict[str, pd.Series] | None:
    """Correctness of the M2d engine (BEFORE_M2E_CSV) per run, aligned to team."""
    if not BEFORE_M2E_CSV.exists():
        return None
    b = team[["id", "type"]].merge(pd.read_csv(BEFORE_M2E_CSV, keep_default_na=False),
                                   on="id", how="left")
    out = {}
    for ctx in CONTEXTS:
        for kind in ("rules", "full"):
            k = f"{ctx}_{kind}"
            out[f"M2d {ctx} {kind}"] = pd.Series(
                [type_ok(t, str(a) == "True", s.split(",") if s else [])
                 for t, a, s in zip(b["type"], b[k + "_abusive"], b[k + "_types"])],
                index=team.index)
    return out


def _acc_table(team: pd.DataFrame, cols: dict[str, pd.Series], rows: pd.Series) -> str:
    t = team[rows]
    g = t.groupby("type")
    table = pd.DataFrame({"n": g.size(), **{k: g.apply(lambda x, c=c: c[x.index].mean())
                                             for k, c in cols.items()}})
    table.loc["ALL"] = [len(t), *(c[t.index].mean() for c in cols.values())]
    return md_table(table.reset_index().rename(columns={"index": "type"}))


def human_sentence_rows() -> pd.DataFrame:
    from engine.classify import classify

    rows = []
    for s in HUMAN_SENTENCES:
        for ctx in CONTEXTS:
            r = classify(s, context=ctx)
            rows.append({"sentence": s, "context": ctx, "types": ",".join(r["gbv_types"]) or "–",
                         "severity": r["severity"], "confidence": r["confidence"],
                         "reasons": ",".join(r["reasons"]) or "–"})
    return pd.DataFrame(rows)


def m2e_section(team: pd.DataFrame | None = None, ev: dict | None = None) -> list[str]:
    """M2d engine vs current engine (M2e), source=human rows first."""
    team = load_team() if team is None else team
    ev = evaluate(team) if ev is None else ev
    train = team["split"] == "train"
    human = train & (team["source"] == "human")
    safe = train & (team["type"] == "safe")
    before = m2e_before(team) or {}
    now = {f"M2e {k}": v["ok"].set_axis(team.index) for k, v in ev["runs"].items()}
    cols = {**before, **now}
    order = [f"{v} {c} {k}" for c in CONTEXTS for v in ("M2d", "M2e") for k in ("rules", "full")]
    cols = {k: cols[k] for k in order if k in cols}

    L = [M2E_START, "## M2e: human-data fixes", "",
         "New rules (`engine/lexicon/patterns.yaml`, `engine/rules.py`): intimate/private image "
         "threats without a condition (`image_threat`), Amharic \"either ... or ...\" "
         "(`either_or_demand`), \"your family hasn't seen the private ones\" + money/demand "
         "(`unseen_private_plus_demand`) → blackmail; her location + \"here it is\" or a call "
         "to action (`location_doxxing`) → doxxing. Model-only flags (no rule fired) keep "
         "severity low, and Gasha shows them as a \"possible concern\".", "",
         f"M2d = engine at commit {BEFORE_M2E_COMMIT} (`models/team_before_m2e.csv`); M2e = "
         "current engine. Same rows, same out-of-fold type model probabilities. **rules** = no "
         "models; **full** = rules + abuse model + GBV type model. The new rules were written "
         "from the source=human rows, so their numbers here are development numbers, not a "
         "final test.", "",
         f"### source=human rows (n={int(human.sum())}), type accuracy", "",
         _acc_table(team, cols, human), "",
         "### All split=train rows, type accuracy", "", _acc_table(team, cols, train), "",
         f"### Safe false alarms (of {int(safe.sum())} safe rows)", ""]
    fa = pd.DataFrame([{"run": k, "false alarms": int((~c[safe]).sum())}
                       for k, c in cols.items()])
    L += [md_table(fa), ""]
    for ctx in CONTEXTS:
        r = ev["runs"][f"{ctx} full"].set_axis(team.index)
        flagged = r[safe & r["abusive"]]
        model_only = flagged["reasons"].apply(
            lambda s: bool(s) and set(s.split(",")) <= {"type_model", "model_score"})
        how = ("Gasha says \"possible concern\"" if ctx == "gasha"
               else "confidence low: admin review only")
        L.append(f"- {ctx}: {len(flagged)} safe rows flagged by the full engine, "
                 f"{int(model_only.sum())} of them by a model alone (severity low; {how}).")
    L += ["", "### The exact human sentences (deployed models)", "",
          md_table(human_sentence_rows()), "", M2E_END]
    return L


def transformer_section() -> list[str] | None:
    """TF-IDF vs the Kaggle afro-xlmr GBV type model, from its CV results JSON."""
    if not TRANSFORMER_CV_JSON.exists():
        return None
    import numpy as np

    d = json.loads(TRANSFORMER_CV_JSON.read_text())
    tf, tr = d["tfidf"], d["transformer"]
    team = load_team().set_index("id")
    ids = [i for i in d["ids"] if i in team.index]
    rows = team.loc[ids]
    pred = np.array(d["labels"])[np.argmax(np.array(d["transformer_oof_proba"])[
        [d["ids"].index(i) for i in ids]], axis=1)]
    human = (rows["source"] == "human").to_numpy()
    tr_human = float((pred[human] == rows["type"].to_numpy()[human]).mean()) if human.any() else None
    n_safe = int((rows["type"] == "safe").sum())
    size_tr = sum(f.stat().st_size for f in TRANSFORMER_DIR.iterdir() if f.is_file()) / 1e6
    size_tf = (MODELS / "gbv_types.joblib").stat().st_size / 1e6
    tf_ms = _tfidf_type_ms(team)

    def cell(v, digits=3):
        if isinstance(v, str):
            return v
        return str(v) if isinstance(v, int) else f"{v:.{digits}f}"

    def row(metric, a, b, digits=3):
        return {"metric": metric, "TF-IDF": cell(a, digits), "transformer": cell(b, digits)}

    out = [row("accuracy", tf["accuracy"], tr["accuracy"]),
           row("macro-F1", tf["macro_f1"], tr["macro_f1"])]
    out += [row(f"type: {t}", tf["per_type"][t], tr["per_type"][t]) for t in d["labels"]]
    out += [row(f"language: {l}", tf["per_language"][l], tr["per_language"][l])
            for l in tf["per_language"]]
    out += [row(f"safe false alarms (of {n_safe})", tf["safe_false_alarms"],
                tr["safe_false_alarms"]),
            row("source=human rows accuracy", "–", tr_human),
            row("size on disk (MB)", size_tf, size_tr, 1),
            row("CPU ms / message", tf_ms, TRANSFORMER_MS, 1)]
    L = [TF_START, "## Type model: TF-IDF vs transformer", "",
         f"`models/gbv_transformer/`: `{d['model_name']}` fine-tuned on Kaggle as a "
         f"{len(d['labels'])}-class GBV type model. Both models scored on the **same** "
         f"{d['folds']}-fold CV split grouped by `{d['grouped_by']}` ({d['n_rows']} rows of "
         "`data/gbv/team_messages.csv`), from `models/gbv_transformer/gbv_cv_results.json` "
         "(per type and per language = share of rows with the right top class). "
         "source=human: transformer out-of-fold predictions from the same JSON (it has no "
         "per-row TF-IDF predictions on these folds). Size: model files on disk. Speed: TF-IDF "
         "measured here (median of one-message `type_proba` calls); transformer = the same "
         f"afro-xlmr-base measured in M2c ({TRANSFORMER_MS} ms), not re-measured: it is not "
         "loaded.", "", md_table(pd.DataFrame(out)), "",
         "**Decision: TF-IDF stays the default type model.** The transformer is lower on "
         "accuracy and macro-F1, on Amharic in both scripts, and on blackmail, doxxing, "
         "sexual harassment and stalking/control; it has the same safe false alarms, and is "
         "~1,500× larger and over 100× slower on CPU. It wins only on English and threat. The "
         "engine never loads it; `models/gbv_transformer/` is git-ignored.", "", TF_END]
    return L


def _tfidf_type_ms(team: pd.DataFrame) -> float:
    import statistics
    import time

    from engine import model as engine_model
    from engine.normalize import prepare

    clean = [prepare(t).clean for t in team["text"].head(200)]
    engine_model.type_proba(clean[0])  # load once
    times = []
    for c in clean:
        t0 = time.perf_counter()
        engine_model.type_proba(c)
        times.append((time.perf_counter() - t0) * 1000)
    return statistics.median(times)


def write(lines: list[str], path: Path = RESULTS_PATH, start: str = START,
          end: str = END) -> None:
    """Replace the section between `start` and `end` in RESULTS.md (append it if missing)."""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    block = "\n".join(lines)
    if start in text and end in text:
        before, rest = text.split(start, 1)
        after = rest.split(end, 1)[1]
        text = before + block + after
    else:
        text = text.rstrip("\n") + "\n\n" + block + "\n"
    path.write_text(text, encoding="utf-8")


def write_m2e(previous: str = "") -> list[str]:
    """Write the M2e and transformer sections. Without the (git-ignored)
    transformer JSON, the transformer table from `previous` (the old
    RESULTS.md text) or the current file is kept."""
    m2e = m2e_section()
    write(m2e, start=M2E_START, end=M2E_END)
    tf = transformer_section()
    if tf is None:
        old = previous or (RESULTS_PATH.read_text(encoding="utf-8")
                           if RESULTS_PATH.exists() else "")
        if TF_START in old and TF_END in old:
            tf = [TF_START + old.split(TF_START, 1)[1].split(TF_END, 1)[0] + TF_END]
    if tf:
        write(tf, start=TF_START, end=TF_END)
    return m2e + (tf or [])


def main() -> int:
    lines = section()
    write(lines)
    print("\n".join(lines))
    print("\n".join(write_m2e()))
    if not TRANSFORMER_CV_JSON.exists():
        print(f"\n{TRANSFORMER_CV_JSON.relative_to(ROOT)} missing: transformer table kept as is.")
    print(f"\nUpdated {RESULTS_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
