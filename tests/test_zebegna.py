"""Zebegna (M4): alert decisions, admin-only buttons, encrypted evidence with
expiry, one-time handoff codes, rate limiting, nothing stored for safe
messages, and run_all. Telegram is replaced by a fake bot. Synthetic data only."""

import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from telegram.error import BadRequest, Forbidden

import run_all
from shared import handoff as handoff_mod
from shared.content import LANGS, text
from shared.handoff import HandoffStore
from zebegna import alerts, main as zb
from zebegna.evidence import KEPT, PENDING, REMOVED, EvidenceStore, load_key, sha256
from zebegna.moderation import (AlertLimiter, Cooldown, message_link, possible_concern,
                                remove_problem, should_alert)

GROUP = -1001234567890
ADMIN, ADMIN2, MEMBER, SENDER = 11, 12, 13, 42
THREAT = "I will kill you tonight"
SAFE_TEXT = "hello everyone, the meeting is at 5"


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def result(confidence="medium", severity="high", types=("threat",), reasons=("threat_words",),
           abusive=True):
    return {"is_abusive": abusive, "gbv_types": list(types), "severity": severity,
            "confidence": confidence, "reasons": list(reasons),
            "explanation": {"am": "AM-EXPLAIN", "en": "EN-EXPLAIN"}, "lang": "en",
            "model_score": None}


MODEL_ONLY = result(confidence="medium", severity="low", types=("sexual_harassment",),
                    reasons=("type_model",))


class FakeBot:
    id = 999

    def __init__(self, admins=(ADMIN,), started=(ADMIN,), bot_status="administrator",
                 can_delete=True, delete_error=None):
        self.admins, self.started = list(admins), set(started)
        self.bot_status, self.can_delete, self.delete_error = bot_status, can_delete, delete_error
        self.sent, self.deleted = [], []

    async def get_chat_administrators(self, chat_id):
        users = [SimpleNamespace(id=u, is_bot=False, language_code="en", first_name=f"A{u}")
                 for u in self.admins]
        users.append(SimpleNamespace(id=self.id, is_bot=True, language_code=None, first_name="bot"))
        return [SimpleNamespace(user=u, status="administrator") for u in users]

    async def send_message(self, chat_id, body, **kw):
        if chat_id > 0 and chat_id not in self.started:
            raise Forbidden("Forbidden: bot can't initiate conversation with a user")
        self.sent.append((chat_id, body, kw))
        return SimpleNamespace(message_id=len(self.sent))

    async def get_chat_member(self, chat_id, user_id):
        if user_id == self.id:
            return SimpleNamespace(status=self.bot_status, can_delete_messages=self.can_delete)
        return SimpleNamespace(status="administrator" if user_id in self.admins else "member")

    async def delete_message(self, chat_id, message_id):
        if self.delete_error:
            raise self.delete_error
        self.deleted.append((chat_id, message_id))
        return True

    def to(self, chat_id):
        return [(body, kw) for c, body, kw in self.sent if c == chat_id]


def msg(message_id=1, body=THREAT, caption=None, date=None, chat_id=GROUP, username=None):
    return SimpleNamespace(
        chat=SimpleNamespace(id=chat_id, title="Test group", username=username, type="supergroup"),
        message_id=message_id, text=body, caption=caption,
        from_user=SimpleNamespace(id=SENDER, username="sender_x"),
        date=date or datetime.now(timezone.utc))


def user(uid):
    return SimpleNamespace(id=uid, first_name=f"U{uid}")


def guard(**kw):
    return zb.Guard(EvidenceStore(Fernet.generate_key()), HandoffStore(), **kw)


def run(coro):
    return asyncio.run(coro)


# ---------- alert decision by confidence ----------

@pytest.mark.parametrize("conf,possible", [("low", True), ("medium", False), ("high", False)])
def test_alert_decision_by_confidence(conf, possible):
    r = result(confidence=conf)
    assert should_alert(r)  # any severity / confidence alerts at level "all"
    assert possible_concern(r) is possible
    out = alerts.alert_text(r, "Test group", "https://t.me/c/1/2", "en")
    assert ("Possible concern, please review" in out) is possible
    assert f"Confidence: {conf}" in out


def test_model_only_is_possible_concern():
    assert possible_concern(MODEL_ONLY)
    assert "Possible concern, please review" in alerts.alert_text(MODEL_ONLY, "G", None, "en")


