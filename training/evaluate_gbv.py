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


def write(lines: list[str], path: Path = RESULTS_PATH) -> None:
    """Replace the M2d section of RESULTS.md (append it if missing)."""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    block = "\n".join(lines)
    if START in text and END in text:
        before, rest = text.split(START, 1)
        after = rest.split(END, 1)[1]
        text = before + block + after
    else:
        text = text.rstrip("\n") + "\n\n" + block + "\n"
    path.write_text(text, encoding="utf-8")


def main() -> int:
    lines = section()
    write(lines)
    print("\n".join(lines))
    print(f"\nUpdated {RESULTS_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
