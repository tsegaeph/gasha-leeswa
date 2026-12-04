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
- `SECRET_WORD`, `DASHBOARD_URL`, `FERNET_KEY`: used in later milestones

`.env` is git-ignored. Never commit it.

## Run the bots

Each bot runs in the foreground with long polling. Stop it with Ctrl+C.

```bash
.venv/bin/python -m gasha.main
.venv/bin/python -m zebegna.main
```

Gasha looks like a recipe bot (`/start`, `/random`, `/clear`). Sending the
`SECRET_WORD` from `.env` opens the real menu; forward messages to get a
summary and safety guidance; `/clear` deletes the conversation. If a token or
the secret word is missing, the bot exits with an error saying which variable
to set. Zebegna still only replies `hello` to `/start`.

## Run tests

```bash
.venv/bin/python -m pytest -q
```
