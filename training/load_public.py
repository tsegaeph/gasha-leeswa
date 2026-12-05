"""Download public Amharic abuse datasets from Hugging Face -> data/processed/public.csv.

    .venv/bin/python -m training.load_public

Sources (research datasets of public tweets; no survivor data):
- AfriHate, Amharic part ("afrihate/afrihate", fallback "Davlan/afrihate").
  The repo is gated: accept its terms on huggingface.co, then run
  `huggingface-cli login` (or set HF_TOKEN). Skipped with a message otherwise.
- "uhhlt/amharichatespeechranlp" (Ayele et al., RANLP 2023).

Labels are mapped to "abusive" (hate, abusive, offensive) or "normal"; the
original label and the source are kept. Raw downloads go to data/raw/
(git-ignored). Personal details are scrubbed before anything else (scrub()):
@handles -> @USER, links -> URL, phone numbers -> PHONE. Duplicates (same
normalized text) are removed; texts that appear with conflicting labels are
dropped.
"""

from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
OUT_PATH = ROOT / "data" / "processed" / "public.csv"
META_PATH = ROOT / "data" / "processed" / "public_meta.json"

AFRIHATE_REPOS = ("afrihate/afrihate", "Davlan/afrihate")
UHHLT_REPO = "uhhlt/amharichatespeechranlp"

ABUSIVE_LABELS = ("hate", "abus", "offens")  # prefixes: hate, abuse/abusive, offensive
NORMAL_LABELS = ("normal", "neutral", "none", "not")
TEXT_COLUMNS = ("text", "tweet", "sentence", "content")
LABEL_COLUMNS = ("label", "labels", "class", "category")
SPLIT_FILES = ("train", "dev", "validation", "test")


# Personal details in public tweets, replaced before training (scrub()).
USER, URL, PHONE = "@USER", "URL", "PHONE"
_SCRUB_URL = re.compile(r"(?i)\bhttps?://\S+|\bwww\.\S+|\b[a-z0-9-]+\.(?:com|org|net|et|io|ly|me)\b(?:/\S*)?")
_SCRUB_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_SCRUB_HANDLE = re.compile(r"(?<![\w.])@\w+")
_SCRUB_PHONE = re.compile(r"(?<![\w])\+?\d(?:[\s\-.]?\d){8,}(?![\w])")  # 9+ digits, maybe spaced


def scrub(text: str) -> str:
    """Replace e-mail addresses and @handles with @USER, links with URL and
    phone numbers (9+ digits, any country, spaces/dashes/dots allowed) with
    PHONE. Idempotent."""
    text = _SCRUB_EMAIL.sub(USER, str(text))
    text = _SCRUB_URL.sub(URL, text)
    text = _SCRUB_HANDLE.sub(USER, text)
    return _SCRUB_PHONE.sub(PHONE, text)


def map_label(label: str) -> str | None:
    """'abusive', 'normal' or None (unknown label, row dropped)."""
    lab = str(label).strip().lower().removeprefix("__label__")
    if lab.startswith(ABUSIVE_LABELS):
        return "abusive"
    if lab.startswith(NORMAL_LABELS):
        return "normal"
    return None


def _license(api, repo: str) -> str:
    try:
        card = api.dataset_info(repo).card_data
        lic = getattr(card, "license", None) if card else None
    except Exception:  # noqa: BLE001 - informational only
        lic = None
    return str(lic) if lic else "not declared on the dataset card"


def _read_tsv(path: Path) -> pd.DataFrame:
    """Read a TSV with or without a header row; return columns text, orig_label."""
    df = pd.read_csv(path, sep="\t", quoting=csv.QUOTE_NONE, dtype=str, header=None,
                     keep_default_na=False, on_bad_lines="skip")
    first = [c.strip().lower() for c in df.iloc[0]]
    if any(c in TEXT_COLUMNS for c in first) and any(c in LABEL_COLUMNS for c in first):
        df.columns = first
        df = df.iloc[1:]
        text_col = next(c for c in first if c in TEXT_COLUMNS)
        label_col = next(c for c in first if c in LABEL_COLUMNS)
    else:  # headerless: the label column is the one with few distinct values
        label_col = min(df.columns, key=lambda c: df[c].nunique())
        text_col = max(df.columns, key=lambda c: df[c].str.len().mean())
    return pd.DataFrame({"text": df[text_col], "orig_label": df[label_col]})


def _download(repo: str, files: list[str], dest: Path) -> list[Path]:
    from huggingface_hub import hf_hub_download

    return [Path(hf_hub_download(repo, f, repo_type="dataset", local_dir=dest)) for f in files]


