"""Language-first Gasha, several secret words, and the message text inside
Zebegna alerts (shown until an admin decides, no time limit). Telegram is replaced by
fake bots. Synthetic data only."""

import asyncio
import logging
from types import SimpleNamespace

import pytest

from engine.normalize import fold_word
from gasha import disguise, flows
from gasha import main as gm
from gasha.session import SessionStore
from shared.content import LANGS, text
from tests.test_zebegna import (ADMIN, ADMIN2, GROUP, MEMBER, THREAT, UNSURE, Clock, FakeBot,
                                guard, msg, result, run)
from zebegna import alerts
from zebegna.evidence import AUTO_REMOVED, PENDING, REMOVED, RESTORED

SECRETS = "berbere, በርበሬ"
CHAT = 55
ABUSIVE = "I will kill you tonight"


# =====================================================================
# Gasha: fakes
# =====================================================================

class GashaBot:
    def __init__(self):
        self.sent, self.deleted = [], []

    async def send_message(self, chat_id, body, **kw):
        self.sent.append((chat_id, body, kw))
        return SimpleNamespace(message_id=500 + len(self.sent))

    async def delete_message(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))
        return True

    async def delete_messages(self, chat_id, ids):
        self.deleted += [(chat_id, i) for i in ids]
        return True

    def bodies(self):
        return [b for _, b, _ in self.sent]


class Query:
    def __init__(self, data):
        self.data = data
        self.answers, self.edits = [], []

    async def answer(self, *a, **kw):
        self.answers.append((a, kw))

    async def edit_message_text(self, body, **kw):
        self.edits.append((body, kw))


class Gasha:
    """One fake chat with Gasha. Telegram's app language is English, so any
    Amharic on screen comes from her choice."""

    def __init__(self, secrets=SECRETS, store=None):
        self.bot = GashaBot()
        self.store = store if store is not None else SessionStore()
        app = SimpleNamespace(bot_data={gm.STORE: self.store,
                                        gm.SECRET: disguise.parse_secrets(secrets)})
        self.ctx = SimpleNamespace(application=app, bot=self.bot)
        self.next_id = 1

    def _update(self, body=None, forwarded=False):
        self.next_id += 1
        m = SimpleNamespace(message_id=self.next_id, text=body, caption=None,
                            forward_origin=object() if forwarded else None)
        return SimpleNamespace(effective_message=m, effective_chat=SimpleNamespace(id=CHAT),
                               effective_user=SimpleNamespace(language_code="en"))

    def command(self, handler):
        run(handler(self._update("/x"), self.ctx))

    def say(self, body, forwarded=False):
        update = self._update(body, forwarded)
        run(gm.on_message(update, self.ctx))
        return update.effective_message.message_id

    def press(self, data):
        q = Query(data)
        update = SimpleNamespace(callback_query=q, effective_chat=SimpleNamespace(id=CHAT),
                                 effective_user=SimpleNamespace(language_code="en"))
        run(gm.on_button(update, self.ctx))
        return q

    @property
    def last(self):
        return self.bot.sent[-1]

    def keyboard_data(self, kw):
        return [b.callback_data for row in kw["reply_markup"].inline_keyboard for b in row]

    def forward_and_summarise(self, body=ABUSIVE):
        """Forward one message, then tap Done (no 4-second wait)."""
        async def go():
            update = self._update(body, forwarded=True)
            await gm.on_message(update, self.ctx)
            q = Query("done")
            await gm.on_button(SimpleNamespace(
                callback_query=q, effective_chat=SimpleNamespace(id=CHAT),
                effective_user=SimpleNamespace(language_code="en")), self.ctx)
            return q
        return run(go())


def _question_ok(body, kw):
    assert body == flows.choose_lang()
    assert text("choose_lang", "am") in body and text("choose_lang", "en") in body
    buttons = [b for row in kw["reply_markup"].inline_keyboard for b in row]
    assert [(b.text, b.callback_data) for b in buttons] == [("አማርኛ", "lang:am"), ("English", "lang:en")]


