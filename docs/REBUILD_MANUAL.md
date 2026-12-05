# Gasha Le'Eswa — Rebuild Manual (from scratch)

**Purpose of this file:** if the official criteria released on Dec 5 force us to rebuild, an AI coding agent (Codex, Claude Code, or similar) can rebuild the whole system from this manual. Every part says *what* to build and *why* it is built that way, so the agent can adapt it to new criteria instead of copying blindly.

**How to use it (for the team):**
1. Read the criteria released at 10:00. Mark which sections below still apply (most will).
2. Put this file in an empty project folder as `AGENTS.md` (Codex) or `CLAUDE.md` (Claude Code), or paste it into the chat.
3. Give the agent one milestone at a time from section 14 ("Build order"). Each milestone must end with passing tests and a local commit.
4. **Reuse our trained artifacts** (section 7.6) even when rebuilding the code. Preparing models in advance is normal and was allowed by the organisers ("you can start, but don't finish").

**How to use it (for the AI agent):**
- Follow the hard rules in section 2 at all times.
- Build only the milestone you are asked for. Run `pytest -q` after every change. Commit locally after each working step. Never add a git remote or push unless the human asks.
- Never read or print `.env` (it holds bot tokens).

---

## 1. What we are building

**Event:** BRUH-Enat Women's Tech Innovation Hackathon 2026 (ALX Ethiopia, UN Women, Enat Bank, MiNT). **Track 03: Protecting Women Online** (cyberstalking, harassment, non-consensual image sharing, digital blackmail, local-language moderation).

**Product: Gasha Le'Eswa (ጋሻ ለእሷ, "a shield for her")** — a merged project of two teams:

