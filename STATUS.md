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

- **M2c** — GBV-aware engine (see `models/RESULTS.md`):
  - Transformer (`models/transformer/`, afro-xlmr-base, Kaggle, transformers
    4.57.6) loads and predicts correctly with transformers 5.26 / torch 2.15 CPU
    (matches the notebook's probabilities, max diff 0.012). Dev mean macro-F1
    0.773 vs TF-IDF 0.772 (Ge'ez 0.801 vs 0.775, Latin 0.724 vs 0.775), ~83 ms
    vs ~0.8 ms per message, 1.1 GB vs 4 MB → **`best: tfidf`** (transformer must
    gain ≥ 0.01 to be chosen). Versions recorded in `requirements.txt`.
  - `engine/rules.py`: Amharic threat verbs (እ-<harm stem>-ሻለሁ/-ሽዋለሁ/-ሻለን,
    Latin -shalehu…, stems in lexicon `harm_verbs`), English threat phrases;
    blackmail = exposure word + condition (ካል-/ካላ-, kal-/kala-, or/unless/if you
    don't) or demand (money + photos alone is no longer blackmail); doxxing
    words + address/@handle; phones with spaced/dotted digits or digits in
    words; safe exemptions `own_number`, `hotline_number` (7711, 6388),
    `quoted_for_help`, `reporting_context` — no model can override them.
  - GBV type model `models/gbv_types.joblib` (`training/train_gbv.py`): 6-class
    TF-IDF + LR on the AI team rows + Latin copies; grouped 5-fold CV accuracy
    0.783 (stratified 0.836); classify() uses it only when no GBV-type rule
    fires, at p ≥ 0.6 (reason `type_model`).
  - Lexicon: the 16 `keep=yes` words of `data/lexicon_suggestions.csv` added;
    `training.evaluate` now keeps reviewed rows when regenerating that file.
  - Team messages, type accuracy: 0.384 → 0.579 rules only, 0.692 full engine
    (CV); safe false alarms 10 → 0 (rules) / 2 (full).
  - `tests/test_rules_m2c.py`.

- **M3** — Gasha base (@QIMEMBot), `.venv/bin/python -m gasha.main`:
  - Disguise "Ye-Bet Migib": 5 recipes (shiro, misir wot, firfir, kitfo,
    genfo) in `content/{am,en}.yaml`; `/start` recipe menu, `/random`. Any
    text that is not `SECRET_WORD` (case-insensitive, constant-time, never
    logged; a *forwarded* message never unlocks) gets a recipe.
    (`gasha/disguise.py`)
  - Secret word → "Before you start" screen (am + en) → language buttons →
    real menu. Shown once per session (sessions are not remembered).
  - Forwarding: each message is classified on arrival and only the
    `classify()` result is kept (the text is never stored); after 4 s of quiet
    or the "✅ Done" button → summary (counts by type, highest severity, one
    explanation line per type) and guidance by type + EWLA 7711 / Setaweet
    6388 as text. (`gasha/flows.py`)
  - `/clear`: deletes every tracked message id (hers and the bot's, via
    `deleteMessages`), wipes the session, replies with a recipe + "clear
    history" tip. Sessions auto-wipe from memory after 30 min of inactivity
    (sweep every 60 s, plus lazy check). (`gasha/session.py`)
  - `set_my_commands`: only start/random/clear, food descriptions (en default
    + am). Errors are logged by type only, never with the update.
  - `tests/test_gasha.py`.

Re-run: `python -m training.load_public && python -m training.train &&
python -m training.train_gbv && python -m training.evaluate`.

## Left / open

Roadmap: Afaan Oromoo and Tigrinya.

- Native-speaker review: `engine/lexicon/*.yaml`, `engine/explanations.yaml`
  (am sentences unchecked), `data/translit_review.csv` (review in progress).
- **Weakest types** on the team messages (full engine, CV): threat 45%,
  gendered insult 43%, sexual harassment 59%. Misses are mostly indirect
  threats ("you will regret it", "you won't be safe") and insults without a
  slur. The abuse model adds almost nothing (team AUC 0.58 TF-IDF, 0.64
  transformer): it was trained on political hate, not GBV.
- The GBV type model is trained on 318 AI-written, partly parallel rows: real
  messages will score lower. 2 safe false alarms remain (GBV-281, GBV-293).
- Native-speaker review needed: `harm_verbs`, `blackmail_condition`,
  `doxxing`, `help_question` lists, new am explanations.
- Known rule limits: ተ/ጠ fold together, so a "come" verb (መጣ) with -ሻለሁ
  would match "hit" (መታ); the English word list ignores negation ("I will
  not hurt you" still matches `hurt you`); threats about posting
  (exposure without a condition, e.g. GBV-004) are labelled blackmail.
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
- Gasha: per-type explanation lines come from `content/*.yaml`, not from
  the engine's per-message explanation. Amharic bot text (recipes, intro,
  guidance) is a draft: needs native-speaker review. The 30-min auto-wipe
  forgets the session but does not delete the chat messages (only /clear
  does). The secret-word message stays in the chat until /clear.
  Non-text forwards (photo without caption, voice) are ignored.
- Later milestones: check-in, consent, evidence PDF, referral, Zebegna,
  handoff, mock dashboard.