# =====================================================================
# Gasha: language first
# =====================================================================

def test_start_asks_language_first():
    g = Gasha()
    g.command(gm.cmd_start)
    assert len(g.bot.sent) == 1
    _question_ok(*g.last[1:])
    assert g.store.lang_of(CHAT) is None


@pytest.mark.parametrize("lang", LANGS)
def test_choice_shows_recipe_menu_in_that_language(lang):
    g = Gasha()
    g.command(gm.cmd_start)
    q = g.press(f"lang:{lang}")
    assert g.store.lang_of(CHAT) == lang
    [(body, kw)] = q.edits  # the question turns into the recipe menu
    assert body == text("recipe_menu", lang)
    titles = [b.text for row in kw["reply_markup"].inline_keyboard for b in row]
    assert titles[:5] == [disguise.recipe_title(k, lang) for k in disguise.RECIPE_KEYS]
    assert titles[5:] == [text("random_button", lang), "🌐 ቋንቋ / Language"]
    # /start again: straight to the menu, no question
    g.command(gm.cmd_start)
    assert g.last[1] == text("recipe_menu", lang)


@pytest.mark.parametrize("handler", [gm.cmd_random, None])
def test_first_message_or_random_from_new_user_asks_language(handler):
    g = Gasha()
    if handler:
        g.command(handler)
    else:
        g.say("hello, any recipe for shiro?")
    [(_, body, kw)] = g.bot.sent  # only the question, no recipe yet
    _question_ok(body, kw)
    assert not g.store.peek(CHAT).unlocked


def test_language_kept_in_memory_across_clear_and_expiry():
    clock = Clock()
    store = SessionStore(clock=clock)
    g = Gasha(store=store)
    g.command(gm.cmd_start)
    g.press("lang:am")
    g.command(gm.cmd_clear)
    assert store.lang_of(CHAT) == "am" and CHAT not in store
    assert text("cleared", "am") in g.last[1]
    clock.t += 3600
    store.expire()
    g.command(gm.cmd_random)  # no second question, recipe in Amharic
    assert g.last[1] in {disguise.recipe(k, "am") for k in disguise.RECIPE_KEYS}
    # memory only: a new store (a restart) has forgotten it
    assert SessionStore().lang_of(CHAT) is None


def test_language_button_changes_language():
    g = Gasha()
    g.command(gm.cmd_start)
    g.press("lang:en")
    q = g.press(gm.LANG_MENU)
    _question_ok(*g.last[1:])
    assert q.answers
    q = g.press("lang:am")
    assert q.edits[0][0] == text("recipe_menu", "am") and g.store.lang_of(CHAT) == "am"
    g.say("shiro?")
    assert g.last[1] in {disguise.recipe(k, "am") for k in disguise.RECIPE_KEYS}