def test_alert_levels():
    low, med, high = result(severity="low"), result(severity="medium"), result(severity="high")
    assert [should_alert(r, "all") for r in (low, med, high)] == [True, True, True]
    assert [should_alert(r, "medium") for r in (low, med, high)] == [False, True, True]
    assert [should_alert(r, "high") for r in (low, med, high)] == [False, False, True]
    assert should_alert(low, "high", forced=True)  # /report
    assert not should_alert(result(abusive=False, severity="none"), "all", forced=True)


@pytest.mark.parametrize("lang", LANGS)
def test_alert_text_fields(lang):
    out = alerts.alert_text(result(), "Test group", "https://t.me/c/1234567890/7", lang)
    for part in ("Test group", text("types.threat.name", lang), text("severity.high", lang),
                 f"{lang.upper()}-EXPLAIN", "https://t.me/c/1234567890/7"):
        assert part in out
    assert text("zebegna.alert.no_link", lang) in alerts.alert_text(result(), "G", None, lang)


def test_message_link():
    assert message_link(-1001234567890, None, 7) == "https://t.me/c/1234567890/7"
    assert message_link(-1001234567890, "pubgroup", 7) == "https://t.me/pubgroup/7"
    assert message_link(-4567, None, 7) is None  # basic group


def test_keyboard_and_callbacks():
    kb = alerts.alert_keyboard("abc", "en")
    datas = [b.callback_data for b in kb.inline_keyboard[0]]
    assert datas == ["zb:rm:abc", "zb:keep:abc", "zb:sup:abc"]
    assert all(len(d.encode()) <= 64 for d in datas)
    assert alerts.parse_callback("zb:rm:abc") == ("rm", "abc")
    assert alerts.parse_callback("zb:lvl:high") == ("lvl", "high")
    for bad in ("recipe:shiro", "zb:xx:abc", "zb:rm:", None, "zb"):
        assert alerts.parse_callback(bad) is None


# ---------- group messages: alerts, nothing stored for safe ----------

def test_safe_message_stores_nothing():
    g, bot = guard(), FakeBot()
    assert run(g.check_message(bot, msg(body=SAFE_TEXT))) == zb.SAFE
    assert len(g.evidence) == 0 and bot.sent == [] and len(g.handoff) == 0
    assert run(g.check_message(bot, msg(body=None, caption=None))) == zb.SAFE
    assert len(g.evidence) == 0


def test_below_level_stores_nothing():
    g, bot = guard(), FakeBot()
    g.levels[GROUP] = "high"
    assert run(g.flag(bot, msg(), result(severity="medium", types=("sexual_harassment",)))) == zb.BELOW_LEVEL
    assert len(g.evidence) == 0 and bot.sent == []


def test_flagged_message_alerts_admins_privately():
    g, bot = guard(), FakeBot(admins=(ADMIN, ADMIN2), started=(ADMIN, ADMIN2))
    assert run(g.check_message(bot, msg(message_id=5))) == zb.ALERTED
    assert len(g.evidence) == 1
    for admin in (ADMIN, ADMIN2):
        [(body, kw)] = bot.to(admin)
        assert "Test group" in body and "https://t.me/c/1234567890/5" in body
        assert THREAT not in body  # alerts never quote the message
        assert [b.callback_data.split(":")[1] for b in kw["reply_markup"].inline_keyboard[0]] == ["rm", "keep", "sup"]
    assert bot.to(GROUP) == []  # nothing posted in the group
    assert bot.deleted == []  # never deletes automatically


def test_caption_is_checked():
    g, bot = guard(), FakeBot()
    assert run(g.check_message(bot, msg(body=None, caption=THREAT))) == zb.ALERTED


def test_admins_without_start_are_skipped():
    g, bot = guard(), FakeBot(admins=(ADMIN, ADMIN2), started=(ADMIN2,))
    assert run(g.flag(bot, msg(), result())) == zb.ALERTED
    assert len(bot.to(ADMIN2)) == 1 and bot.to(ADMIN) == []
    assert bot.to(GROUP) == []


