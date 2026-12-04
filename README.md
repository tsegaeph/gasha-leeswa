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
- `SECRET_WORD`: the word that opens Gasha's real menu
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

Gasha looks like a recipe bot (`/start`, `/random`, `/clear`). Sending the
`SECRET_WORD` from `.env` opens the real menu; forward messages to get a
summary and safety guidance; `/clear` deletes the conversation. If a token or
the secret word is missing, the bot exits with an error saying which variable
to set.

Zebegna: add it to a group as an admin (with the Delete Messages right). It
checks every text message and caption. Clear, serious cases (threat,
blackmail, doxxing; severity high, confidence medium or high) are removed at
once and each admin who has pressed Start on the bot gets a private alert with
Restore / Keep removed / Send support. Unsure cases stay in the group and the
alert has Remove / Keep / Send support. Group commands: `/status`, `/report`
(as a reply; deleted at once, confirmed privately), `/settings` (admins:
alert level, auto-remove ON/OFF, neutral removal line), `/help`.

## Run tests

```bash
.venv/bin/python -m pytest -q
```