@pytest.mark.parametrize("lang", LANGS)
def test_every_gasha_screen_in_chosen_language(lang):
    g = Gasha()
    g.command(gm.cmd_start)
    g.press(f"lang:{lang}")
    # recipes
    q = g.press("recipe:shiro")
    assert g.last[1] == disguise.recipe("shiro", lang)
    g.press("random")
    assert g.last[1] in {disguise.recipe(k, lang) for k in disguise.RECIPE_KEYS}
    g.command(gm.cmd_random)
    assert g.last[1] in {disguise.recipe(k, lang) for k in disguise.RECIPE_KEYS}
    g.say("tell me something")
    assert g.last[1] in {disguise.recipe(k, lang) for k in disguise.RECIPE_KEYS}
    # unlock: welcome, then "Before you start", no language question
    n = len(g.bot.sent)
    g.say("berbere")
    assert g.bot.bodies()[n:] == [text("welcome", lang), text("intro", lang)]
    # nothing pending yet: the toast is in her language
    q = g.press("done")
    assert q.answers[0][0] == (text("nothing_pending", lang),)
    # forward → ack with Done button, then summary and guidance
    n = len(g.bot.sent)
    g.forward_and_summarise()
    ack, summary, guidance = g.bot.sent[n:]
    assert ack[1] == text("ack", lang)
    assert ack[2]["reply_markup"].inline_keyboard[0][0].text == text("done_button", lang)
    assert summary[1].startswith(text("summary.header", lang, n=1))
    assert text("types.threat.name", lang) in summary[1]
    assert text("severity.high", lang) in summary[1]
    assert guidance[1].startswith(text("guidance_header", lang))
    assert guidance[1].endswith(text("contacts", lang))
    assert ABUSIVE not in summary[1] + guidance[1]
    # unlock again later in the session: the short menu
    g.say("BERBERE")
    assert g.last[1] == text("menu", lang)
    # exit
    g.command(gm.cmd_clear)
    assert g.last[1].endswith(text("cleared", lang))


@pytest.mark.parametrize("lang", LANGS)
def test_secret_word_as_first_message_then_welcome(lang):
    g = Gasha()
    mid = g.say("በርበሬ")
    assert (CHAT, mid) in g.bot.deleted  # secret word deleted at once
    assert g.store.peek(CHAT).unlocked
    [(_, body, kw)] = g.bot.sent
    _question_ok(body, kw)
    q = g.press(f"lang:{lang}")
    assert q.edits[0][0] == text("welcome", lang)  # question becomes the welcome
    assert g.last[1] == text("intro", lang)  # then "Before you start"
    assert sum(b == flows.choose_lang() for b in g.bot.bodies()) == 1  # asked once
    assert g.store.peek(CHAT).intro_seen


def test_language_change_while_unlocked_shows_menu():
    g = Gasha()
    g.command(gm.cmd_start)
    g.press("lang:en")
    g.say("berbere")
    q = g.press("lang:am")
    assert q.edits[0][0] == text("menu", "am")


def test_no_old_intro_language_line():
    for lang in LANGS:
        assert "Choose your language" not in text("intro", lang)
        assert "ቋንቋ ምረጪ" not in text("intro", lang)


# =====================================================================
# Gasha: several secret words
# =====================================================================

def test_parse_secrets():
    assert disguise.parse_secrets("berbere, በርበሬ ,, Mitmita ") == ("berbere", "በርበሬ", "mitmita")
    assert disguise.parse_secrets("") == () and disguise.parse_secrets(None) == ()
    assert disguise.parse_secrets(" , ") == ()
    assert disguise.parse_secrets(["ሠላም", "ሰላም"]) == ("ሰላም",)  # same word after folding


@pytest.mark.parametrize("message", [
    "berbere", "BERBERE", "  Berbere \n", "berbere.", "በርበሬ", "በርበሬ።", " በርበሬ ",
    "mitmita", "MitMita",
])
def test_any_secret_word_unlocks(message):
    assert disguise.is_secret(message, "berbere,በርበሬ,mitmita")
    assert disguise.route(message, "berbere,በርበሬ,mitmita", unlocked=False) == disguise.UNLOCK


@pytest.mark.parametrize("secret,variant", [
    ("ሰላም", "ሠላም"),      # ሰ / ሠ
    ("ሀበሻ", "ሐበሻ"),      # ሀ / ሐ
    ("ሀበሻ", "ኀበሻ"),      # ሀ / ኀ
    ("አበባ", "ዐበባ"),      # አ / ዐ
    ("ጸሀይ", "ፀሐይ"),      # ጸ / ፀ and ሀ / ሐ
    ("ሹሩባ", "ሹሩባ"),
])
def test_geez_homophone_variants_match(secret, variant):
    assert disguise.is_secret(variant, f"berbere,{secret}")
    assert disguise.is_secret(secret, f"berbere,{variant}")
    assert fold_word(secret) == fold_word(variant)