def test_no_reachable_admin_posts_one_neutral_notice_per_hour():
    clock = Clock()
    g, bot = guard(notice=Cooldown(clock=clock)), FakeBot(started=())

    async def go():
        assert await g.flag(bot, msg(1), result()) == zb.UNREACHED
        assert await g.flag(bot, msg(2), result()) == zb.UNREACHED
        clock.t += 3600
        assert await g.flag(bot, msg(3), result()) == zb.UNREACHED
    run(go())
    notices = bot.to(GROUP)
    assert len(notices) == 2  # first, then again only after an hour
    body = notices[0][0]
    assert "@Zebegna_guardBot" in body and "flagged for admin review" in body
    assert THREAT not in body and "sender_x" not in body and str(SENDER) not in body


def test_one_alert_per_message():
    g, bot = guard(), FakeBot()

    async def go():
        assert await g.flag(bot, msg(7), result()) == zb.ALERTED
        assert await g.flag(bot, msg(7), result()) == zb.DUPLICATE
        assert await g.flag(bot, msg(7), result(), forced=True) == zb.DUPLICATE
    run(go())
    assert len(bot.to(ADMIN)) == 1 and len(g.evidence) == 1


def test_report_marks_alert():
    g, bot = guard(), FakeBot()
    g.levels[GROUP] = "high"
    assert run(g.flag(bot, msg(), result(severity="low", types=()), forced=True)) == zb.ALERTED
    [(body, _)] = bot.to(ADMIN)
    assert text("zebegna.alert.reported", "en") in body


# ---------- rate limiting ----------

def test_limiter_window():
    clock = Clock()
    lim = AlertLimiter(clock=clock)
    assert [lim.submit(GROUP) for _ in range(7)] == ["now"] * 5 + ["batch"] * 2
    assert lim.submit(-100999) == "now"  # per group
    clock.t += 60
    assert lim.submit(GROUP) == "now"


def test_more_than_five_per_minute_are_batched():
    g, bot = guard(batch_wait=0.01), FakeBot()

    async def go():
        outcomes = [await g.flag(bot, msg(i), result()) for i in range(1, 9)]
        assert outcomes == [zb.ALERTED] * 5 + [zb.BATCHED] * 3
        assert len(bot.to(ADMIN)) == 5
        await asyncio.sleep(0.05)  # batch flushes after the wait
    run(go())
    alerts_ = bot.to(ADMIN)
    assert len(alerts_) == 6  # 5 single alerts + 1 batch
    body, kw = alerts_[-1]
    assert "3 more messages" in body
    rows = kw["reply_markup"].inline_keyboard
    assert len(rows) == 3 and all(len(r) == 3 for r in rows)
    assert len(g.evidence) == 8 and g.batches == {} and g.batch_tasks == {}


# ---------- buttons: admins only ----------

def _flagged(g, bot, **kw):
    run(g.flag(bot, msg(3, **kw), result()))
    return g.evidence.find(GROUP, 3)


@pytest.mark.parametrize("action", [alerts.REMOVE, alerts.KEEP, alerts.SUPPORT])
def test_buttons_admin_only(action):
    g, bot = guard(), FakeBot(started=(ADMIN, MEMBER))
    eid = _flagged(g, bot)
    reply = run(g.on_action(bot, user(MEMBER), action, eid, "en"))
    assert reply == text("zebegna.button.not_admin", "en")
    assert bot.deleted == [] and g.evidence.meta(eid).status == PENDING and len(g.handoff) == 0


def test_buttons_admin_of_other_group_rejected():
    g, bot = guard(), FakeBot()
    eid = _flagged(g, bot)
    other = FakeBot(admins=(ADMIN2,))
    other.sent = bot.sent
    assert run(g.on_action(other, user(ADMIN), alerts.REMOVE, eid, "en")) == text("zebegna.button.not_admin", "en")


def test_remove_deletes_and_marks():
    g, bot = guard(), FakeBot()
    eid = _flagged(g, bot)
    reply = run(g.on_action(bot, user(ADMIN), alerts.REMOVE, eid, "en"))
    assert reply == text("zebegna.button.removed", "en", name=f"U{ADMIN}")
    assert bot.deleted == [(GROUP, 3)] and g.evidence.meta(eid).status == REMOVED
    again = run(g.on_action(bot, user(ADMIN), alerts.REMOVE, eid, "en"))
    assert again.startswith("Already reviewed") and bot.deleted == [(GROUP, 3)]


def test_remove_without_delete_right_explains():
    for bot in (FakeBot(can_delete=False), FakeBot(bot_status="member")):
        g = guard()
        eid = _flagged(g, bot)
        assert run(g.on_action(bot, user(ADMIN), alerts.REMOVE, eid, "en")) == text("zebegna.button.no_right", "en")
        assert bot.deleted == [] and g.evidence.meta(eid).status == PENDING