def load_afrihate(api) -> tuple[pd.DataFrame | None, str, str]:
    """(rows, repo used, license); rows is None when no repo is accessible."""
    from huggingface_hub.errors import GatedRepoError, RepositoryNotFoundError

    for repo in AFRIHATE_REPOS:
        try:
            files = api.list_repo_files(repo, repo_type="dataset")
        except RepositoryNotFoundError:
            print(f"  {repo}: not found")
            continue
        amh = [f for f in files if "amh" in f.lower() and f.endswith((".tsv", ".csv"))
               and any(s in Path(f).stem.lower() for s in SPLIT_FILES)]
        if not amh:
            print(f"  {repo}: no Amharic split files in {files[:10]}...")
            continue
        try:
            paths = _download(repo, amh, RAW_DIR / "afrihate")
        except GatedRepoError:
            print(f"  {repo}: GATED. Accept the terms at https://huggingface.co/datasets/{repo}"
                  " then run `huggingface-cli login` and re-run this script. Skipping.")
            return None, repo, _license(api, repo)
        frames = []
        for p in paths:
            df = _read_tsv(p) if p.suffix == ".tsv" else pd.read_csv(p, dtype=str)
            df["orig_split"] = p.stem
            frames.append(df)
        return pd.concat(frames, ignore_index=True), repo, _license(api, repo)
    return None, "", ""


def load_uhhlt(api) -> tuple[pd.DataFrame, str]:
    paths = _download(UHHLT_REPO, [f"{s}.tsv" for s in ("train", "dev", "test")], RAW_DIR / "uhhlt")
    frames = []
    for p in paths:
        df = _read_tsv(p)
        df["orig_split"] = p.stem
        frames.append(df)
    return pd.concat(frames, ignore_index=True), _license(api, UHHLT_REPO)


_SPACES = re.compile(r"\s+")


def dedup_key(text: str) -> str:
    from engine.normalize import normalize

    return normalize(text)[0]


def build(frames: list[pd.DataFrame]) -> tuple[pd.DataFrame, dict[str, int]]:
    df = pd.concat(frames, ignore_index=True)
    df["text"] = df["text"].map(lambda t: _SPACES.sub(" ", scrub(t)).strip())
    df["label"] = df["orig_label"].map(map_label)
    stats = {"rows_downloaded": len(df), "unknown_label": int(df["label"].isna().sum())}
    df = df[df["label"].notna() & (df["text"].str.len() > 0)].copy()
    df["_key"] = df["text"].map(dedup_key)
    conflicting = df.groupby("_key")["label"].nunique()
    conflicting = set(conflicting[conflicting > 1].index)
    stats["conflicting_label_rows"] = int(df["_key"].isin(conflicting).sum())
    df = df[~df["_key"].isin(conflicting)]
    before = len(df)
    df = df.drop_duplicates("_key")
    stats["duplicates_removed"] = before - len(df)
    cols = ["text", "label", "orig_label", "source", "orig_split"]
    return df[cols].reset_index(drop=True), stats


def main() -> int:
    from huggingface_hub import HfApi

    api = HfApi()
    frames, licenses = [], {}

    print("AfriHate (Amharic):")
    afri, repo, lic = load_afrihate(api)
    if repo:
        licenses[repo] = lic
    if afri is not None:
        afri["source"] = repo
        frames.append(afri)
        print(f"  {repo}: {len(afri)} rows")

    print(f"{UHHLT_REPO}:")
    uh, lic = load_uhhlt(api)
    uh["source"] = UHHLT_REPO
    licenses[UHHLT_REPO] = lic
    frames.append(uh)
    print(f"  {len(uh)} rows")

    df, stats = build(frames)
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT_PATH, index=False)

    print(f"\nWrote {OUT_PATH.relative_to(ROOT)}: {len(df)} rows")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print("\nCounts (source x label):")
    print(pd.crosstab(df["source"], df["label"], margins=True).to_string())
    print("\nCounts (source x orig_label):")
    print(pd.crosstab(df["source"], df["orig_label"]).to_string())
    META_PATH.write_text(json.dumps({
        "rows": len(df), **stats, "licenses": licenses,
        "skipped": [r for r in licenses if r not in set(df["source"])],
        "counts": {f"{s}|{l}": int(n) for (s, l), n in df.groupby(["source", "orig_label"]).size().items()},
    }, indent=2))
    print("\nLicenses:")
    for repo, lic in licenses.items():
        print(f"  {repo}: {lic}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