@pytest.mark.parametrize("message", [
    "berber", "berbere please", "በርበሬ ቅመም", "በርበር", "", None, "b e r b e r e", "berbere,በርበሬ",
])
def test_non_secret_words_do_not_unlock(message):
    assert not disguise.is_secret(message, SECRETS)


def test_forwarded_secret_never_unlocks():
    assert disguise.route("በርበሬ", SECRETS, unlocked=False, forwarded=True) == disguise.RECIPE


def test_each_word_unlocks_in_the_bot_and_is_never_logged(caplog):
    caplog.set_level(logging.DEBUG)
    for word in ("Berbere", "በርበሬ"):
        g = Gasha()
        g.command(gm.cmd_start)
        g.press("lang:en")
        g.say(word)
        assert g.store.peek(CHAT).unlocked
    assert "berbere" not in caplog.text.lower() and "በርበሬ" not in caplog.text


def test_require_secret_accepts_several_words(tmp_path, monkeypatch):
    from shared.botutil import require_secret
    env = tmp_path / "env"
    env.write_text("")
    monkeypatch.setenv("SECRET_WORD", "berbere,በርበሬ")
    assert require_secret(env_path=env) == "berbere,በርበሬ"
    monkeypatch.setenv("SECRET_WORD", " , ")
    with pytest.raises(SystemExit):
        require_secret(env_path=env)


def test_build_app_parses_secret_words():
    app = gm.build_app("123:ABC", "Berbere, በርበሬ")
    assert app.bot_data[gm.SECRET] == ("berbere", "በርበሬ")


# =====================================================================
# Gasha: commands in both languages
# =====================================================================

def test_commands_registered_per_language():
    calls = []

    class Bot:
        async def set_my_commands(self, cmds, language_code=None, **kw):
            calls.append((language_code, [(c.command, c.description) for c in cmds]))

    async def go():
        app = SimpleNamespace(bot=Bot(), bot_data={gm.STORE: SessionStore()})
        await gm.post_init(app)
        app.bot_data["sweeper"].cancel()
    run(go())
    by_lang = dict(calls)
    assert set(by_lang) == {None, "am"}  # default (English) and Amharic
    for code, lang in ((None, "en"), ("am", "am")):
        assert by_lang[code] == [(c, text(f"commands.{c}", lang)) for c in ("start", "random", "clear")]


# =====================================================================
# Zebegna: the text inside the alert
# =====================================================================

def boss(uid=ADMIN, username="boss"):
    return SimpleNamespace(id=uid, first_name=f"U{uid}", username=username)


@pytest.mark.parametrize("lang", LANGS)
def test_alert_shows_text_bold_and_details(lang):
    r = result(types=("threat",))
    out = alerts.alert_text(r, "G <1>", "https://t.me/c/1/2", lang,
                            body="nege <x> egelshalehu & bye", spans=[(9, 20)])
    assert "nege &lt;x&gt; <b>egelshalehu</b> &amp; bye" in out
    assert "<blockquote>" in out and "G &lt;1&gt;" in out
    for part in (text("types.threat.name", lang), text("severity.high", lang),
                 text(f"zebegna.confidence.medium", lang), f"{lang.upper()}-EXPLAIN",
                 text("zebegna.alert.privacy", lang)):
        assert part in out


def test_alert_text_is_shortened():
    out = alerts.alert_text(result(), "G", None, "en", body="kill " + "x" * 5000, spans=[(0, 4)])
    assert out.count("x") <= alerts.TEXT_MAX_CHARS and text("zebegna.alert.cut", "en") in out
    assert len(out) < 4096