def test_remove_too_old_explains():
    g, bot = guard(), FakeBot()
    eid = _flagged(g, bot, date=datetime.now(timezone.utc) - timedelta(hours=49))
    assert run(g.on_action(bot, user(ADMIN), alerts.REMOVE, eid, "en")) == text("zebegna.button.too_old", "en")
    assert bot.deleted == []
    assert remove_problem(True, 47 * 3600) is None and remove_problem(True, 48 * 3600) == "too_old"
    assert remove_problem(False, 10) == "no_right"


def test_remove_already_gone():
    g, bot = guard(), FakeBot(delete_error=BadRequest("Message to delete not found"))
    eid = _flagged(g, bot)
    assert run(g.on_action(bot, user(ADMIN), alerts.REMOVE, eid, "en")) == text("zebegna.button.gone", "en")


def test_keep_marks_reviewed():
    g, bot = guard(), FakeBot()
    eid = _flagged(g, bot)
    assert run(g.on_action(bot, user(ADMIN), alerts.KEEP, eid, "en")) == text("zebegna.button.kept", "en", name=f"U{ADMIN}")
    m = g.evidence.meta(eid)
    assert m.status == KEPT and m.reviewed_by == ADMIN and bot.deleted == []
    assert run(g.on_action(bot, user(ADMIN), alerts.KEEP, eid, "en")) == "Already reviewed: kept."


def test_expired_alert_button():
    g, bot = guard(), FakeBot()
    assert run(g.on_action(bot, user(ADMIN), alerts.REMOVE, "nope", "en")) == text("zebegna.button.expired", "en")


def test_send_support_creates_one_time_link():
    g, bot = guard(), FakeBot()
    eid = _flagged(g, bot)
    reply = run(g.on_action(bot, user(ADMIN), alerts.SUPPORT, eid, "en"))
    code = re.search(r"https://t\.me/QIMEMBot\?start=([A-Za-z0-9_-]+)", reply).group(1)
    assert g.handoff.redeem(code) == eid
    assert g.handoff.redeem(code) is None


# ---------- evidence: encrypted, expires ----------

def test_evidence_encrypted():
    key = Fernet.generate_key()
    store = EvidenceStore(key)
    when = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)
    eid = store.add(text=THREAT, sender_id=SENDER, sender_username="sender_x", chat_id=GROUP,
                    chat_title="Test group", message_id=9, sent_at=when, result=result())
    blob = store.ciphertext(eid)
    for plain in (THREAT, "sender_x", "Test group", "threat"):
        assert plain.encode() not in blob
    rec = store.get(eid)
    assert rec["text"] == THREAT and rec["sha256"] == sha256(THREAT)
    assert rec["sender"] == {"id": SENDER, "username": "sender_x"}
    assert rec["group"] == {"id": GROUP, "title": "Test group"}
    assert rec["time"] == when.isoformat() and rec["result"]["gbv_types"] == ["threat"]
    assert Fernet(key).decrypt(blob)  # the configured key decrypts it
    with pytest.raises(Exception):
        Fernet(Fernet.generate_key()).decrypt(blob)


def test_evidence_expires_after_7_days():
    clock = Clock()
    store = EvidenceStore(clock=clock)
    eid = store.add(text="x", sender_id=1, sender_username=None, chat_id=GROUP, chat_title="G",
                    message_id=1, sent_at=None, result=result())
    clock.t += 7 * 24 * 3600 - 1
    assert store.get(eid) is not None and store.find(GROUP, 1) == eid
    clock.t += 1
    assert store.get(eid) is None and store.meta(eid) is None and store.find(GROUP, 1) is None
    assert len(store) == 0 and store.ciphertext(eid) is None


def test_load_key(caplog):
    good = Fernet.generate_key()
    assert load_key(good.decode()) == good
    with caplog.at_level(logging.WARNING, logger="zebegna"):
        for missing in (None, "", "replace-with-fernet-key", "not-a-key"):
            k = load_key(missing)
            Fernet(k)  # a valid generated key
    assert "FERNET_KEY" in caplog.text


# ---------- handoff codes ----------

