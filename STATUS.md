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
    words; safe exemptions `own_number`, `hotline_number` (7711, 991),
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
    explanation line per type) and guidance by type + EWLA 7711 / police
    991 as text (Setaweet 6388 removed in M5: the line closed in 2025). (`gasha/flows.py`)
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

- **M2e** — human-data fixes + transformer comparison (see
  `models/RESULTS.md`, M2e and "Type model: TF-IDF vs transformer"):
  - Blackmail without a condition (`engine/lexicon/patterns.yaml`, regexes per
    script, for native-speaker review): a threat to post/send/release/leak
    intimate or private images (nudes, እርቃን, yirkan, private photos, ፎቶ +
    እለጥፋለሁ / ልለቀው / lilkekew / eletfalehu / elkewalehu; "I have your
    nudes") → `image_threat`. Generic photos count only with post / release /
    leak / expose verbs, send / share only with intimate content ("I'll send
    you the photo" stays safe); "I will not post ..." is not a threat.
    Amharic ወይ ... ወይ / wey ... wey with money or a demand and exposure →
    `either_or_demand`. "your family hasn't seen the private ones" + money or
    a demand → `unseen_private_plus_demand`.
  - Doxxing by location → `location_doxxing`: HER location (አድራሻዋ,
    adrashawa, ሰፈሯ, seferua, ቤቷ, betwa, የምትኖረው, mtnorew, "her dorm/room",
    "where she lives") + "here it is" (ይኸው, yhew) or a call to action (ሂዱ,
    hiduna, agignuat, dewlulat, teyikuat, "go find her", "call her"); a bare
    place (አድራሻ, sefer, dorm, ክፍል, room) only with a call to action aimed
    at her. Not when it is the writer's own location ("my address", ቤቴ) or
    only a hotline (7711, 991); own-number exemption unchanged.
  - Model-only flags (no rule fired): `classify()` keeps severity low (was
    the type's severity) in every context; `engine.labels.model_only(result)`;
    Gasha's summary lists them as "Possible concern (<type>)" with a hedged
    "why" line (`summary.possible_line` / `possible_why` in
    `content/{am,en}.yaml`) and still shows the guidance for that type.
  - source=human rows (n=30), type accuracy M2d → M2e: 0.667 → 0.867 (both
    contexts, rules only and full); blackmail 0/4 → 4/4, doxxing 1/4 → 3/4,
    all by rules now. All split=train rows, full engine: gasha 0.823 →
    0.846, zebegna 0.769 → 0.801. Safe false alarms unchanged (gasha 14,
    zebegna 9, all model-only, so all now low / "possible concern").
    `models/team_before_m2e.csv` = M2d engine predictions (commit 0353112).
  - Kaggle GBV type transformer (`models/gbv_transformer/`, afro-xlmr-base,
    git-ignored, never loaded): same grouped 5-fold CV as TF-IDF, accuracy
    0.651 vs 0.682, macro-F1 0.656 vs 0.688, Amharic worse in both scripts,
    better only on English (0.703 vs 0.670) and threat; same safe false
    alarms (66/104); 0.400 on source=human rows; 1.1 GB, ~87 ms vs 0.7 MB,
    ~0.7 ms. **TF-IDF stays the default.**
  - `training.evaluate_gbv` writes the M2e and transformer sections too;
    `training.evaluate` keeps them. `tests/test_m2e.py`.

- **M4** — Zebegna base (@Zebegna_guardBot, group moderation):
  - `run_all.py` (`.venv/bin/python -m run_all`): Gasha and Zebegna as two
    Applications (shared builder, our timeouts) in one asyncio loop, sharing
    `shared.handoff.default_store()`; post_init/post_shutdown called as
    run_polling would; Ctrl+C/SIGTERM stops both. `gasha.main` and
    `zebegna.main` still run alone. Gasha keeps the store in
    `bot_data["handoff"]` (reading codes is Dec 5 work).
  - Groups: every text message and caption (also edits) →
    `classify(text, context="zebegna")`. Safe or below-level messages: nothing
    stored. Flagged: encrypted evidence (`zebegna/evidence.py`: Fernet with
    `FERNET_KEY`, temporary key + warning if missing/invalid; text, sender id
    and username, group, time, SHA-256, classify() result; 7-day expiry,
    sweep every 10 min; in clear only group id, message id, created, status).
  - Alerts (`zebegna/alerts.py`): private message to each human admin from
    `get_chat_administrators`; admins who never pressed Start (Forbidden)
    are skipped. Group, types, severity, confidence, engine explanation,
    message link (t.me/c/… or t.me/<username>/…; none in basic groups); never
    quotes the message. Confidence low or model-only → "Possible concern,
    please review". Buttons 🗑 Remove / ✅ Keep / 💜 Send support, admins of
    that group only (checked with get_chat_member on every press). No admin
    reachable → one neutral line in the group, at most once an hour.
    (M4b: serious cases are now removed automatically, see below.)
  - Remove: checks the bot's Delete Messages right and the 48 h limit first
    and explains either; "not found" → already gone. Keep → reviewed (Remove
    still allowed afterwards). Send support → one-time code
    (`shared/handoff.py`: `secrets.token_urlsafe`, single use, 7-day expiry)
    and the link https://t.me/QIMEMBot?start=<code>.
  - Rate limit (`zebegna/moderation.py`): one alert per message (also for
    /report); more than 5 alerts per minute per group → the rest are sent
    as one batch message after the minute (one button row per message).
  - Commands set from code per scope (private: start, help; groups: help,
    status, report; group admins: + settings), en + am. `/status`:
    protection on = the bot is an admin; Delete Messages right; alert level.
    `/report` (as a reply): classify and alert even if severity is low; says
    when nothing harmful was found. `/settings` (admins, incl. anonymous):
    all / medium and high / high only.
  - All text in `content/{am,en}.yaml` under `zebegna:` (am is a draft).
    `tests/test_zebegna.py`.
- **M4b** — Zebegna auto-removes serious cases, restore, private report:
  - `moderation.should_auto_remove`: severity high AND confidence medium or
    high, never model-only (threat, blackmail, doxxing, stalking_control +
    threat). Subtle-only ("you will regret this": high/low), medium and
    model-only results stay in the group as before.
  - Auto-remove (ON by default, per group): delete at once, evidence kept
    (status `auto_removed`), alert with ↩️ Restore / ✅ Keep removed / 💜 Send
    support and no link. Without the Delete Messages right, > 48 h old, or a
    failed delete: alert-only with a ❗ line saying why, usual Remove / Keep
    buttons. "Not found" counts as removed. Batched alerts get the same
    per-row buttons.
  - Restore re-posts the saved text in the group as the bot with
    "↩️ Restored by the admins — message from @username:" (am + en; "a
    group member" without a username); over 4096 chars → prefix and text
    as two messages; captions: text only (the reply says so). Status
    `restored`; works after a manual Remove or Keep removed too. Keep
    removed → status `removed`, reviewed by that admin.
  - Nothing posted in the group on a removal; optional neutral line "A
    message was removed by Zebegna for admin review." (OFF by default, at
    most once a minute). The once-an-hour "no admin reachable" notice
    still appears (no names, no quotes).
  - `/settings`: one message with the alert levels (current one marked •)
    and two toggles (auto-remove, removal line); pressing re-renders it.
    `/status` shows auto-remove, and warns when ON without the right.
  - `/report`: the command message is deleted at once; the reporter gets the
    result privately if they pressed Start, otherwise a neutral group line
    ("Thanks, sent to the admins.", not a reply) that deletes itself after
    10 s. A reported serious message is auto-removed too.
  - AGENTS.md rule 9, content (am + en), README; tests in
    `tests/test_zebegna.py` (523 total).

- **M5** — standalone modules plus safety fixes (wiring into Gasha is next):
  - Setaweet 6388 removed from content, docs and the hotline exemption (the
    Alegnta line closed in 2025). Contacts are EWLA 7711 and police 991
    (both also exempt from doxxing).
  - Gasha deletes her secret-word message right after it unlocks the menu
    (`delete_secret_word`); on failure the id stays tracked for /clear.
  - Zebegna "👁 Show text" on every alert (second row; 4th button per batch
    row), admins of that group only: sends the text privately (HTML) with
    the trigger words in bold and the rule names in plain words, am + en
    (`zebegna.rule_names` in content), and deletes it after 60 s. Spans come
    from `classify(text, context="zebegna", highlights=True)`
    (`engine/highlight.py`: rules re-run with each word left out / alone,
    then shortest runs for repeated phrases); off by default, so Gasha's
    results never point into the text.
  - Lexicon: egelshalehu, egedlshalehu, emetashalehu, egodashalehu and
    እገልሻለሁ, እገድልሻለሁ, እመታሻለሁ, እጎዳሻለሁ as threat verbs; አለበለዚያ /
    alebeleziya / alebelezia / "otherwise" as conditions.
    "etach wurejina anagrign alebeleziya egelshalehu" → threat, high (auto-
    removed in Zebegna).
  - `gasha/report.py`: `build_pdf(items, include_text=True)` → bytes, in
    memory, bilingual: title, generated time (UTC+3), neutral intro, per
    message received time / type / severity / SHA-256 / text (or hashes
    only), escalation timeline (time order, "severity rises" marked), footer
    on every page (EWLA 7711, police 991, "created by the person it
    concerns"). Fonts: Noto Sans Ethiopic + Noto Sans (OFL) in
    `assets/fonts/`, Ge'ez runs switched to the Ethiopic font.
  - `gasha/referral.py`: `build_request()` (counts by type + highest
    severity; model-only flags not counted; refuses without referral
    consent) and async `send_request()` (httpx, 30 s timeouts, 3 attempts
    with 1 s / 2 s backoff on network errors, 429 and 5xx; 4xx not retried).
    Contract checks in `shared/referral_schema.py` (stdlib; unknown fields
    such as names or phone numbers are rejected).
  - `mock_dashboard/server.py` (stdlib): validates, prints, keeps requests in
    memory, GET /api/requests lists them; a repeated ref is not stored twice.
  - `tests/test_m5.py` (pypdf reads the PDF text layer; 583 tests total).

- **M6** — language-first Gasha, several secret words, text in Zebegna alerts:
  - Gasha asks for the language first (/start, /random or the first
    message of a new user): one question in Amharic and English with
    [አማርኛ] [English]. The choice is kept in memory per chat
    (`SessionStore.lang_of/set_lang`), apart from the session, so it survives
    /clear and the 30-min expiry; a restart forgets it. Every screen after
    that (recipe menu, recipes, /random, welcome, "Before you start", menu,
    ack, Done, summary, guidance, contacts, toasts, /clear) is in her
    language. "🌐 ቋንቋ / Language" in the recipe menu asks again.
  - `SECRET_WORD` may hold several comma-separated words; any unlocks.
    `engine.normalize.fold_word`: NFC, invisible characters out, Amharic
    look-alike letters merged, case folded, edge spaces/punctuation trimmed.
    Every word is compared in constant time; never logged. A secret word as
    the very first message is deleted, then the language question, then the
    welcome.
  - After unlocking: warm welcome (`welcome`), then "Before you start"
    (`intro`, no language line any more), both in her language; later
    unlocks in the session show the short `menu`. Bot commands: am +
    default English (food-themed), as before.
  - Zebegna: the "👁 Show text" button is gone. Alerts (HTML) show the text in
    a quote with trigger words in bold (spans merged across spaces; kept in
    the encrypted evidence) plus type, severity, confidence, explanation and
    a privacy line. Each alert message sent is remembered (`Guard.copies`);
    on Remove / Keep / Restore / Keep removed every admin's copy (single or
    batch) is edited: text gone, only "🗑 Removed by @admin — Threat, high"
    (or kept / kept removed / restored / already gone), with the buttons
    still valid for the new status. Send support and refused presses change
    nothing. `hide_old_texts` (sweep every 5 min) hides the text 24 h after
    the alert without a decision ("🕒 Text hidden after 24 hours"). Evidence
    stays encrypted in memory for 7 days as before.
  - `tests/test_language_alerts.py` (636 tests total).

- **M7 (Dec 5)** — Gasha full flow, end to end, all in her language (am/en):
  - `/start <code>`: a valid, unused Zebegna handoff code unlocks the real
    menu (language question first if needed), shows welcome + "Before you
    start", then "📎 The admins of a group saved one message about you" +
    its summary. The code now carries `shared.handoff.handoff_item` (result
    without highlights, SHA-256, time; never the text, sender or group);
    Gasha loads it as one session item without text. Invalid / used /
    expired code → normal recipe start.
  - After every summary (and the handoff summary): [📄 Evidence report]
    [🤝 Get support] [🧹 Clear] (`gasha/support.py`). Stale buttons after
    /clear or expiry do nothing (still a recipe bot).
  - Evidence report: "Include the message text, or fingerprints only?" →
    PDF built in memory, sent as `recipe_notes.pdf`, dropped. Forwarded
    texts are now kept **in memory** in the session for this (and the
    evidence upload), wiped on /clear / 30-min expiry, never logged or on
    disk. PDF: emoji → "[ቢላዋ / knife]" (`report.emoji` in content, else the
    Unicode name); the SHA-256 is still of the original text. Handoff items
    show their fingerprint and "only the fingerprint was kept".
  - Get support check-in, one tap each, ✖️ Stop at every step: in danger?
    (Yes → police 991 first) → need (protection / medical / counselling /
    legal) → contact (Telegram message / callback) → window (morning
    08–12, afternoon 12–17, evening 17–20) → consent 1 (referral: "no
    names, no messages") → consent 2 (evidence report, asked only when the
    session has evidence). Declining anywhere sends nothing and says so.
  - Referral via `gasha/referral.py`: urgency immediate / soon; ref
    `GSH-` + 8 random uppercase letters/digits; with consent 2 the PDF (with
    text) is uploaded to `/api/requests/<ref>/evidence` (multipart "file",
    same timeouts/retries, `upload_evidence`); upload failure → the
    referral counts and she is told kindly. Dashboard down or rejecting →
    kind message with EWLA 7711 + police 991 and 🔁 Try again (same ref,
    answers kept in the session until /clear or expiry).
  - Schema: urgency `soon`, method `callback` added; ref pattern
    `GSH-[A-Z0-9]{4,12}`.
  - Caseworker replies: `support.RefRoutes` (ref → chat id + language, memory,
    7 days, swept with the sessions; /clear removes her refs) and
    `gasha.main.deliver_caseworker_message(app, ref, text)` → "💬 Message
    about your request <ref>:" in her language; False if unknown/expired.
  - Mock dashboard: `POST /api/requests/<ref>/evidence` (multipart, PDF only,
    10 MB, memory), `GET /api/requests/<ref>/evidence` returns it, and
    `GET /api/requests` shows `"evidence": "yes"/"no"` per request.
  - `tests/test_gasha_flow.py` (44 tests: every decline step, used/expired
    handoff code, dashboard down + retry, upload fails, caseworker delivery);
    681 tests total. A timing-sensitive Zebegna batch test got a longer wait.

- **M8 (Dec 5)** — caseworker dashboard + contact consent + network retry:
  - Gasha contact consent (`gasha/support.py`, replaces "Telegram message /
    callback"): 💬 Through Gasha only (default, nothing shared) / 👤 share
    my Telegram username (none → said kindly, the other two offered) / 📞
    call me: "Is this phone safe? Does anyone else check or answer it?" (no →
    recommends Gasha, she can insist) → [📱 Share my number]
    (request_contact) or typed; Ethiopian numbers only (09/07 + 8 digits,
    +2519/+2517…, spaces/dashes ok, stored as +251…); her message with the
    number is deleted at once and the keyboard removed (/clear removes it
    too). Consent 1 now lists exactly what is shared (need, urgency, counts,
    "your phone number 09••••••23", window). ✖️ Stop everywhere.
  - Referral: new optional `contact` {method gasha|username|phone, value};
    phone → `safe_contact.method` "callback". `shared/contact.py`
    (validate, mask, PII check); `shared/referral_schema.py` rejects phone
    numbers / @usernames in every other field (keys included). Contact never
    in the PDF or logs (the mock prints it masked). Every POST carries
    `Authorization: Bearer <DASHBOARD_API_TOKEN>`.
  - `dashboard/` (FastAPI + Jinja2, plain CSS/JS, local fonts, no CDN,
    FastAPI telemetry off): runs inside `run_all` on port 8001 (uvicorn in
    the same loop) or alone (`python -m dashboard`). Same API as the mock +
    token; login (DASHBOARD_USERS, scrypt-hashed at startup, 5 failures →
    5-min lock), HttpOnly + SameSite=Strict session cookie, 30-min idle
    logout (the 10 s refresh does not count), CSRF on every form, strict
    CSP. Memory only; contact + evidence Fernet-encrypted; contact masked
    until the assigned caseworker reveals it (audit), deleted on Closed;
    evidence view/download/delete (audit), auto-deleted after 30 days.
    Queue (urgency then oldest, filters, ref search, counts, 10 s refresh,
    new-case highlight), case page (window prominent, bars, consent,
    inline PDF, assign, status workflow with notes checked for phone
    numbers/usernames, audit log), "Message her through Gasha" (templates
    am/en, out-of-window confirmation, delivered/failed), referral
    directory (`dashboard/directory.yaml`; health/shelter empty).
    Bilingual (content/*.yaml `dashboard:`). DASHBOARD_DEMO=1 seeds 3
    fictional cases.
  - `run_all`: Telegram unreachable at startup → "No connection to
    Telegram, retrying in 10 s..." until it connects; the dashboard keeps
    running; Ctrl+C stops everything; a failed dashboard bind is logged,
    not fatal.
  - Tests: `test_contact_consent.py`, `test_dashboard.py`,
    `test_run_all.py`; 800 tests total.
- **Task C** — Zebegna admin actions:
  - Rename "💜 Send support" → "💜 Help the targeted woman" everywhere.
  - Alert lifecycle: the message text stays until an admin decides (no
    24 h hiding any more; a restart forgets everything). Every action is
    recorded in every admin's copy with who and when, Ethiopia time
    ("⛔ Banned and announced by @admin · 14:52"); decisions also take the
    text out, other actions (help link, report steps, mute, unban) keep it.
  - Buttons: decisions row (Remove/Keep or Restore/Keep removed), sender
    row [⛔ Ban] [⚠️ Warn] [🔇 Mute 24 h] (only [🔓 Unban] once banned),
    help row [💜 Help the targeted woman] [🚩 Report guidance]. Batches
    get the same actions as icons (max 14 items, ≤ 100 buttons).
  - ⛔ Ban → "Remove @user from <group> and block them from rejoining?"
    [📢 Ban and announce] [🔕 Ban silently] [✖️ Cancel]; the confirmation
    message turns into the outcome. Deletes the message if still in the
    group. Needs the "Ban users" right (one line on how to give it, checked
    again on confirm); owner/admins refused kindly; anonymous senders
    refused. Announcement (am + en) is neutral: sender's @username or first
    name only, no quote, nothing about who was targeted. 🔓 Unban
    (`only_if_banned`) for mistakes; other alerts about the same sender are
    updated too.
  - 🚩 Report guidance (bots cannot report accounts): manual app steps
    ("menus can differ"), copy-ready summary (type, severity, time EAT,
    group, sender @username/first name and user ID; never her, never the
    text), "report it before removing it" while the message is still in
    the group, help line (991, EWLA 7711) for high threat/blackmail.
  - ⚠️ Warn: removes the message if still there (needs Delete Messages),
    then a neutral group line mentioning the sender (tg://user link when no
    @username): "Strike N of 3". One strike per message; strikes in memory
    per group + user. 🔇 Mute 24 h: `restrict_chat_member` with no
    permissions, nothing posted. /settings "Auto-mute after 3 strikes"
    (OFF by default).
  - Tests: `test_zebegna_actions.py` (+ updated alert tests); 864 total.

- **Task D** — Zebegna: remove first, admins review after:
  - Every message that triggers an alert (any severity, rule-based or
    model-only, at or above the alert level, or via /report) is deleted
    from the group at once, then the admins are alerted. Nothing waits for
    an admin. `should_auto_remove` and the /settings auto-remove toggle are
    gone (/settings: alert level + optional removal line).
  - Missing Delete messages right (or > 48 h, or Telegram refuses): the
    alert's first line says so ("⚠️ I could not remove this — give me the
    Delete messages right: group → Administrators → Zebegna"), the batch
    line too, and `/status` shows it. ✅ Keep removed then retries.
  - Buttons: [↩️ Restore] [✅ Keep removed] [⛔ Ban] / [💜 Help the
    targeted woman] [🚩 Report guidance]. 🗑 Remove, ✅ Keep, ⚠️ Warn and
    🔇 Mute are removed (with strikes and auto-mute). Batches: same 5 icons.
  - Every button checks at click time that the presser is the group owner
    or an admin of that group: otherwise "Only group admins can do this."
    ⛔ Ban keeps the confirmation, the neutral announcement and 🔓 Unban.
  - Restore re-posts as before; text visible until a decision, then hidden;
    every action recorded with who and when.
  - Tests updated (remove first for all levels, missing delete right,
    non-admin Ban, ban silently / announce / cancel, restore after remove
    first); 870 total.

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
- **Weakest types** (gasha, full engine, split=train, after M2e): gendered
  insult 0.60 (insults without a slur; zebegna 0.41), sexual harassment
  0.83, threat 0.88. On source=human rows: gendered insult 3/5 (GBV-749 also
  gets threat; GBV-752/755 insults without a slur), sexual harassment 3/4,
  doxxing 3/4 (GBV-728 "Dorm kutrshn yhew lakut": a bare place + "here it
  is" is deliberately not enough, "here's the address of the office" would
  fire too). The M2e rules were written from these 30 rows: the numbers are
  optimistic until split=test exists. The abuse model adds almost nothing
  (trained on political hate, not GBV).
- Type model safe false alarms (gasha, 14): birthday visit (GBV-280/281),
  "women and men have equal rights", "send me the document", password
  advice ("never give your password to anyone"), "send me the location, I
  can't find the cafe", video call with mom. Zebegna gives them confidence
  low (review only); since M2e they are severity low everywhere and Gasha
  calls them a "possible concern".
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
  condition) are labelled blackmail on purpose since M2e (`image_threat`).
  New M2e patterns (`engine/lexicon/patterns.yaml`) need native-speaker
  review, especially the Latin verb spellings and the ወይ ... ወይ rule.
  Negation is handled only
  for harm verbs right after the negation word (English) and for
  አል-<harm verb>-ም (Amharic).
- AfriHate access (gated); then re-run `training.evaluate`.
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
  does). The secret-word message is deleted on unlock (M5); if that fails
  (e.g. > 48 h), it stays until /clear.
  Non-text forwards (photo without caption, voice) are ignored.
- Zebegna: alert levels, alert history and evidence live in memory and
  are wiped on restart (admins keep the Start, it is Telegram's); after a
  restart old alerts are no longer edited (their text stays until the admin
  deletes it), and their buttons answer "expired". Basic groups have no message links.
  The bot reads all messages only as an admin (or with privacy mode off in
  @BotFather). /report: the command is deleted at once, but members online
  at that moment may glimpse it; the bot needs Delete Messages to delete it.
  Non-text messages without a caption are not checked. Amharic Zebegna text
  needs native-speaker review (M4b texts too).
- Zebegna alerts contain the message text until an admin decides (no time
  limit; after a restart old alerts are no longer edited, so their text
  stays until the admin deletes the alert); Telegram may keep earlier
  versions on admins' devices if they copied or forwarded them.
- Zebegna remove first (Task D): low-confidence and model-only flags are
  removed too, so false alarms (see the safe false alarms above) disappear
  from the group until an admin presses ↩️ Restore; the restored copy is
  posted by the bot, not the sender (text only, no photo/file). Raising
  the alert level in /settings limits what is removed. Bans made through
  Zebegna are remembered in memory only (a restart forgets the 🔓 Unban
  state; Telegram keeps the ban itself). Report steps are generic:
  Telegram's menus differ between apps and versions. Amharic ban/report
  texts, the announcement and the new remove-first texts need
  native-speaker review. Settings are wiped on restart.
- Referral `need` / `urgency` / `safe_contact.method` values and the
  evidence upload endpoint are our proposal (`shared/referral_schema.py`,
  AGENTS.md): confirm with the dashboard team. A retried POST can arrive
  twice; it carries the same `ref` (the mock ignores the repeat).
  `evidence_shared: true` means she consented; whether the PDF actually
  arrived is the dashboard's evidence endpoint (the mock's "evidence" field).
- Caseworker replies: the dashboard calls `deliver_caseworker_message`
  in-process (run_all only; `python -m dashboard` alone cannot deliver).
  Refs, cases, accounts and sessions are memory only: a restart forgets
  them. Demo cases have no Gasha route, so messages to them fail (expected).
- Dashboard: binds 127.0.0.1 only (a phone needs the laptop's browser or a
  tunnel); no HTTPS (Secure cookie only behind https); one session store per
  process; the referral `contact` field and dashboard am text need partner /
  native-speaker review. Inline PDF view depends on the browser's PDF viewer
  (download always works).
- Forwarded text now stays in Gasha's memory for the session (evidence
  report). The 30-min expiry drops it; the chat messages stay until /clear.
- Evidence PDF: emoji become bracketed words; scripts other than Ge'ez/Latin
  have no glyphs (blank boxes); the SHA-256 is of the UTF-8 text as Gasha received it.
  Amharic report labels are a draft (native-speaker review).
- Alert highlighting is best effort (rules only, word by word); it never
  changes the classification. A model-only flag has no highlights.
- Gasha's language choice is held per chat in memory without a cap; it is
  one short string per user, wiped on restart.
- Verify EWLA 7711 answers before the demo.
