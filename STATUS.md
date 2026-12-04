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

- **M2d** — subtle GBV, stalking/control, context-aware sensitivity, human
  data (see `models/RESULTS.md`, M2d section):
  - Slow connections: both bots use `shared.botutil.application_builder`
    (connect/read/write/pool 30 s, getUpdates read 60 s); sends go through
    `with_retry` (TimedOut/NetworkError/RetryAfter, 3 attempts, backoff 1 s,
    2 s; BadRequest is never retried); `make_error_handler` logs network
    errors as a one-line WARNING, anything else as ERROR (error type only).
  - New GBV type `stalking_control` (medium; high with a threat), with
    explanations and Gasha guidance (location sharing, logged-in devices,
    passwords, someone you trust, evidence, EWLA 7711) in am + en.
  - `engine/subtle.py` + `engine/lexicon/subtle.yaml` (regexes per script,
    for native-speaker review): photo/video/camera requests aimed at her
    (-ሽ, anchi, you, or alone / at night / in bed / no one will see), "what
    are you wearing", visit/call + alone; stalking/control (following,
    location, neighbourhood, password, phone, "who are you talking to",
    "you can't escape me", changed number); presence ("I'm outside your
    house", "waiting for you", "I saw you") unless friendly ("let's go",
    "late for work", "give me the key", 🚗); indirect threats ("you'll
    regret", "last warning", መጨረሻሽ አያምርም, "I'll ruin your life") unless
    playful (😂, "regret missing this concert"). Safe event words (wedding,
    ሰርግ, serg, party, meeting) cancel photo / wearing matches. Negation
    ("I won't hurt you", አልጎዳሽም, algodashim) → safe `negated_threat`. A
    cancelled match → safe `safe_context`: no model can override either.
    "I know where you live" moved from threat to stalking/control.
    Lexicon: እገልሻለሁ (ገል), እርቃን/irkan, "cut your throat".
  - `classify(text, context=None|"gasha"|"zebegna")`: gasha = sensitive
    (bare photo requests count, type model ≥ 0.45); zebegna = cautious
    (subtle-only or model-only flags → confidence low, admin review only;
    type model ≥ 0.6); default unchanged. Gasha calls `context="gasha"`.
    Documented in AGENTS.md.
  - Data: 553 rows, `group` (translations) and `split` columns; everything is
    split=train for now. Type model retrained on split=train, all sources
    (incl. source=human / human_translated), 8 classes, GroupKFold(5) on
    `group`: accuracy 0.694 overall, **0.567 on source=human rows**
    (stalking_control 0.40, safe 0.43 are its weakest classes).
  - Engine type accuracy on split=train (BEFORE = commit 89be8f1 → AFTER):
    rules only 0.447 → 0.725 (gasha) / 0.709 (zebegna); full engine 0.702 →
    0.823 (gasha) / 0.769 (zebegna). source=human rows 0.333 → 0.667 (both
    contexts). Safe false alarms: gasha 14/104, zebegna 9/104 (all 9 with
    confidence low), all from the type model alone.
  - `training/evaluate_gbv.py` (fast, rewrites only the M2d section of
    RESULTS.md); `training.evaluate` now uses split=test as the final test.
  - `tests/test_m2d.py`.

Re-run: `python -m training.load_public && python -m training.train &&
python -m training.train_gbv && python -m training.evaluate` (or only
`python -m training.train_gbv && python -m training.evaluate_gbv` for the GBV part).

## Left / open

Roadmap: Afaan Oromoo and Tigrinya.

- Native-speaker review: `engine/lexicon/*.yaml`, `engine/explanations.yaml`
  (am sentences unchecked), `data/translit_review.csv` (review in progress).
- **No split=test rows yet**: there is no final test number. Every M2d
  number is development (split=train), and the M2d rules were written while
  reading those rows, so they are optimistic. Teammates add split=test rows,
  then run `python -m training.evaluate_gbv`.
- **Weakest types** (gasha, full engine, split=train): gendered insult 0.60
  (insults without a slur; zebegna 0.41), blackmail 0.79, doxxing 0.83.
  BEFORE full looked higher on these (0.90 / 0.83 / 0.86) only because the
  old type model had been trained on those same rows. On source=human rows
  blackmail is 0/4 and doxxing 1/4 (e.g. "I'll post your nudes in the
  group", "either send the money or I'll release the photo": exposure without
  a condition word). The abuse model adds almost nothing (trained on
  political hate, not GBV).
- Type model safe false alarms (gasha, 14): birthday visit (GBV-280/281),
  "women and men have equal rights", "send me the document", password
  advice ("never give your password to anyone"), "send me the location, I
  can't find the cafe", video call with mom. Zebegna gives them confidence
  low (review only).
- Subtle patterns are regexes over common spellings; Latin-script Amharic
  varies a lot, so unusual spellings will be missed. Needs native-speaker
  review: `engine/lexicon/subtle.yaml`, the new stalking guidance and
  explanations (am).
- Retry: a timed-out send may already have been delivered, so a retry can
  send a duplicate message.
- Native-speaker review needed: `harm_verbs`, `blackmail_condition`,
  `doxxing`, `help_question` lists, new am explanations.
- Known rule limits: ተ/ጠ fold together, so a "come" verb (መጣ) with -ሻለሁ
  would match "hit" (መታ); threats about posting (exposure without a
  condition, e.g. GBV-004) are labelled blackmail. Negation is handled only
  for harm verbs right after the negation word (English) and for
  አል-<harm verb>-ም (Amharic).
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