def test_no_show_text_button_anywhere():
    assert not hasattr(alerts, "SHOW")
    for status in alerts.STATUS_ACTIONS:
        for row in alerts.alert_keyboard("e", "en", status).inline_keyboard:
            assert all(":txt:" not in b.callback_data for b in row)
    for lang in LANGS:
        with pytest.raises(KeyError):
            text("zebegna.alert.show_button", lang)


def _alert_ids(bot, admins=(ADMIN, ADMIN2)):
    return {a: 1000 + i for i, (c, _, _) in enumerate(bot.sent, 1) for a in admins if c == a}


def test_alert_to_every_admin_shows_text():
    g, bot = guard(), FakeBot(admins=(ADMIN, ADMIN2), started=(ADMIN, ADMIN2))
    run(g.flag(bot, msg(5, body="you stupid girl, send nudes"), UNSURE))
    for admin in (ADMIN, ADMIN2):
        [(body, kw)] = bot.to(admin)
        assert kw["parse_mode"] == "HTML" and "send nudes" in body.replace("<b>", "").replace("</b>", "")
        assert "<b>" in body  # trigger words in bold
        assert text("types.sexual_harassment.name", "en") in body and "EN-EXPLAIN" in body
        assert len(kw["reply_markup"].inline_keyboard) == 2


def ev(key, lang="en", name="@boss", time="16:46"):
    """An event line as the alert shows it (Clock() = 16:46 Ethiopia time)."""
    return text(f"zebegna.event.{key}", lang, name=name, time=time)


@pytest.mark.parametrize("action,status,event", [
    (alerts.KEEP_REMOVED, REMOVED, "kept_removed"),
    (alerts.RESTORE, RESTORED, "restored"),
])
def test_decision_hides_text_for_every_admin(action, status, event):
    g, bot = guard(clock=Clock()), FakeBot(admins=(ADMIN, ADMIN2), started=(ADMIN, ADMIN2))
    run(g.flag(bot, msg(5), UNSURE))
    eid = g.evidence.find(GROUP, 5)
    ids = _alert_ids(bot)
    run(g.on_action(bot, boss(), action, eid, "en"))
    assert g.evidence.meta(eid).status == status
    edited = {(c, m): (b, kw) for c, m, b, kw in bot.edits}
    assert set(edited) == {(ADMIN, ids[ADMIN]), (ADMIN2, ids[ADMIN2])}
    summary = text("zebegna.summary", "en", types=text("types.sexual_harassment.name", "en"),
                   severity=text("severity.medium", "en"))
    for body, kw in edited.values():
        assert ev(event) in body and summary in body and "Test group" in body
        assert "kill" not in body and "<blockquote>" not in body and "EN-EXPLAIN" not in body
        assert kw["parse_mode"] == "HTML"
    # evidence is still kept, encrypted, for "Help the targeted woman"
    assert g.evidence.get(eid)["text"] == THREAT
    assert "QIMEMBot?start=" in run(g.on_action(bot, boss(ADMIN2, None), alerts.SUPPORT, eid, "en"))


def test_event_example_wording():
    g, bot = guard(clock=Clock()), FakeBot()
    run(g.flag(bot, msg(5), result(severity="high", confidence="low", reasons=("indirect_threat",))))
    eid = g.evidence.find(GROUP, 5)
    run(g.on_action(bot, boss(username="admin"), alerts.KEEP_REMOVED, eid, "en"))
    body = bot.edits[-1][2]
    assert "✅ Kept removed by @admin · 16:46" in body and "Threat · high" in body


def test_time_is_ethiopia_time():
    clock = Clock(t=1_800_000_000.0)  # 2027-01-15 08:00 UTC
    assert guard(clock=clock).now_hm() == "11:00"


