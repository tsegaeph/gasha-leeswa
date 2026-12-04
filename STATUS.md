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

## Left / open

- Native-speaker review: `engine/lexicon/*.yaml`, `engine/explanations.yaml`
  (am and om sentences unchecked), `data/translit_review.csv`.
- Afaan Oromoo detection (lang "om") and an Oromo lexicon.
- Known limits of the loose sound matching (Latin spelling is inconsistent,
  so ä/ə/i/a/é fold together): short words can collide, e.g. ውሻ "dog" and
  ዋሻ "cave", ብር "birr" and በር "door". Short entries are whole-word only to
  limit this.
- Syllable "frequency" for the review CSV comes only from the lexicon and
  explanation files; replace with real corpus counts when available.
- Trained model (`training/`, `models/abuse.joblib`) — optional extra signal.
- Content files, bots, referral, mock dashboard — later milestones.
