# STATUS

## Done

- **M0** — project skeleton (layout, hello bots, import tests).
- **M1** — rule-based engine, works with no trained model:
  - `engine/translit.py`: Latin ⇄ Ge'ez, table generated from Unicode
    (U+1200–U+137F); `data/translit_review.csv` (200 syllables) exported.
  - `engine/normalize.py`: look-alike letters, Ethiopic punctuation,
    zero-width, repeats, evasion (0 1 3 4 @ $), `<THREAT_EMOJI>`, language
    (am / am_latn / en / unknown) and a Ge'ez version of Latin Amharic.
  - `engine/rules.py`: doxxing (Ethiopian phone numbers, Ethiopic digits),
    blackmail (money + exposure, exposure + threat-to-share), threat, sexual
    harassment, gendered insult, generic insult; guards for news/reports and
    a woman sharing her own number.
  - `engine/classify.py`: AGENTS.md contract, CLI
    (`.venv/bin/python -m engine.classify "text"`).
  - `tests/test_engine.py`.
- **Scope change** — languages are `am`, `am_latn`, `en` only; Afaan Oromoo
  and Tigrinya are roadmap. `om` removed from content and explanations.
- **M2** — trained models (see `models/RESULTS.md`):
  - `training/load_public.py`: Hugging Face download → `data/processed/public.csv`
    (14,994 rows from `uhhlt/amharichatespeechranlp`; hate/offensive → abusive).
    AfriHate (Amharic) is **gated**: skipped until someone accepts its terms
    on huggingface.co and runs `huggingface-cli login`.
  - `training/train.py`: 80/10/10 stratified split (seed 42) saved as
    `data/processed/split_*.csv`; TF-IDF char_wb 2–5 + LogisticRegression,
    plain and Latin-augmented (~2 min on CPU).
  - `training/evaluate.py`: public test + Latin copy, team messages through
    `classify()`, `data/lexicon_suggestions.csv`, best model →
    `models/abuse.joblib` + `models/model.yaml`, report → `models/RESULTS.md`.
    Best: TF-IDF augmented, macro-F1 0.775 (Ge'ez) / 0.775 (Latin copy).
  - `engine/model.py`: TF-IDF or Hugging Face transformer
    (`models/transformer/`, CPU, cached), chosen by `models/model.yaml`,
    falling back to TF-IDF. `classify()`: model alone ≥ 0.7 → abusive,
    severity low, reason `model_score`; rule + model ≥ 0.5 → confidence high.
  - `notebooks/train_transformer_colab.ipynb`: afro-xlmr-base fine-tune on
    Colab T4 with the same split (not run yet).
  - `tests/test_model.py`.

Re-run M2: `python -m training.load_public && python -m training.train &&
python -m training.evaluate`.

## Left / open

Roadmap: Afaan Oromoo and Tigrinya.

- Native-speaker review: `engine/lexicon/*.yaml`, `engine/explanations.yaml`
  (am sentences unchecked), `data/translit_review.csv` (review in progress).
- **Rules recall is low on the team messages**: type accuracy 38% on the
  318 AI-written rows (threat 13%, gendered insult 19%, sexual harassment
  23%). Biggest lever: native-speaker review of
  `data/lexicon_suggestions.csv` → `engine/lexicon/*.yaml`. The model adds
  little at 0.7 (it was trained on political hate, not GBV).
- No `source=human` rows in `data/gbv/team_messages.csv` yet: the final test
  has not been run.
- AfriHate access (gated) and the Colab transformer run; then re-run
  `training.evaluate`.
- Known limits of the loose sound matching (Latin spelling is inconsistent,
  so ä/ə/i/a/é fold together): short words can collide, e.g. ውሻ "dog" and
  ዋሻ "cave", ብር "birr" and በር "door". Short entries are whole-word only to
  limit this.
- Syllable "frequency" for the review CSV comes only from the lexicon and
  explanation files; replace with real corpus counts when available.
- Content files, bots, referral, mock dashboard — later milestones.