def test_restore_and_keep_removed_hide_text():
    for action, event in ((alerts.RESTORE, "restored"), (alerts.KEEP_REMOVED, "kept_removed")):
        g, bot = guard(clock=Clock()), FakeBot(admins=(ADMIN, ADMIN2), started=(ADMIN, ADMIN2))
        run(g.flag(bot, msg(5), result()))  # serious: removed automatically
        eid = g.evidence.find(GROUP, 5)
        assert g.evidence.meta(eid).status == AUTO_REMOVED
        assert all("<b>I will kill you</b>" in b for b, _ in bot.to(ADMIN) + bot.to(ADMIN2))
        run(g.on_action(bot, boss(), action, eid, "en"))
        assert len(bot.edits) == 2
        for _, _, body, kw in bot.edits:
            assert "kill" not in body and ev(event) in body
        actions = [b.callback_data.split(":")[1] for row in kw["reply_markup"].inline_keyboard for b in row]
        assert actions == (["ban", "sup", "rep"] if event == "restored" else ["rs", "ban", "sup", "rep"])


def test_support_is_recorded_but_keeps_text():
    g, bot = guard(clock=Clock()), FakeBot(admins=(ADMIN, ADMIN2), started=(ADMIN, ADMIN2))
    run(g.flag(bot, msg(5), UNSURE))
    eid = g.evidence.find(GROUP, 5)
    run(g.on_action(bot, boss(), alerts.SUPPORT, eid, "en"))
    assert len(bot.edits) == 2 and g.evidence.meta(eid).status == AUTO_REMOVED
    for _, _, body, kw in bot.edits:
        assert ev("support") in body and "<blockquote>" in body  # text still there
        assert [b.callback_data.split(":")[1] for b in kw["reply_markup"].inline_keyboard[0]] == \
            ["rs", "kr", "ban"]


def test_refused_presses_do_not_edit():
    g, bot = guard(), FakeBot(started=(ADMIN, MEMBER), can_delete=False)
    run(g.flag(bot, msg(5), UNSURE))  # could not be removed
    eid = g.evidence.find(GROUP, 5)
    run(g.on_action(bot, user_member(), alerts.KEEP_REMOVED, eid, "en"))  # not an admin
    run(g.on_action(bot, boss(), alerts.RESTORE, eid, "en"))  # nothing to restore
    run(g.on_action(bot, boss(), alerts.KEEP_REMOVED, eid, "en"))  # still no Delete right
    assert bot.edits == [] and g.evidence.meta(eid).status == PENDING


def user_member():
    return SimpleNamespace(id=MEMBER, first_name="M", username="m")


def test_later_decision_updates_again_and_keeps_history():
    g, bot = guard(clock=Clock()), FakeBot()
    run(g.flag(bot, msg(5), UNSURE))
    eid = g.evidence.find(GROUP, 5)
    run(g.on_action(bot, boss(), alerts.KEEP_REMOVED, eid, "en"))
    run(g.on_action(bot, boss(username="other"), alerts.RESTORE, eid, "en"))
    assert len(bot.edits) == 2
    body, kw = bot.edits[-1][2], bot.edits[-1][3]
    assert ev("kept_removed") in body and ev("restored", name="@other") in body
    assert body.index(ev("kept_removed")) < body.index(ev("restored", name="@other"))
    assert [b.callback_data.split(":")[1] for b in kw["reply_markup"].inline_keyboard[0]] == ["ban"]


def test_amharic_admin_gets_amharic_event():
    g, bot = guard(clock=Clock()), FakeBot()
    run(g.flag(bot, msg(5), UNSURE))
    eid = g.evidence.find(GROUP, 5)
    g.copies[eid][0].lang = "am"  # as if the admin's Telegram were in Amharic
    run(g.on_action(bot, boss(), alerts.KEEP_REMOVED, eid, "en"))
    assert ev("kept_removed", "am") in bot.edits[-1][2]


# ---------- no time limit ----------

