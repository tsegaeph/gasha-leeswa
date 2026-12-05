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
- `DASHBOARD_URL`: used in a later milestone

`.env` is git-ignored. Never commit it.

## Run the bots

Both bots in one process (they share the in-memory handoff codes):

```bash
.venv/bin/python -m run_all
```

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
guidance; `/clear` deletes the conversation. If a token or
the secret word is missing, the bot exits with an error saying which variable
to set.

Zebegna: add it to a group as an admin (with the Delete Messages right). It
checks every text message and caption. Clear, serious cases (threat,
blackmail, doxxing; severity high, confidence medium or high) are removed at
once and each admin who has pressed Start on the bot gets a private alert with
Restore / Keep removed / Send support. Unsure cases stay in the group and the
alert has Remove / Keep / Send support. Alerts show the message text (trigger
words in bold) with type, severity, confidence and explanation; as soon as
one admin decides, every admin's copy is edited so the text disappears and
only the decision remains ("🗑 Removed by @admin — Threat, high"). Without a
decision the text disappears after 24 hours. Group commands: `/status`, `/report`
(as a reply; deleted at once, confirmed privately), `/settings` (admins:
alert level, auto-remove ON/OFF, neutral removal line), `/help`.

## Run tests

```bash
.venv/bin/python -m pytest -q
```
