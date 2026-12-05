# Gasha Le'Eswa (ጋሻ ለእሷ, "A shield for her")

Two Telegram bots on one offline engine that detects online abuse against women:
**Gasha** (@QIMEMBot), a private support bot, and **Zebegna** (@Zebegna_guardBot),
a group moderation bot. See `AGENTS.md` for the full design.

## Setup (Linux, Python 3.11)

```bash
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

## Configure tokens

```bash
cp .env.example .env
```

Edit `.env` and replace the placeholders:

- `GASHA_TOKEN`: token for @QIMEMBot (from @BotFather)
- `ZEBEGNA_TOKEN`: token for @Zebegna_guardBot
- `SECRET_WORD`: the word(s) that open Gasha's real menu. Several words are
  allowed, separated by commas: `SECRET_WORD=berbere,በርበሬ`. Any of them
  unlocks; Latin is compared case-insensitively, Ge'ez with Amharic
  look-alike letters merged (ሠላም = ሰላም, ሐ = ሀ, ዐ = አ, ፀ = ጸ).
- `FERNET_KEY`: encrypts Zebegna's in-memory evidence. Make one with
  `.venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
  (if it is missing, Zebegna uses a temporary key and logs a warning)
- `DASHBOARD_URL`: where Gasha sends referrals; the dashboard listens on
  its port (default `http://localhost:8001`)
- `DASHBOARD_USERS`: caseworker accounts, `name:password,name2:password`
  (hashed at startup; use long passwords)
- `DASHBOARD_API_TOKEN`: shared secret for Gasha → dashboard API calls. Make
  one with `.venv/bin/python -c "import secrets; print(secrets.token_urlsafe(32))"`
- `DASHBOARD_DEMO`: `1` seeds three fictional demo cases

`.env` is git-ignored. Never commit it.

## Run the bots and the dashboard

Both bots and the caseworker dashboard in one process (they share the
in-memory handoff codes, and the dashboard can message her through Gasha):

```bash
.venv/bin/python -m run_all
```

Open http://localhost:8001 and log in with a `DASHBOARD_USERS` account. If
Telegram is unreachable, run_all logs "No connection to Telegram, retrying
in 10 s..." and keeps the dashboard running. The dashboard alone (cannot
deliver messages to her): `.venv/bin/python -m dashboard`. The mock
(`.venv/bin/python -m mock_dashboard.server`) is kept for tests; don't run
it at the same time (same port).

Or each bot on its own. All run in the foreground with long polling; stop
with Ctrl+C.

```bash
.venv/bin/python -m gasha.main
.venv/bin/python -m zebegna.main
```

Gasha looks like a recipe bot (`/start`, `/random`, `/clear`). A new user is
first asked for her language (አማርኛ / English); every screen after that is in
her choice (kept in memory only; "🌐 ቋንቋ / Language" in the recipe menu
changes it). Sending one of the `SECRET_WORD`s opens the real menu with a
welcome and "Before you start"; forward messages to get a summary and safety
guidance; `/clear` deletes the conversation. 🤝 Get support asks how a
caseworker may reach her (through Gasha only / her Telegram username / a
phone call, after "Is this phone safe?"), shows exactly what will be shared,
and sends nothing without her consent. If a token or
the secret word is missing, the bot exits with an error saying which variable
to set.

Zebegna: add it to a group as an admin (with the Delete Messages and Ban users rights). It
checks every text message and caption. Clear, serious cases (threat,
blackmail, doxxing; severity high, confidence medium or high) are removed at
once and each admin who has pressed Start on the bot gets a private alert with
Restore / Keep removed / Help the targeted woman. Unsure cases stay in the
group and the alert has Remove / Keep / Help the targeted woman. Alerts show
the message text (trigger words in bold) with type, severity, confidence and
explanation until an admin decides (no time limit; a restart forgets it); as
soon as one admin decides, every admin's copy is edited so the text
disappears. Every action is recorded in every copy, with who and when
("🗑 Removed by @admin · 14:52", Ethiopia time). Every alert also has ⛔ Ban
(asks first: ban and announce, ban silently, or cancel; needs the "Ban
users" right), ⚠️ Warn (removes the message, neutral "Strike N of 3" line),
🔇 Mute 24 h, and 🚩 Report guidance (how to report the account in the
Telegram app; bots cannot report accounts themselves). Group commands: `/status`, `/report`
(as a reply; deleted at once, confirmed privately), `/settings` (admins:
alert level, auto-remove ON/OFF, neutral removal line, auto-mute after 3
strikes), `/help`.

Caseworker dashboard (`dashboard/`): case queue (urgency first, filters,
auto-refresh), case page (contact masked until "Reveal contact", safe time
window, abuse counts, evidence PDF, status workflow, audit log), "Message
her through Gasha", referral directory (`dashboard/directory.yaml`: add only
verified numbers). Amharic / English toggle. Everything is in memory only;
contact details and evidence are encrypted with `FERNET_KEY`.

## Run tests

```bash
.venv/bin/python -m pytest -q
```

## Team

The merged team Gasha + Le'Eswa: see [TEAM.md](TEAM.md).

## Data and credits

- **Amharic Hate Speech dataset** — `uhhlt/amharichatespeechranlp` on
  Hugging Face; Ayele et al., RANLP 2023
  ([paper](https://aclanthology.org/2023.ranlp-1.6)). Used **only** to train
  the general abuse model (`models/abuse.joblib`, an optional extra signal;
  the engine works with rules alone). It is not part of the repo's files:
  `python -m training.load_public` downloads it, and @handles, e-mail
  addresses, links and phone numbers are replaced with `@USER`, `URL` and
  `PHONE` before training.
- **GBV and survivor examples** (`data/gbv/`, tests, demo cases) are
  synthetic or written by the team, with fake names, numbers, usernames and
  addresses. **No real survivor data is used** anywhere in this project.
- Fonts: Noto Sans Ethiopic and Noto Sans (SIL Open Font License 1.1,
  `assets/fonts/`).