def test_handoff_single_use_and_expiry():
    clock = Clock()
    h = HandoffStore(clock=clock)
    a, b = h.create("ev1"), h.create("ev1")
    assert a != b and re.fullmatch(r"[A-Za-z0-9_-]{20,64}", a)
    assert h.redeem(a) == "ev1" and h.redeem(a) is None  # single use
    assert h.redeem("unknown") is None and h.redeem("") is None and h.redeem(None) is None
    clock.t += 7 * 24 * 3600
    assert h.redeem(b) is None  # expired
    c = h.create("ev2")
    clock.t += 7 * 24 * 3600
    assert h.expire() == [c] and len(h) == 0
    assert handoff_mod.link("abc") == "https://t.me/QIMEMBot?start=abc"


# ---------- commands, content ----------

@pytest.mark.parametrize("lang", LANGS)
def test_commands_by_scope(lang):
    assert [c.command for c in zb.bot_commands("private", lang)] == ["start", "help"]
    assert [c.command for c in zb.bot_commands("group", lang)] == ["help", "status", "report"]
    assert "settings" in [c.command for c in zb.bot_commands("admin", lang)]
    for scope in zb.COMMANDS:
        assert all(0 < len(c.description) <= 256 for c in zb.bot_commands(scope, lang))


def test_status_text():
    g = guard()
    out = run(g.status_text(FakeBot(), GROUP, "en"))
    assert "Protection: On" in out and "Delete Messages right: Yes" in out and "all flagged" in out
    out = run(g.status_text(FakeBot(bot_status="member", can_delete=False), GROUP, "en"))
    assert "Protection: Off" in out and "Delete Messages right: No" in out


# ---------- run_all ----------

def test_run_all_builds_both_apps_sharing_handoff():
    h = HandoffStore()
    apps = run_all.build_apps("123:GASHA", "456:ZEBEGNA", "secret", Fernet.generate_key(), handoff=h)
    (gasha_app, g_allowed), (zb_app, z_allowed) = apps
    assert gasha_app.bot.token == "123:GASHA" and zb_app.bot.token == "456:ZEBEGNA"
    assert gasha_app.bot_data["handoff"] is h and zb_app.bot_data[zb.GUARD].handoff is h
    assert "callback_query" in g_allowed and "message" in z_allowed
    # Both use the shared builder's timeouts.
    from shared.botutil import READ_TIMEOUT
    assert zb_app.bot._request[1]._client.timeout.read == READ_TIMEOUT
    assert gasha_app.bot._request[1]._client.timeout.read == READ_TIMEOUT


def test_run_all_default_handoff_is_shared():
    apps = run_all.build_apps("1:a", "2:b", "s", None)
    assert apps[0][0].bot_data["handoff"] is apps[1][0].bot_data[zb.GUARD].handoff is handoff_mod.default_store()


class FakeApp:
    def __init__(self, name, calls):
        self.name, self.calls = name, calls
        self.running = False
        self.updater = SimpleNamespace(running=False, start_polling=self._poll, stop=self._ustop)
        self.post_init = self._post_init
        self.post_stop = None
        self.post_shutdown = self._post_shutdown

    async def initialize(self): self.calls.append((self.name, "initialize"))
    async def _post_init(self, app): self.calls.append((self.name, "post_init"))
    async def _poll(self, allowed_updates=None):
        self.updater.running = True
        self.calls.append((self.name, "start_polling"))
    async def start(self):
        self.running = True
        self.calls.append((self.name, "start"))
    async def _ustop(self):
        self.updater.running = False
        self.calls.append((self.name, "updater_stop"))
    async def stop(self):
        self.running = False
        self.calls.append((self.name, "stop"))
    async def shutdown(self): self.calls.append((self.name, "shutdown"))
    async def _post_shutdown(self, app): self.calls.append((self.name, "post_shutdown"))


def test_run_all_starts_and_stops_both_apps():
    calls = []
    apps = [(FakeApp("gasha", calls), []), (FakeApp("zebegna", calls), [])]

    async def go():
        stop = asyncio.Event()
        task = asyncio.create_task(run_all.run(apps, stop))
        await asyncio.sleep(0.01)
        assert all(a.running and a.updater.running for a, _ in apps)  # both polling in one loop
        stop.set()
        await task
    run(go())
    for name in ("gasha", "zebegna"):
        steps = [s for n, s in calls if n == name]
        assert steps == ["initialize", "post_init", "start_polling", "start",
                         "updater_stop", "stop", "shutdown", "post_shutdown"]
