# AGENTS.md — Gasha Le'Eswa (ጋሻ ለእሷ, "A shield for her")

Project context for the coding agent. Read this before every task and follow it exactly.

## What we are building

Two Telegram bots on one shared engine, for Ethiopian women facing online abuse (BRUH-Enat Hackathon 2026, Track 03: Protecting Women Online).

1. **Engine** — `engine.classify(text)` understands Amharic (Ge'ez script, `am`), Amharic written in Latin letters (`am_latn`), and English (`en`) — these three only. Afaan Oromoo and Tigrinya are on the roadmap, not in scope. It labels abuse type and severity and explains why, fully offline.
2. **Gasha** (private bot for the woman) — disguised as a recipe bot ("Ye-Bet Migib"). Language first: a new user picks አማርኛ / English before anything else, and every screen follows her choice (memory only). A secret word (`SECRET_WORD` may list several, comma-separated; compared after `engine.normalize.fold_word`) opens the real menu: welcome, then "Before you start". She forwards abusive messages; the bot replies with a **summary only** (never repeats the abuse), safety guidance by abuse type, an evidence PDF (only with consent), support contacts (EWLA 7711, police 991), a silent one-tap check-in, a consented referral to a caseworker dashboard, and /exit to wipe the session.
3. **Zebegna** (group moderation bot) — added to a Telegram group as admin. Runs `classify()` on every message. **Remove first:** every message that triggers an alert (any severity, rule-based or model-only) is deleted from the group at once, then admins are alerted privately; nothing waits for an admin. Without the Delete messages right the alert says so at the top ("⚠️ I could not remove this — give me the Delete messages right: group → Administrators → Zebegna"), never silently. Alert buttons: row 1 ↩️ Restore · ✅ Keep removed · ⛔ Ban; row 2 💜 Help the targeted woman · 🚩 Report guidance (no Remove / Keep, Warn or Mute buttons). Only the group owner or its admins can use them (checked at click time; otherwise "Only group admins can do this"). Alerts show the message text (trigger words in bold); the text stays until an admin decides (no time limit; memory only, so a restart forgets it); as soon as one admin decides, every admin's copy is edited so the text disappears, and every action is recorded in every copy with who and when ("⛔ Banned and announced by @admin · 14:52", Ethiopia time). It keeps encrypted evidence in memory and offers a "💜 Help the targeted woman" one-time link that opens Gasha. ↩️ Restore re-posts the message as the bot. ⛔ Ban asks first: 📢 Ban and announce / 🔕 Ban silently / ✖️ Cancel; needs the "Ban users" right, never fails silently; owner/admins cannot be banned; the announcement is neutral and never quotes the message or hints at who was targeted; 🔓 Unban after a ban. 🚩 Report guidance: bots cannot report accounts, so never claim an account was reported; steps + a summary without her details or the text. /settings: alert level and an optional neutral removal line (default off). `/report` is private (the command is deleted at once).
4. **Caseworker dashboard** — `dashboard/` (FastAPI + Jinja2, plain CSS/JS, no CDN, memory only), run inside `run_all` on port 8001 so it can message her through Gasha. Gasha sends it a JSON request (contract below) with `Authorization: Bearer <DASHBOARD_API_TOKEN>`. Caseworkers log in (DASHBOARD_USERS); contact details and evidence are Fernet-encrypted, contact masked until the assigned caseworker reveals it (audit-logged) and deleted when the case is closed; evidence auto-deleted after 30 days. The mock server (`mock_dashboard/`) stays for tests.

## Hard rules

1. **Synthetic data only.** Never collect, store or commit real survivor data. Public research datasets are allowed for training.
2. **CPU only, local, free.** No paid APIs. No LLM API anywhere in the core path. The engine must work with Wi-Fi off.
3. **Rules first, model second.** The engine must work with rules and word lists alone. The trained model is an optional extra signal.
4. **No message text stored on disk.** Sessions live in memory. Evidence PDFs are built in memory, sent, then discarded.
5. **Bots and tests call only `engine.classify(text)`.** Never import model internals elsewhere.
6. **All user-facing text lives in `content/*.yaml`** (am, en). Never hard-code survivor-facing text.
7. **Git is local only.** Commit after every working step with a clear message. Never add a remote, never push, never rewrite history.
8. Run `pytest -q` after every change. Never leave failing tests.
9. **Zebegna removes first, admins review after.** Every message that triggers an alert (at or above the group's alert level, or sent with /report; any severity or confidence, model-only included) is deleted at once; admins can ↩️ Restore it. Low-confidence / model-only alerts are labelled "Possible concern, please review". Nothing is posted in the group about a removal (an optional neutral line is OFF by default). If Zebegna cannot delete, the alert says why at the top and ✅ Keep removed retries.
10. Build what the current prompt asks and nothing more. Today's job is working, tested parts; connecting them end to end happens on Dec 5.

## Stack

- Python 3.11, `python-telegram-bot` v21 (async, long polling)
- `scikit-learn`, `joblib`, `pandas`, `datasets` (Hugging Face)
- `reportlab` + Noto Sans Ethiopic (Ge'ez) and Noto Sans (Latin; the Ethiopic font has none) in `assets/fonts/`, SIL OFL 1.1
- `pyyaml`, `python-dotenv`, `httpx`, `cryptography`, `pytest`
- Dashboard: `fastapi`, `uvicorn`, `jinja2`, `python-multipart` (no JS framework, no CDN)

## Privacy notes for extra features

- Exposure alert: store only a salted SHA-256 hash of an opted-in user's phone number, never the number.
- Abuse timeline / escalation: computed only over the messages forwarded in one session; nothing kept between sessions.

## Repo layout

```
gasha-leeswa/
  AGENTS.md  README.md  STATUS.md  requirements.txt  .env.example  .gitignore
  engine/
    labels.py      # GBV types, severity rules (single source of truth)
    normalize.py   # cleanup, Amharic look-alike letters, evasion tricks, emoji tokens
    translit.py    # Latin ⇄ Ge'ez transliteration
    rules.py       # phone numbers, blackmail, threats, word lists
    subtle.py      # subtle GBV: photo requests, stalking/control, indirect threats, negation
    lexicon/       # am.yaml, am_latn.yaml, en.yaml word lists; subtle.yaml patterns (native-speaker reviewed)
    model.py       # optional trained model loader
    classify.py    # classify(text) -> dict (contract below)
    explain.py     # explanation templates (am, en)
  content/         # am.yaml, en.yaml: all bot text, guidance by abuse type
  gasha/           # main.py, disguise.py, flows.py, session.py, support.py, report.py, referral.py
  zebegna/         # main.py, moderation.py, alerts.py
  shared/          # handoff codes Zebegna -> Gasha (in memory, one-time, 7-day expiry)
  training/        # load_public.py, generate_gbv.py, train.py, evaluate.py
  data/            # raw/ (gitignored), processed/, gbv/ (synthetic test set)
  models/          # abuse.joblib, RESULTS.md
  dashboard/       # app.py (FastAPI), store.py (cases, encryption, audit), auth.py, demo.py,
                   # directory.yaml, templates/, static/; python -m dashboard runs it alone
  mock_dashboard/  # server.py: accepts and prints referral JSON (tests)
  assets/fonts/    # NotoSansEthiopic-{Regular,Bold}.ttf, NotoSans-{Regular,Bold}.ttf, OFL-*.txt
  tests/
```

## Engine contract

```python
classify(text: str, context: str | None = None, highlights: bool = False) -> {
  "is_abusive": bool,
  "gbv_types": list[str],   # subset of: threat, blackmail, doxxing, stalking_control,
                            #            sexual_harassment, gendered_insult
  "severity": "none" | "low" | "medium" | "high",
  "confidence": "low" | "medium" | "high",
  "reasons": list[str],     # rule ids, e.g. "phone_number", "money_plus_exposure", "model_score"
  "explanation": {"am": str, "en": str},
  "lang": "am" | "am_latn" | "en" | "unknown",
  "model_score": float | None,
  "highlights": list[[int, int]],  # only with highlights=True: character spans of the
                                   # words that made the rules fire (Zebegna alerts)
}
```

Severity: high if threat, blackmail or doxxing; medium if stalking_control (cyberstalking, controlling behaviour; high when combined with threat), sexual_harassment, or abusive and gendered; low if abusive only; none otherwise. A model-only flag (no rule fired, only a model) stays low whatever its type, and Gasha shows it as a "possible concern", never as abuse. Confidence: high when rules fire (and the model agrees, if present), medium when only one signal fires, low otherwise.

### Context-aware sensitivity

`classify(text, context=...)`; the same rules run everywhere, the context sets how sensitive the result is:

| context | when | behaviour |
|---|---|---|
| `None` (default) | tests, CLI, anything else | unchanged: type model threshold 0.6; subtle-only matches get confidence medium |
| `"gasha"` (sensitive) | Gasha. She forwarded the message, so it was unwanted | subtle requests and stalking/control count (confidence medium); a photo request counts even without "you"; type model threshold 0.45 |
| `"zebegna"` (cautious) | Zebegna. Public group, avoid false accusations | when every abuse reason is subtle, or a model alone flagged the message, confidence is low (the alert says "possible concern"); type model threshold 0.6. Every alerted message is removed first (rule 9) |

Subtle reasons (`engine/subtle.py`, patterns in `engine/lexicon/subtle.yaml`): photo/video/camera requests aimed at her, "what are you wearing", stalking/control, indirect threats ("you'll regret this"). Negation ("I won't hurt you", አልጎዳሽም) and safe readings (wedding photos, "I'm outside, let's go 🚗", "regret missing this concert 😂") are safe exemptions that no model can override. Gasha must call `classify(text, context="gasha")`; Zebegna must call `context="zebegna"`.

## Normalization notes

- Amharic look-alike letters merged: ሀ/ሐ/ኀ → ሀ series; ሰ/ሠ → ሰ series; አ/ዐ → አ series; ጸ/ፀ → ጸ series (all 7 forms).
- Ethiopic punctuation (። ፣ ፤ ፥ ፦) → standard; 3+ repeated letters → 2; strip zero-width characters.
- Evasion: 0→o, 1→i, 3→e, 4→a, @→a, $→s (Latin text only).
- Threat emoji (🔪 🗡️ 🔫 💣 ☠️) → token `<THREAT_EMOJI>`.
- Latin-script Amharic → Ge'ez with a table generated from the Unicode fidel block (U+1200–U+137F): each row is a consonant; the 7 forms map to vowels (e/ä, u, i, a, ie/é, none/ə, o); digraphs sh, ch, ny, zh, ts, ph, kh, gn. Export the top 200 syllables to `data/translit_review.csv` for native-speaker review.
- Language detection: mostly Ge'ez characters → am; Latin text matching the Amharic Latin lexicon → am_latn; otherwise en.

## Referral contract (to the partner dashboard)

Sent only after her consent ("Send a support request to a caseworker?").

```json
POST {DASHBOARD_URL}/api/requests
{"ref":"GSH-7K2M9QXA","need":"protection","urgency":"immediate",
 "safe_contact":{"method":"telegram_message","window":"08:00-12:00"},
 "abuse_summary":{"threat":3,"doxxing":1,"severity":"high"},
 "evidence_shared":true,"consent":{"referral":true,"evidence":true},
 "created_at":"2026-12-05T11:20:00+03:00",
 "contact":{"method":"phone","value":"+251911000123"}}
```

- `ref`: `GSH-` + 8 random uppercase letters/digits; shown to her. A retry
  re-sends the same `ref` (treat it as one request).
- `need`: protection | medical | counselling | legal (also accepted: shelter, other).
- `urgency`: `immediate` (she said she is in danger now) | `soon`.
- `safe_contact.method`: `telegram_message` (through Gasha or to her
  username) | `callback` (she asked for a phone call). `window`: morning
  `08:00-12:00`, afternoon `12:00-17:00`, evening `17:00-20:00`.
- `contact` (optional; Gasha always sends it): how she agreed to be reached,
  chosen in the check-in. `{"method":"gasha"}` (default: the caseworker
  writes through Gasha, nothing about her is shared) |
  `{"method":"username","value":"@name"}` | `{"method":"phone","value":"+2519XXXXXXXX"}`
  (Ethiopian mobile, +2519/+2517, normalised; then `safe_contact.method` must
  be `callback`). Asked only after "Is this phone safe?"; consent 1 shows it
  masked (09••••••67, @ha•••). `contact.value` is the ONLY place for contact
  details: never in the PDF, never in logs.
- `abuse_summary`: counts by GBV type over the session (model-only flags not
  counted) and the highest severity. No names or message text; unknown
  fields are rejected, and phone numbers / @usernames anywhere except
  `contact.value` are rejected (`shared/referral_schema.py`,
  `shared/contact.py`).
- Every API call carries `Authorization: Bearer <DASHBOARD_API_TOKEN>`
  (401 without it; not retried).
- `evidence_shared` / `consent.evidence`: her second consent ("Also share
  your evidence report?"). Only then, after the request is accepted:

```
POST {DASHBOARD_URL}/api/requests/<ref>/evidence
Content-Type: multipart/form-data; field "file" = the evidence PDF (with message text)
```

Same timeouts and retries as the request (30 s, 3 attempts, backoff 1 s/2 s
on network errors, 429, 5xx; 4xx not retried). If the upload fails the
referral still counts and she is told. The PDF is built in memory and dropped.

Caseworker replies: Gasha keeps ref -> her chat id and language in memory
(7 days; /clear removes it). `gasha.main.deliver_caseworker_message(app, ref,
text)` sends "💬 Message about your request <ref>:" + text in her language and
returns False for an unknown/expired ref. The dashboard ("Message her through
Gasha") calls it in-process when run by `run_all`.

## Environment

`.env` (never committed): `GASHA_TOKEN`, `ZEBEGNA_TOKEN`, `SECRET_WORD` (one or more words, comma-separated), `DASHBOARD_URL=http://localhost:8001`, `FERNET_KEY`, `DASHBOARD_USERS` (`name:password,name2:password`), `DASHBOARD_API_TOKEN`, `DASHBOARD_DEMO` (`1` = three fictional demo cases).

## Git rules
- Never add Co-Authored-By, "Generated with", Claude-Session or any AI
  attribution to commits or PRs. Never change the git author.
- Never use `git add -A` or `git add .`; add files by name.
- Never commit .env, *.swp, models/transformer/, models/gbv_transformer/.