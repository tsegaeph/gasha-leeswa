# Gasha Le'Eswa (ጋሻ ለእሷ, "A shield for her")

**Hidden help, evidence and a caseworker route for women abused on Telegram — in Amharic and English.**

BRUH-Enat Hackathon 2026 · Track 03: Protecting Women Online · Team Gasha + Le'Eswa ([TEAM.md](TEAM.md))

## Live demo

| | |
|---|---|
| Caseworker dashboard | https://&lt;render-url&gt; (login given to judges privately) |
| Gasha (private support bot) | [@QIMEMBot](https://t.me/QIMEMBot) |
| Zebegna (group moderation bot) | [@Zebegna_guardBot](https://t.me/Zebegna_guardBot) |

## The problem

Ethiopian women on Telegram face threats, sextortion ("send money or I post your photos"), doxxing of their phone number or address, stalking and sexual harassment, often in Amharic, written in Ge'ez letters or in Latin letters. Most moderation tools do not understand Amharic. A woman who is being abused often shares her phone with the abuser, so a visible "abuse help" app can put her in more danger. Group admins see abuse only after it has spread, and the woman rarely has evidence a lawyer or the police can use.

## What it does

One offline engine powers three tools:

- **Zebegna (ዘበኛ, "guard"): group moderation bot.** Added to a Telegram group as an admin, it checks every message. Any message that triggers an alert is **removed at once**, and only then are the admins alerted privately. They can ↩️ Restore it, ✅ Keep it removed or ⛔ Ban the sender (announced or silent). They can also send the targeted woman a one-time 💜 link that opens Gasha, or open 🚩 report guidance. Every admin's copy shows who did what and when. The message text disappears from every copy as soon as one admin decides.
- **Gasha (ጋሻ, "shield"): private support bot.** It looks like a recipe bot ("Ye-Bet Migib"). A secret word opens the real menu. She forwards abusive messages and gets a short summary (the abuse is never repeated back to her), safety guidance for that type of abuse, an evidence PDF (only if she agrees), support contacts (EWLA 7711, police 991) and a silent check-in. She can also ask for a caseworker referral. `/clear` wipes the session.
- **Caseworker dashboard:** a web app (FastAPI) for caseworkers at a partner organisation. It has a case queue (urgent cases first), a case page with the abuse summary, safe contact window, evidence PDF, status workflow and audit log, and "Message her through Gasha". The interface is in Amharic and English.
- **Engine:** `engine.classify(text)` labels the abuse type (threat, blackmail, doxxing, stalking/control, sexual harassment, gendered insult) and severity, and explains why in Amharic and English. It works with rules and word lists first. A small trained model adds an optional extra signal. It runs on a CPU with no network.

## How it fits together

```mermaid
flowchart LR
    subgraph Telegram
        G[Telegram group]
        W[Woman's private chat]
        A[Group admins]
    end

    subgraph "One process (run_all)"
        E["Engine<br/>classify(text)<br/>rules first, model second"]
        Z[Zebegna bot]
        GA["Gasha bot<br/>(recipe disguise)"]
        H[(One-time handoff codes<br/>memory only)]
        D["Caseworker dashboard<br/>FastAPI, memory only,<br/>Fernet-encrypted"]
    end

    C[Caseworker]

    G -- every message --> Z
    Z -- classify --> E
    Z -- 1. remove at once --> G
    Z -- 2. private alert --> A
    A -- "Restore / Keep removed / Ban" --> Z
    Z -- "💜 one-time link" --> H
    H -- opens --> GA
    W -- "secret word, forwards" --> GA
    GA -- classify --> E
    GA -- "summary, guidance,<br/>evidence PDF (consent)" --> W
    GA -- "referral JSON + PDF<br/>(two consents, bearer token)" --> D
    C -- "login, reveal contact (audited)" --> D
    D -- "message her through Gasha" --> GA
```

## Safety and privacy by design

- **Remove first, admins review after.** Zebegna never leaves an abusive message up while it waits for a human. Uncertain cases are labelled "Possible concern, please review", and an admin can restore a message with one tap. Nothing is posted in the group about a removal. An optional neutral line is off by default. If Zebegna lacks the *Delete messages* right, the alert says so at the top; it never fails silently.
- **Disguise and secret word.** Gasha looks and behaves like a recipe bot. The real menu opens only after a secret word, which can be several words in Latin or Ge'ez letters.
- **Consent twice.** Nothing leaves Gasha without her explicit "yes". The first consent covers the referral and shows exactly what will be shared. The second, separate consent covers sharing the evidence PDF. She chooses how she may be contacted (through Gasha only, her username, or a phone call after "Is this phone safe?").
- **Memory only.** No message text is stored on disk. Sessions, alerts, handoff codes and dashboard cases live in memory. Evidence PDFs are built in memory, sent, then dropped. Contact details and evidence in the dashboard and Zebegna's evidence are encrypted with Fernet. Evidence is deleted automatically after 30 days.
- **Contact masked, reveal audited.** The dashboard shows her contact masked (09••••••67). Only the assigned caseworker can reveal it, every reveal is written to the case's audit log, and the contact is deleted when the case is closed.
- **Minimal referral data.** The referral carries abuse counts by type, the highest severity, her need, urgency and a safe time window. It carries no names and no message text. The schema rejects phone numbers or @usernames anywhere except the contact field she agreed to.
- **Hardened dashboard.** Login with lockout, CSRF tokens, HttpOnly + SameSite=Strict cookies (Secure behind HTTPS), a self-only Content-Security-Policy, `X-Frame-Options: DENY`, no CDN (fonts and scripts are served locally), and `Cache-Control: no-store`.
- **Offline and free.** No paid APIs and no LLM anywhere in the core path. The engine works with Wi-Fi off.

## Honest limits

- **Not end-to-end encrypted.** Messages travel through Telegram's servers, and Telegram bots cannot use secret chats.
- **Bots cannot report accounts to Telegram.** Zebegna gives admins step-by-step report guidance and a summary they can attach. It never claims that an account was reported.
- **Memory only means a restart forgets everything:** open alerts, sessions and dashboard cases. This is deliberate, but it is not durable case management yet.
- **The Amharic word lists and explanations still need native-speaker review.** This includes the transliteration table (`data/translit_review.csv`).
- **The model numbers are development numbers.** The abuse model (TF-IDF + logistic regression) scores macro-F1 0.77 on the public Amharic hate-speech test split. The GBV-type numbers come from synthetic, team-written examples that the rules were written against, so they are optimistic. There is no independent test set yet. Details: [models/RESULTS.md](models/RESULTS.md).
- **Detection is text only.** Zebegna does not analyse images, voice notes or videos, only their captions.

## Languages

- **Amharic** in Ge'ez script (`am`)
- **Amharic written in Latin letters** (`am_latn`, e.g. "foto lekalehu"), transliterated to Ge'ez before the rules run
- **English** (`en`)

Every user-facing screen is available in Amharic and English. The user picks a language first. **Roadmap:** Afaan Oromoo and Tigrinya.

## Quick start (local)

Requires Python 3.11 on Linux or macOS.

```bash
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt   # full set (training + tests)
cp .env.example .env                                    # then fill in the values
.venv/bin/python -m run_all
```

`run_all` starts Gasha, Zebegna and the dashboard in one process. Open http://127.0.0.1:8001 and log in with an account from `DASHBOARD_USERS`. To run each part alone: `python -m gasha.main`, `python -m zebegna.main` or `python -m dashboard`.

Try the engine from the command line:

```bash
.venv/bin/python -m engine.classify "ብር ካልላክሽ ፎቶሽን እለጥፋለሁ"
```

**Zebegna:** add it to a group as an admin with the *Delete messages* and *Ban users* rights. Each admin presses Start on the bot once to receive alerts. Group commands: `/status`, `/report` (as a reply; deleted at once), `/settings` (alert level, neutral removal line), `/help`.

## Configuration

All settings are environment variables (or a `.env` file, never committed). [.env.example](.env.example) lists every variable with a placeholder.

| Variable | Purpose |
|---|---|
| `GASHA_TOKEN` | Telegram bot token for Gasha |
| `ZEBEGNA_TOKEN` | Telegram bot token for Zebegna |
| `SECRET_WORD` | Word(s) that open Gasha's real menu (comma-separated) |
| `FERNET_KEY` | Key that encrypts evidence and contact details in memory |
| `DASHBOARD_USERS` | Caseworker logins (`name:password`, comma-separated) |
| `DASHBOARD_API_TOKEN` | Shared bearer token for Gasha → dashboard calls |
| `DASHBOARD_URL` | Where Gasha sends referrals (default: same process) |
| `DASHBOARD_DEMO` | `1` seeds three fictional demo cases |
| `DASHBOARD_SECURE_COOKIES` | `1` marks cookies Secure (behind HTTPS) |
| `RUN_BOTS` | `1` (default) bots + dashboard; `0` dashboard only |
| `PORT` | Set by the host; the dashboard then listens on `0.0.0.0:$PORT` |

## Deploy on Render

1. Create a **Web Service** from this repository.
2. **Build command:** `pip install -r requirements-deploy.txt` (runtime packages only, no torch). Python 3.11.9 comes from `.python-version`.
3. **Start command:** `python -m run_all`
4. **Health check path:** `/healthz`
5. **Environment:** set `GASHA_TOKEN`, `ZEBEGNA_TOKEN`, `SECRET_WORD`, `FERNET_KEY`, `DASHBOARD_USERS`, `DASHBOARD_API_TOKEN` and `DASHBOARD_SECURE_COOKIES=1`. Optionally set `DASHBOARD_DEMO=1`. Leave `DASHBOARD_URL` unset: Gasha then reaches the dashboard at `http://127.0.0.1:$PORT` inside the same process.
6. Run **one instance only**. Telegram allows one poller per bot token. If another copy is running (for example on a laptop), the log says "Another copy of this bot is running with the same token — stop it."

The service fits in 512 MB of RAM (about 310 MB peak, with the models loaded once at startup). On a free instance that sleeps when idle, the bots stop polling while it sleeps.

## Tests

```bash
.venv/bin/python -m pytest -q
```

The suite has more than 880 tests. They cover the engine (rules, normalisation, transliteration, subtle abuse, negation), both bots' flows with a fake Telegram, the referral schema, the dashboard (auth, CSRF, encryption, audit, expiry, security headers) and the deploy settings. All test data is synthetic.

## Project structure

```
engine/          classify(): normalisation, transliteration, rules, subtle patterns,
                 optional model, explanations; word lists in engine/lexicon/
gasha/           private support bot: disguise, flows, session, evidence PDF, referral
zebegna/         group moderation bot: remove first, alerts, admin actions, evidence
dashboard/       caseworker dashboard (FastAPI + Jinja2, plain CSS/JS)
shared/          handoff codes, referral schema, contact masking, content loader
content/         all user-facing text (am.yaml, en.yaml)
training/        dataset download, training and evaluation scripts
models/          trained TF-IDF models and RESULTS.md
mock_dashboard/  minimal referral receiver used by tests
tests/           pytest suite
docs/            internal planning notes
run_all.py       runs both bots and the dashboard in one process
```

## Data and credits

- **Amharic Hate Speech dataset:** `uhhlt/amharichatespeechranlp` on Hugging Face, by Ayele et al., RANLP 2023 ([paper](https://aclanthology.org/2023.ranlp-1.6)). It is used only to train the general abuse model (`models/abuse.joblib`, an optional signal). It is not stored in the repository: `python -m training.load_public` downloads it, and handles, e-mail addresses, links and phone numbers are masked before training.
- **GBV examples** (`data/gbv/`, tests, demo cases) are synthetic or written by the team, with fictional names, numbers and addresses. **No real survivor data is used anywhere in this project.**
- **Fonts:** Noto Sans Ethiopic and Noto Sans, SIL Open Font License 1.1 (`assets/fonts/`).
- **Support contacts** in the bots: EWLA (Ethiopian Women Lawyers Association) 7711 and police 991.

## Team

Built by the merged team **Gasha + Le'Eswa**. See [TEAM.md](TEAM.md).

## Roadmap

- Afaan Oromoo and Tigrinya
- Native-speaker review of the Amharic word lists, explanations and transliteration
- An independent test set of real-world-style (still synthetic) examples, then final model numbers
- Optional durable, encrypted case storage for partner organisations that need it
- Image and voice-note screening (for example, leaked-photo detection by hash, never by storing images)
- Exposure alert: warn opted-in users when their own number is posted (salted hash only)