def test_text_not_hidden_by_time_only_by_decision():
    clock = Clock()
    g, bot = guard(clock=clock), FakeBot(admins=(ADMIN, ADMIN2), started=(ADMIN, ADMIN2))
    g.evidence.clock = clock
    run(g.flag(bot, msg(5), UNSURE))
    eid = g.evidence.find(GROUP, 5)
    assert not hasattr(g, "hide_old_texts") and not hasattr(alerts, "TEXT_HIDE_AFTER")
    for _ in range(3):  # 3 days of sweeps: nothing is edited
        clock.t += 24 * 3600
        g.sweep()
    assert bot.edits == []
    it = g._item(eid)
    assert it.body == THREAT  # still shown
    run(g.on_action(bot, boss(), alerts.KEEP_REMOVED, eid, "en"))
    assert len(bot.edits) == 2 and all("kill" not in b for _, _, b, _ in bot.edits)
    assert g._item(eid).body is None


def test_no_24h_wording_left():
    for lang in LANGS:
        assert "24" not in text("zebegna.alert.privacy", lang)
        assert "24 hours" not in text("zebegna.help", lang)
        assert "after 24" not in text("zebegna.help", lang)


def test_rename_help_the_targeted_woman():
    assert text("zebegna.alert.support_button", "en") == "💜 Help the targeted woman"
    import pathlib
    for f in ("content/en.yaml", "zebegna/main.py", "zebegna/alerts.py", "README.md", "AGENTS.md"):
        assert "Send support" not in pathlib.Path(f).read_text(), f


def test_sweep_forgets_alerts_of_expired_evidence():
    clock = Clock()
    g, bot = guard(clock=clock), FakeBot()
    g.evidence.clock = clock
    run(g.flag(bot, msg(5), UNSURE))
    clock.t += 8 * 24 * 3600
    g.sweep()
    assert g.alert_info == {} and g.copies == {}


# ---------- batches ----------

def test_batch_shows_texts_and_hides_only_the_decided_one():
    g, bot = guard(batch_wait=0.01), FakeBot(admins=(ADMIN, ADMIN2), started=(ADMIN, ADMIN2))

    async def go():
        for i in range(1, 6):
            await g.flag(bot, msg(i), UNSURE)
        await g.flag(bot, msg(6, body="you stupid girl, send nudes"), UNSURE)
        await g.flag(bot, msg(7, body="send nudes or else, stupid girl"), UNSURE)
        await asyncio.sleep(0.05)
    run(go())
    body, kw = bot.to(ADMIN)[-1]
    assert kw["parse_mode"] == "HTML" and body.count("<blockquote>") == 2
    eid6 = g.evidence.find(GROUP, 6)
    run(g.on_action(bot, boss(), alerts.KEEP_REMOVED, eid6, "en"))
    batch_edits = [e for e in bot.edits if e[2].count("@boss") and e[2].startswith(
        text("zebegna.batch.header", "en", n=2, group="Test group"))]
    assert {c for c, *_ in batch_edits} == {ADMIN, ADMIN2}
    edited = batch_edits[-1][2]
    assert "you stupid girl" not in edited and "or else" in edited  # only item 1 hidden
    assert edited.count("<blockquote>") == 1
    rows = batch_edits[-1][3]["reply_markup"].inline_keyboard
    assert [b.callback_data.split(":")[1] for b in rows[0]] == ["rs", "ban", "sup", "rep"]
    assert [b.callback_data.split(":")[1] for b in rows[1]] == ["rs", "kr", "ban", "sup", "rep"]


def test_edit_failure_is_tolerated():
    from telegram.error import BadRequest

    class Bot(FakeBot):
        async def edit_message_text(self, *a, **kw):
            raise BadRequest("Message is not modified")
    g, bot = guard(), Bot()
    run(g.flag(bot, msg(5), UNSURE))
    eid = g.evidence.find(GROUP, 5)
    reply = run(g.on_action(bot, boss(), alerts.KEEP_REMOVED, eid, "en"))
    assert reply == text("zebegna.button.kept_removed", "en", name="@boss")
    assert g.evidence.meta(eid).status == REMOVED