| Part | What it does | Who uses it |
|---|---|---|
| **Engine** `engine.classify(text, context)` | Detects gender-based online abuse in **Amharic (Ge'ez), Amharic in Latin letters, English**; returns GBV type, severity, confidence, explanation. Runs offline on CPU. | Both bots |
| **Gasha** (Telegram bot @QIMEMBot, disguised as recipe bot "ቅመም · የቤት ምግብ") | Private support for the woman: she forwards abusive messages, gets a **summary only** (never the abuse repeated), safety guidance, an evidence PDF, and (with consent) a referral to a caseworker. /clear wipes everything. | The targeted woman or a trusted friend |
| **Zebegna** (Telegram bot @Zebegna_guardBot, "ዘበኛ") | Group moderation: watches every message in a group where it is admin; **auto-removes clear serious abuse** and keeps encrypted evidence; uncertain cases stay and go to admin review; "Help the targeted woman" link opens Gasha for the targeted woman. | Admins of university, media and community Telegram groups |
| **Caseworker dashboard** (built by partner team, Next.js + Express) | Receives consented, minimal referral requests; caseworker accepts and tracks status. | Partner organisation (e.g. EWLA) |
| **Gesture mode** (optional, partner team, MediaPipe in a Telegram Mini App) | Answer the silent check-in with hand gestures as an accessibility option. Buttons stay the default. | Women who cannot type safely |

**Why Telegram:** most used social app in Ethiopia and, with Facebook, where Ethiopian women face the most online violence; no app to install. **Why local AI:** Amharic is low-resource; big platforms moderate it poorly; and sending survivors' messages to outside AI companies is a privacy risk.

---

## 2. Hard rules (do not break)

1. **Synthetic data only** in demos and tests. Never collect, store or commit real survivor data. Public research datasets are allowed for training.
2. **CPU only, local, free.** No paid APIs. No LLM API in the core path. The engine works with Wi-Fi off.
3. **Rules first, model second.** Rules and word lists must work alone; trained models add signal. A model alone may never cause an automatic action.
4. **No message text stored on disk.** Sessions are in memory. Evidence is encrypted in memory and expires. PDFs are built in memory, sent, discarded.
5. **Bots and tests call only `engine.classify(...)`**, never model internals.
6. **All user-facing text lives in `content/am.yaml` and `content/en.yaml`.**
7. **Git is local** until the human says push. Commit after each working step. Never rewrite history.
8. **Context-aware sensitivity:** Gasha = sensitive (she forwarded it, so it was unwanted); Zebegna = cautious (public group; avoid false accusations).
9. **Zebegna auto-removes only clear, serious cases** (severity high AND confidence medium/high AND a rule fired). Everything else goes to admin review. Admins can restore.
10. Never claim end-to-end encryption (Telegram bot chats are not E2E). Never list a support service that is closed (Setaweet's Alegnta 6388 line closed in 2025).

---

## 3. Stack and environment

| Need | Choice | Why / pitfalls |
|---|---|---|
| OS | Debian Linux laptop | Use `python3`, not `python`. Install venv: `sudo apt install -y python3-venv python3-pip` |
| Python | 3.11, venv at `.venv` | Agents must call `.venv/bin/python` explicitly (shell activation does not persist between agent commands) |
| Bots | `python-telegram-bot>=21,<22` (async, long polling), `httpx` | Long polling = no server needed for the demo |
| ML | `scikit-learn`, `joblib`, `pandas`, `numpy` | TF-IDF + logistic regression trains in ~2 min on CPU |
| Data download | `datasets` (Hugging Face) | AfriHate is **gated** (needs HF login + accepting terms); we used `uhhlt/amharichatespeechranlp` |
| Transformer (optional, inference only) | `torch` (CPU wheel) + `transformers` 5.x | **Pitfall:** installing transformers 4.x locally downgrades `huggingface-hub` and breaks `datasets`. Use 5.x locally. Training on Kaggle uses 4.x (see 7.5) |
| PDF | `reportlab` + Noto Sans Ethiopic TTF in `assets/fonts/` | Ge'ez needs an Ethiopic font or text shows as boxes |
| Crypto | `cryptography` (Fernet) | Evidence encryption in memory, key `FERNET_KEY` in `.env` |
| Config | `pyyaml`, `python-dotenv` | |
| Tests | `pytest` | |
| GPU training | Kaggle notebook (T4) | Colab free GPU was unavailable for us |

**Network pitfall:** slow connections cause `TimedOut`. Build every Application with connect/read/write/pool timeouts = 30 s and get_updates read timeout = 60 s; wrap sends in a retry (3 tries, backoff; never retry `BadRequest`).

`.env` (never committed): `GASHA_TOKEN`, `ZEBEGNA_TOKEN`, `SECRET_WORD`, `DASHBOARD_URL=http://localhost:8001`, `FERNET_KEY`.
Generate a Fernet key: `.venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`

---

## 4. Repo layout

```
gasha-leeswa/
  AGENTS.md  CLAUDE.md (contains "@AGENTS.md")  README.md  STATUS.md
  requirements.txt  .env.example  .gitignore  run_all.py
  engine/
    labels.py        # GBV types + severity rules (single source of truth)
    normalize.py     # cleanup, Amharic homophones, evasion fixes, emoji tokens, language detection
    translit.py      # Latin <-> Ge'ez transliteration (table generated from Unicode)
    rules.py         # all detectors + exemptions
    lexicon/         # am.yaml, am_latn.yaml, en.yaml, subtle.yaml, patterns.yaml (regexes)
    explanations.yaml / explain.py
    model.py         # loads models/abuse.joblib (+ optional transformer), returns model_score
    classify.py      # classify(text, context) -> dict; CLI: python -m engine.classify "text"
  content/           # am.yaml, en.yaml (ALL bot text, recipes, guidance per type)
  gasha/             # main.py, disguise.py, session.py, flows.py, report.py, referral.py
  zebegna/           # main.py, moderation.py, alerts.py
  shared/            # botutil.py (builder, timeouts, retry), content.py, handoff.py (one-time codes)
  training/          # load_public.py, train.py, evaluate.py, evaluate_gbv.py, generate_gbv.py
  data/              # raw/ (ignored), processed/ (split_*.csv, public.csv), gbv/team_messages.csv,
                     # translit_review.csv, lexicon_suggestions.csv
  models/            # abuse.joblib, gbv_types.joblib, model.yaml, RESULTS.md
                     # transformer/ and gbv_transformer/ (1 GB each, git-ignored)
  notebooks/         # Kaggle/Colab training notebooks
  mock_dashboard/    # server.py (local stand-in for the partner dashboard)
  assets/fonts/      # NotoSansEthiopic-Regular.ttf + OFL licence
  tests/
```

---

## 5. The engine in detail

### 5.1 Contract

```python
classify(text: str, context: str = "default") -> {
  "is_abusive": bool,
  "gbv_types": list[str],   # threat, blackmail, doxxing, sexual_harassment,
                            # gendered_insult, stalking_control
  "severity": "none" | "low" | "medium" | "high",
  "confidence": "low" | "medium" | "high",
  "reasons": list[str],     # rule ids, e.g. "phone_number", "image_threat", "model_score",
                            # exemptions: "own_number", "hotline", "quoted_for_help",
                            # "safe_context", "negated_threat"
  "explanation": {"am": str, "en": str},
  "lang": "am" | "am_latn" | "en" | "unknown",
  "model_score": float | None,
}
```

**Severity:** high = threat, blackmail, doxxing (and stalking_control combined with threat); medium = sexual_harassment, gendered_insult, stalking_control; low = abusive with no type (model only); none = safe.
**Confidence:** high when a rule fires and the model agrees; medium when one signal fires; low for subtle-only or model-only. **Model-only flags are shown as "possible concern"** and never trigger automatic action.

### 5.2 Normalization (`normalize.py`) — why: one word list must match many spellings

- Merge Amharic homophone letters (all 7 forms of each): ሀ/ሐ/ኀ → ሀ; ሰ/ሠ → ሰ; አ/ዐ → አ; ጸ/ፀ → ጸ.
- Ethiopic punctuation (። ፣ ፤ ፥ ፦) → standard; 3+ repeated letters → 2; strip zero-width characters; lowercase Latin.
- Evasion fixes (Latin only): 0→o 1→i 3→e 4→a @→a $→s; `*` inside words.
- Threat emoji 🔪 🗡️ 🔫 💣 ☠️ → `<THREAT_EMOJI>`.
- Language detection: mostly Ge'ez → am; Latin matching the Amharic Latin lexicon → am_latn (also produce a Ge'ez version so rules share one lexicon); else en.

### 5.3 Transliteration (`translit.py`) — our key technical contribution

Generate the Latin⇄Ge'ez table **programmatically** from the Unicode fidel block (U+1200–U+137F): each row is a consonant; the 7 forms map to vowels (e/ä, u, i, a, ie/é, none/ə, o); digraphs sh, ch, ny/gn, zh, ts, ph, kh; longest match first. Export the 200 most common syllables to `data/translit_review.csv` for native review (our review: all correct).
`geez_to_latin()` is used for **training augmentation** (section 7.2).
**Limitation:** real Latin spellings vary (photoshn, mtebksh, tkochialesh, egelshalehu). Those are covered by regexes in `engine/lexicon/patterns.yaml` / `subtle.yaml`, not by transliteration.

### 5.4 Rules (`rules.py`) — what each detector looks for

| Type | Detector (Amharic / Latin / English) | Exemptions |
|---|---|---|
| **doxxing** | Ethiopian phone numbers (09…, 07…, +2519…, +2517…, spaced/dotted digits, numbers in Amharic words); her location word (አድራሻ/adrasha, ሰፈር/sefer, dorm, የምትኖረው/mtnorew, ቤቷ/betwa, room) + "here it is" (ይኸው/yhew) or a call to action (ሂዱ/hidu, አግኟት/agignuat, ደውሉላት/dewlulat, ጠይቋት/teyikuat, go find/call her); usernames | Writer's own number (ቁጥሬ, kutire, "my number", "it's me"); hotlines (7711, 991); general places ("office address") |
| **blackmail** | Exposure word (photo/video/chats/የግል/yegil/private/nudes/እርቃን) + **condition/demand**: ካል-/ካላ- prefix, kal-/kala-, "or", "unless", "if you don't", **ወይ…ወይ / wey…wey** ("either…or"), unblock/meet/money demand; **image_threat**: threat to share intimate images even without a condition ("I'll post your nudes in the group", "I have your nudes") | Money + photos with no threat ("I paid 500 birr for the wedding photos") |
| **threat** | Amharic future 1st-person verb with 2nd-person feminine object **-ሻለሁ / -ሽዋለሁ / -shalehu / -ishalehu** + harm verbs (መታ, ገደል/ገል, ሰበር, ጎዳ, ቀጣ, በቀል, አሳይ); English "I will hurt/hit/kill/find you", "watch your back"; indirect: "you'll regret", "you'll pay for this", "last warning", "won't end well", "መጨረሻሽ አያምርም / mechereshash ayamrm", "I'll ruin your life"; `<THREAT_EMOJI>` | **Negation** ("I won't hurt you", አልጎዳሽም, algodashim); **playful** ("regret missing this concert 😂") |
| **sexual_harassment** | Lexicon (የብልግና, explicit, ሰውነትሽ/sewunetish, nudes…); **subtle requests**: photo/pic/video/camera + send/show/turn on + 2nd-person feminine or "alone/at night/in bed/shower/no one will see"; "what are you wearing (now)" forms (ምን ለብሰሽ/ለብሰሻል, mn/min lebsesh/lebseshal) | Safe event words (wedding/ሰርግ/serg, party, meeting) → `safe_context` |
| **stalking_control** | I saw you / I was following you / I know where you live / I'm outside your house / always waiting for you / send your location / tell me your neighbourhood (ሰፈርሽ/sefersh) / give me your password / show me your phone / who are you talking to / you can't escape me / you changed your number but I found you / I can see you're online / don't meet your friends | Friendly visits ("I'm outside, let's go 🚗", "waiting for you, I'm late for work", "give me the key") |
| **gendered_insult** | Slur lexicon (ሸርሙጣ/shermuta, ጋለሞታ/galemota, ቅሌታም/kiletam, ውሻ/wusha, ደደብ/dedeb, slut, whore, b*tch…) + "women can't…", "go back to the kitchen" patterns | Generic words like ሴት/woman/women are NOT insults (they appear in safe text) |
| any | **Quoted abuse + help question** ("…" + ምን ማድረግ አለብኝ / min madreg alebign / what should I do) → safe (`quoted_for_help`) | |

### 5.5 Models and context thresholds

- **Abuse model** (`models/abuse.joblib`): binary abusive/normal → `model_score`. If no rule fires and model_score ≥ 0.7 → abusive, severity low, reason `model_score` ("possible concern").
- **GBV type model** (`models/gbv_types.joblib`): 7 classes; used only when no rule assigned a type. Threshold **0.45 in Gasha**, **0.6 in Zebegna**. Never overrides a safe exemption.
- **Zebegna:** subtle-only or model-only matches → confidence low → admin review only.

---

## 6. Data

### 6.1 Public data
- `uhhlt/amharichatespeechranlp` (Hugging Face): 15.1k Amharic tweets labelled hate / offensive / normal → mapped to abusive vs normal. After cleaning: **14,994 rows** (6,661 hate, 2,782 offensive, 5,551 normal). Its dataset card declares no licence → describe as research use.
- AfriHate (Amharic, Afaan Oromoo, Tigrinya; Apache-2.0) is gated; optional. Both datasets are mostly **political/ethnic hate, not gender-based abuse** → that's why our own GBV data and rules are essential.
- Split 80/10/10, stratified, seed 42, saved as `data/processed/split_{train,dev,test}.csv` (columns include `text_norm`, `y`).

### 6.2 Our GBV dataset `data/gbv/team_messages.csv` (553 rows)

Columns: `id, text, language (am | am_latn | en), type, severity, source, reviewed, notes, group, split`.
- **Types (7):** threat, blackmail, doxxing, sexual_harassment, gendered_insult, stalking_control, safe (with many *tricky* safe examples).
- **Sources:** gemini (90), chatgpt (114), claude (259), **human (30, written by our native-speaker team lead)**, human_translated (60).
- **group:** rows with the same group are the same message in different languages → always keep a group in one CV fold (prevents leakage).
- **split:** `train` for all current rows; teammates' human-written messages will be added as `split=test` (never trained on) for the final honest number.
- All examples are fictional; numbers are fake (0911-000-xxx).

---

## 7. Training (what we did and why)

### 7.1 Model A — abuse model (CPU, ~2 min)
TF-IDF **character** n-grams (`char_wb`, 2–5) + `LogisticRegression(class_weight="balanced")` on normalized text. Character n-grams handle Ge'ez, Latin spellings and typos better than words.

### 7.2 Transliteration augmentation (key result)
Add a Latin-script copy of every training row via `geez_to_latin`. **Result on the Latin-transliterated test set: macro-F1 0.318 → 0.775.** On Ge'ez: 0.767 → 0.775. Without it, the model fails on Amharic typed in English letters.

### 7.3 Results to remember (Model A)
| model | test Ge'ez | test Latin copy | dev mean |
|---|---|---|---|
| tfidf_plain | 0.767 | 0.318 | 0.544 |
| tfidf_augmented (chosen) | 0.775 | 0.775 | 0.772 |
At threshold 0.7: precision 0.92, recall 0.58.

### 7.4 GBV type model (CPU, seconds)
Multi-class TF-IDF char_wb 2–5 + LR on `team_messages.csv` (split=train, all sources), Latin augmentation, **GroupKFold(5) on `group`**. Grouped CV accuracy ~0.69 overall (plain stratified CV would be inflated because translations look alike — report the grouped number).

### 7.5 Transformers on Kaggle (both lost; keep TF-IDF)
- **Abuse transformer:** `Davlan/afro-xlmr-base`, 3 epochs, max_len 128, batch 32, lr 2e-5, same split + augmentation. Dev 0.773 vs TF-IDF 0.772 (tie); 1.1 GB, ~85 ms/message vs 4 MB, <1 ms. → TF-IDF chosen (rule: transformer must win by ≥ 0.01 on dev).
- **GBV type transformer:** same base model, 8 epochs, max_len 96, batch 16, lr 3e-5, grouped 5-fold CV. Accuracy 0.651 vs TF-IDF 0.682; worse on Amharic, better only on English and threat. → TF-IDF kept.
- **Lesson for the pitch:** with ~550 examples, data, not model size, is the bottleneck.
- **Kaggle settings:** phone verified; dataset `gasha-data` (upload files flat; a new version may drop old files — re-upload all); GPU T4 x2 (code uses one GPU); Internet On; Persistence "Files only"; Environment "Pin to original"; run with "Save & Run All (Commit)"; download zip from Output.
- **Kaggle pitfalls:** pin `transformers>=4.46,<5` (5.x removed `warmup_ratio`; compute `warmup_steps` yourself); set `WANDB_DISABLED=true`; "newly initialized classifier" warning is normal.

### 7.6 Reuse these artifacts even if rebuilding
`models/abuse.joblib`, `models/gbv_types.joblib`, `models/model.yaml`, `data/processed/split_*.csv`, `data/gbv/team_messages.csv`, `engine/lexicon/*.yaml`, `data/translit_review.csv`, the Kaggle notebooks, `models/RESULTS.md`. Copy them into the new project before building.

---

## 8. Gasha specification (@QIMEMBot)

1. **Disguise:** recipe bot by default (5 recipes in content yaml: shiro, misir wot, firfir, kitfo, genfo); `/start`, `/random`. Secret word (`SECRET_WORD`, case-insensitive, never logged) opens the real menu; wrong word → a recipe. A forwarded message never unlocks. **Delete the secret-word message immediately after unlocking.**
2. **"Before you start" screen:** Telegram can store what she sends; our bot keeps nothing after the session; /clear any time. Language choice: Amharic / English.
3. **Forwarding:** classify each message as it arrives with `context="gasha"`; keep only results (never text) in memory; after 4 s quiet or ✅ Done → **summary only** (counts by type, highest severity, one explanation per type; model-only = "possible concern").
4. **Guidance by type** (content yaml) + contacts as text (Telegram buttons can't dial): **EWLA legal aid 7711** (verify it answers before the demo), **police 991**. Do **not** list Setaweet 6388 (closed 2025).
5. **Evidence PDF** (to build): in memory, Noto Sans Ethiopic; per item time, type, severity, SHA-256, text (or hashes only if she chooses); escalation timeline; footer "This report was created by the person it concerns."
6. **Silent check-in** (to build): one tap each — In danger? Need (protection / medical / counselling / legal)? Safe contact method and time window?
7. **Two consents** (to build): "Send a support request?" then, separately, "Attach your evidence report?"
8. **Referral** (to build): POST the JSON contract (section 11) to the dashboard.
9. **/clear:** delete every tracked message (bot's and hers; bots may delete incoming private messages < 48 h), wipe session, reply with a recipe + "also delete this chat". Auto-wipe memory after 30 min.
10. Commands registered from code: only /start, /random, /clear with food descriptions.

## 9. Zebegna specification (@Zebegna_guardBot)

1. Reads every text, caption and edit in groups where it is admin; `classify(context="zebegna")`; stores nothing for safe messages.
2. **Auto-remove** if severity high AND confidence medium/high AND a rule fired: delete, keep encrypted evidence, private alert to admins with **[↩️ Restore] [✅ Keep removed] [💜 Help the targeted woman]**. Restore re-posts as the bot: "↩️ Restored by the admins — message from @username:".
3. **Unsure** (low confidence / possible concern / medium): message stays; alert with **[🗑 Remove] [✅ Keep] [💜 Help the targeted woman]**.
4. Alerts go privately only to admins who pressed Start (Telegram limitation). If none reachable: one neutral group line per hour asking admins to press Start (no names, no quotes).
5. Buttons check admin rights on every press. Missing Delete right / message > 48 h → alert explains, falls back to review.
6. **/report** (reply to a message): command deleted instantly; reporter confirmed privately, or a neutral auto-deleting "Thanks, sent to the admins" — never reveals who reported.
7. /start, /help, /status, /settings (admins: alert level all / medium+high / high only; auto-remove ON/OFF; optional neutral "message removed" line).
8. Evidence encrypted in memory (Fernet), 7-day expiry, wiped on restart. Rate limit: 5 alerts/min/group then batched.
9. **To add:** admin-only "👁 Show text" (shows the flagged text privately, auto-deletes after 60 s) so admins can decide Restore with information.

## 10. Shared pieces

- `run_all.py`: Gasha + Zebegna as two Applications in one asyncio loop (so in-memory handoff codes are shared).
- `shared/handoff.py`: one-time random codes, single use, 7-day expiry → `https://t.me/QIMEMBot?start=<code>`; Gasha reads the code and loads that evidence (to wire on Dec 5).
- `shared/botutil.py`: builder with timeouts + retry; token loading with clear errors.

## 11. Referral contract (to the partner dashboard)

```json
POST {DASHBOARD_URL}/api/requests
{"ref":"GSH-0042","need":"protection","urgency":"immediate",
 "safe_contact":{"method":"telegram_message","window":"10:00-12:00"},
 "abuse_summary":{"threat":3,"doxxing":1,"severity":"high"},
 "evidence_shared":false,"consent":{"referral":true,"evidence":false},
 "created_at":"2026-12-05T11:20:00+03:00"}
```
No names, phone numbers or message text unless evidence consent is true. Gesture Mini App (optional) returns `{"danger","need","safe_contact"}` via `sendData` (only works when opened from a reply-keyboard button; needs an HTTPS page, e.g. GitHub Pages).

## 12. BotFather setup

- **Gasha:** name "ቅመም · የቤት ምግብ", recipe-only About/Description/picture (never mention GBV); **Allow Groups OFF**; everything else off.
- **Zebegna:** name "ዘበኛ · Zebegna", clear About/Description; **Group Privacy OFF**; Group Admin Rights ON with **Delete Messages only**; Channel rights off; Secretary/Guard/Inline modes off.
- Commands are set from code, not BotFather.

## 13. How to test

- `pytest -q` (523 tests at last count).
- Engine by hand: `.venv/bin/python -m engine.classify "Wey birrun laki wey photown lilkekew"`.
- Evaluate: `.venv/bin/python -m training.evaluate_gbv` (fast) / `-m training.evaluate` (full).
- Gasha alone: `.venv/bin/python -m gasha.main`; both bots: `.venv/bin/python -m run_all` (stop other copies first; one process per token).
- Phone/group test scripts: see docs/CONTINUE_HANDOFF.md section 7.

## 14. Build order (for a from-scratch rebuild, ~6 hours)

Copy section 7.6 artifacts first. Then, one prompt per milestone ("Read AGENTS.md… build only this… tests pass… commit locally"):

| # | Milestone | Time | Must pass |
|---|---|---|---|
| R0 | Skeleton, venv, requirements, .env.example, hello bots, import tests | 20 min | both bots reply |
| R1 | normalize + translit + lexicon + rules + classify (load existing models) | 90 min | rule tests for every row of 5.4; CLI works |
| R2 | Gasha: disguise, intro, forward→summary, guidance, /clear, commands | 60 min | phone test |
| R3 | Zebegna: auto-remove/review flow, alerts, restore, /report private, /status, /settings | 60 min | group test |
| R4 | Evidence PDF + check-in + two consents + referral client + mock dashboard | 60 min | PDF with Ge'ez opens on Android; mock receives JSON |
| R5 | Handoff Zebegna → Gasha; run_all; polish to criteria | 30 min | Hana demo story end to end |

If time is short: R1 and R2 first; R3 next; R4's PDF before the referral.

## 15. Adapting to the official criteria

For each released criterion, write: *have / partly / missing* → pick at most 3 changes. Typical mappings:
- "USSD / offline" → show the engine offline + a USSD crisis-guide simulator page (roadmap if no time).
- "Consent / do no harm" → two consents, summary-only, /clear, no storage, context modes, admin review.
- "Local languages" → Amharic + Latin-script Amharic today; Afaan Oromoo/Tigrinya roadmap with native partners (the design supports adding a language: lexicon + normalization + data).
- "Referral" → caseworker dashboard + consented JSON.

## 16. Known gaps (be honest in the pitch)

- Gendered insults (~60% on human rows) and some subtle harassment remain weakest.
- Latin spellings of kill/hit (egelshalehu, egedlshalehu, emetashalehu) and "alebeleziya" (otherwise) need adding.
- English negation beyond simple forms; very indirect threats.
- All numbers except the teammates' test set are development numbers.
- Amharic UI text, word lists and patterns need native-speaker review.
