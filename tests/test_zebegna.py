"""Zebegna (M4, M4b): alert decisions, auto-removal of clear serious cases
with Restore / Keep removed, admin-only buttons, /settings toggles, private
/report, encrypted evidence with expiry, one-time handoff codes, rate limiting,
nothing stored for safe messages, and run_all. Telegram is replaced by a fake
bot. Synthetic data only."""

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
from zebegna.evidence import (AUTO_REMOVED, KEPT, PENDING, REMOVED, RESTORED, EvidenceStore,
                              load_key, sha256)
from zebegna.moderation import (AlertLimiter, Cooldown, message_link, possible_concern,
                                remove_problem, should_alert, should_auto_remove)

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
# Unsure case: stays in the group, admins decide (Remove / Keep).
UNSURE = result(confidence="medium", severity="medium", types=("sexual_harassment",),
                reasons=("sexual_words",))


class FakeBot:
    id = 999

    def __init__(self, admins=(ADMIN,), started=(ADMIN,), bot_status="administrator",
                 can_delete=True, delete_error=None, send_error=None):
        self.admins, self.started = list(admins), set(started)
        self.bot_status, self.can_delete, self.delete_error = bot_status, can_delete, delete_error
        self.send_error = send_error  # raised for messages to the group
        self.sent, self.deleted, self.edits = [], [], []

    async def get_chat_administrators(self, chat_id):
        users = [SimpleNamespace(id=u, is_bot=False, language_code="en", first_name=f"A{u}")
                 for u in self.admins]
        users.append(SimpleNamespace(id=self.id, is_bot=True, language_code=None, first_name="bot"))
        return [SimpleNamespace(user=u, status="administrator") for u in users]

    async def send_message(self, chat_id, body, **kw):
        if chat_id > 0 and chat_id not in self.started:
            raise Forbidden("Forbidden: bot can't initiate conversation with a user")
        if chat_id < 0 and self.send_error:
            raise self.send_error
        self.sent.append((chat_id, body, kw))
        return SimpleNamespace(message_id=1000 + len(self.sent))

    async def get_chat_member(self, chat_id, user_id):
        if user_id == self.id:
            return SimpleNamespace(status=self.bot_status, can_delete_messages=self.can_delete)
        return SimpleNamespace(status="administrator" if user_id in self.admins else "member")

    async def delete_message(self, chat_id, message_id):
        if self.delete_error:
            raise self.delete_error
        self.deleted.append((chat_id, message_id))
        return True

    async def edit_message_text(self, body, chat_id=None, message_id=None, **kw):
        self.edits.append((chat_id, message_id, body, kw))
        return True

    def to(self, chat_id):
        return [(body, kw) for c, body, kw in self.sent if c == chat_id]


def msg(message_id=1, body=THREAT, caption=None, date=None, chat_id=GROUP, username=None,
        sender_username="sender_x", reply_to=None, sender_id=SENDER):
    return SimpleNamespace(
        chat=SimpleNamespace(id=chat_id, title="Test group", username=username, type="supergroup"),
        message_id=message_id, text=body, caption=caption,
        from_user=SimpleNamespace(id=sender_id, username=sender_username, is_bot=False),
        date=date or datetime.now(timezone.utc), reply_to_message=reply_to)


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
    assert len(kb.inline_keyboard) == 3  # decisions / sender / help
    datas = [b.callback_data for row in kb.inline_keyboard for b in row]
    assert datas == ["zb:rm:abc", "zb:keep:abc", "zb:ban:abc", "zb:warn:abc", "zb:mute:abc",
                     "zb:sup:abc", "zb:rep:abc"]
    kb = alerts.alert_keyboard("abc", "en", AUTO_REMOVED)
    assert [[b.text for b in row] for row in kb.inline_keyboard] == [
        ["↩️ Restore", "✅ Keep removed"], ["⛔ Ban", "⚠️ Warn", "🔇 Mute 24 h"],
        ["💜 Help the targeted woman", "🚩 Report guidance"]]
    datas += [b.callback_data for row in kb.inline_keyboard for b in row]
    assert datas[7:] == ["zb:rs:abc", "zb:kr:abc", "zb:ban:abc", "zb:warn:abc", "zb:mute:abc",
                         "zb:sup:abc", "zb:rep:abc"]
    kb = alerts.alert_keyboard("abc", "en", AUTO_REMOVED, banned=True)
    assert [b.text for b in kb.inline_keyboard[1]] == ["🔓 Unban"]
    assert all(len(d.encode()) <= 64 for d in datas)
    assert alerts.parse_callback("zb:rm:abc") == ("rm", "abc")
    assert alerts.parse_callback("zb:rs:abc") == ("rs", "abc")
    assert alerts.parse_callback("zb:lvl:high") == ("lvl", "high")
    assert alerts.parse_callback("zb:tog:auto") == ("tog", "auto")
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


def _actions(kw):
    """Every button's action, row after row."""
    return [b.callback_data.split(":")[1] for row in kw["reply_markup"].inline_keyboard for b in row]


def test_unsure_message_alerts_admins_and_stays():
    g, bot = guard(), FakeBot(admins=(ADMIN, ADMIN2), started=(ADMIN, ADMIN2))
    assert run(g.flag(bot, msg(message_id=5), UNSURE)) == zb.ALERTED
    assert len(g.evidence) == 1
    for admin in (ADMIN, ADMIN2):
        [(body, kw)] = bot.to(admin)
        assert "Test group" in body and "https://t.me/c/1234567890/5" in body
        assert "<b>I will kill you</b> tonight" in body  # the text, trigger words in bold
        assert kw["parse_mode"] == "HTML"
        assert _actions(kw) == ["rm", "keep", "ban", "warn", "mute", "sup", "rep"]
    assert bot.to(GROUP) == []  # nothing posted in the group
    assert bot.deleted == []  # unsure cases are never deleted automatically


# ---------- auto-remove: clear, serious cases ----------

@pytest.mark.parametrize("r,auto", [
    (result(), True),  # threat, high / medium
    (result(confidence="high", types=("blackmail",)), True),
    (result(types=("doxxing",), reasons=("phone_number",)), True),
    (result(types=("threat", "stalking_control")), True),
    (result(confidence="low", reasons=("indirect_threat",)), False),  # subtle only
    (UNSURE, False),  # medium severity
    (result(severity="medium", types=("stalking_control",)), False),  # no threat
    (MODEL_ONLY, False),
    (result(severity="high", reasons=("type_model",)), False),  # model alone, never
    (result(abusive=False, severity="none", types=()), False),
])
def test_auto_remove_decision(r, auto):
    assert should_auto_remove(r) is auto


@pytest.mark.parametrize("text_,auto", [
    (THREAT, True),
    ("send me 5000 birr or I post your photos", True),
    ("her number is 0911234567", True),
    ("you will regret this", False),  # indirect threat: confidence low in Zebegna
    ("send me a photo of you", False),
    (SAFE_TEXT, False),
])
def test_auto_remove_decision_real_engine(text_, auto):
    from engine.classify import classify
    assert should_auto_remove(classify(text_, context="zebegna")) is auto


def test_serious_message_auto_removed_privately():
    g, bot = guard(), FakeBot(admins=(ADMIN, ADMIN2), started=(ADMIN, ADMIN2))
    assert run(g.check_message(bot, msg(message_id=5))) == zb.ALERTED
    assert bot.deleted == [(GROUP, 5)]  # removed at once
    eid = g.evidence.find(GROUP, 5)
    assert g.evidence.meta(eid).status == AUTO_REMOVED and g.evidence.get(eid)["text"] == THREAT
    for admin in (ADMIN, ADMIN2):
        [(body, kw)] = bot.to(admin)
        assert text("zebegna.alert.auto_removed", "en") in body
        assert "https://t.me/c/" not in body and "<b>I will kill you</b>" in body
        assert _actions(kw) == ["rs", "kr", "ban", "warn", "mute", "sup", "rep"]
    assert bot.to(GROUP) == []  # nothing posted in the group by default


def test_auto_remove_optional_neutral_line():
    g, bot = guard(), FakeBot()
    g.removed_notes[GROUP] = True

    async def go():
        await g.flag(bot, msg(1), result())
        await g.flag(bot, msg(2), result())  # at most one line a minute
    run(go())
    [(body, kw)] = bot.to(GROUP)
    assert "A message was removed by Zebegna for admin review." in body
    assert "sender_x" not in body and THREAT not in body and "reply_to_message_id" not in kw


@pytest.mark.parametrize("bot,problem", [
    (FakeBot(can_delete=False), "no_right"),
    (FakeBot(bot_status="member", can_delete=False), "no_right"),
    (FakeBot(delete_error=BadRequest("Message can't be deleted")), "failed"),
])
def test_auto_remove_fallback_alert_only(bot, problem):
    g = guard()
    assert run(g.flag(bot, msg(4), result())) == zb.ALERTED
    assert bot.deleted == []
    eid = g.evidence.find(GROUP, 4)
    assert g.evidence.meta(eid).status == PENDING
    [(body, kw)] = bot.to(ADMIN)
    assert text(f"zebegna.alert.auto_{problem}", "en") in body
    assert "https://t.me/c/1234567890/4" in body
    assert _actions(kw) == ["rm", "keep", "ban", "warn", "mute", "sup", "rep"]  # admins can still remove by hand
    assert bot.to(GROUP) == []


def test_auto_remove_too_old_falls_back():
    g, bot = guard(), FakeBot()
    old = datetime.now(timezone.utc) - timedelta(hours=49)
    assert run(g.flag(bot, msg(4, date=old), result())) == zb.ALERTED
    assert bot.deleted == []
    assert text("zebegna.alert.auto_too_old", "en") in bot.to(ADMIN)[0][0]


def test_auto_remove_already_gone_counts_as_removed():
    g, bot = guard(), FakeBot(delete_error=BadRequest("Message to delete not found"))
    run(g.flag(bot, msg(4), result()))
    assert g.evidence.meta(g.evidence.find(GROUP, 4)).status == AUTO_REMOVED


def test_auto_remove_toggle_off_alerts_only():
    g, bot = guard(), FakeBot()
    assert g.auto_remove(GROUP) is True  # default ON
    assert g.toggle(GROUP, "auto") is False
    assert run(g.flag(bot, msg(4), result())) == zb.ALERTED
    assert bot.deleted == [] and _actions(bot.to(ADMIN)[0][1]) == ["rm", "keep", "ban", "warn", "mute", "sup", "rep"]
    assert text("zebegna.alert.auto_removed", "en") not in bot.to(ADMIN)[0][0]
    assert g.toggle(GROUP, "auto") is True
    assert g.auto_remove(-100999) is True  # per group
    with pytest.raises(ValueError):
        g.toggle(GROUP, "nope")


def _auto_removed(g, bot, **kw):
    run(g.flag(bot, msg(3, **kw), result()))
    eid = g.evidence.find(GROUP, 3)
    assert g.evidence.meta(eid).status == AUTO_REMOVED
    return eid


def test_restore_reposts_text_as_bot():
    g, bot = guard(), FakeBot()
    eid = _auto_removed(g, bot)
    reply = run(g.on_action(bot, user(ADMIN), alerts.RESTORE, eid, "en"))
    assert reply == text("zebegna.button.restored", "en", name=f"U{ADMIN}")
    [(body, kw)] = bot.to(GROUP)
    assert body.endswith("\n\n" + THREAT)
    assert "Restored by the admins — message from @sender_x:" in body
    assert text("zebegna.restored_prefix", "am", who="@sender_x") in body
    m = g.evidence.meta(eid)
    assert m.status == RESTORED and m.reviewed_by == ADMIN
    # Only once; Keep removed / Remove now just say it was restored.
    for action in (alerts.RESTORE, alerts.KEEP_REMOVED, alerts.REMOVE, alerts.KEEP):
        assert run(g.on_action(bot, user(ADMIN), action, eid, "en")) == "Already reviewed: restored."
    assert len(bot.to(GROUP)) == 1


def test_restore_without_username_and_caption():
    g, bot = guard(), FakeBot()
    eid = _auto_removed(g, bot, body=None, caption=THREAT, sender_username=None)
    reply = run(g.on_action(bot, user(ADMIN), alerts.RESTORE, eid, "en"))
    assert text("zebegna.button.restored_media", "en") in reply
    body = bot.to(GROUP)[0][0]
    assert "message from a group member:" in body and str(SENDER) not in body


def test_restore_long_text_split():
    g, bot = guard(), FakeBot()
    long = THREAT + " " + "x" * 4090
    eid = _auto_removed(g, bot, body=long)
    run(g.on_action(bot, user(ADMIN), alerts.RESTORE, eid, "en"))
    (head, _), (body, _) = bot.to(GROUP)
    assert "Restored by the admins" in head and body == long


def test_restore_failure_keeps_status():
    g, bot = guard(), FakeBot()
    eid = _auto_removed(g, bot)
    bot.send_error = BadRequest("Chat not found")
    assert run(g.on_action(bot, user(ADMIN), alerts.RESTORE, eid, "en")) == text("zebegna.button.restore_failed", "en")
    assert g.evidence.meta(eid).status == AUTO_REMOVED


def test_restore_after_manual_remove():
    g, bot = guard(), FakeBot()
    eid = _flagged(g, bot)
    run(g.on_action(bot, user(ADMIN), alerts.REMOVE, eid, "en"))
    assert run(g.on_action(bot, user(ADMIN), alerts.RESTORE, eid, "en")).startswith("↩️")
    assert g.evidence.meta(eid).status == RESTORED


def test_restore_and_keep_removed_need_a_removed_message():
    g, bot = guard(), FakeBot()
    eid = _flagged(g, bot)  # still in the group
    for action in (alerts.RESTORE, alerts.KEEP_REMOVED):
        assert run(g.on_action(bot, user(ADMIN), action, eid, "en")) == text("zebegna.button.not_removed", "en")
    assert bot.to(GROUP) == [] and g.evidence.meta(eid).status == PENDING


def test_keep_removed_marks_reviewed():
    g, bot = guard(), FakeBot()
    eid = _auto_removed(g, bot)
    reply = run(g.on_action(bot, user(ADMIN), alerts.KEEP_REMOVED, eid, "en"))
    assert reply == text("zebegna.button.kept_removed", "en", name=f"U{ADMIN}")
    m = g.evidence.meta(eid)
    assert m.status == REMOVED and m.reviewed_by == ADMIN
    assert run(g.on_action(bot, user(ADMIN), alerts.KEEP_REMOVED, eid, "en")) == "Already reviewed: removed."
    assert run(g.on_action(bot, user(ADMIN), alerts.REMOVE, eid, "en")) == "Already reviewed: removed."
    assert bot.to(GROUP) == [] and bot.deleted == [(GROUP, 3)]
    # Restore is still possible after Keep removed.
    assert run(g.on_action(bot, user(ADMIN), alerts.RESTORE, eid, "en")).startswith("↩️")


@pytest.mark.parametrize("action", [alerts.RESTORE, alerts.KEEP_REMOVED])
def test_restore_and_keep_removed_admin_only(action):
    g, bot = guard(), FakeBot(started=(ADMIN, MEMBER))
    eid = _auto_removed(g, bot)
    assert run(g.on_action(bot, user(MEMBER), action, eid, "en")) == text("zebegna.button.not_admin", "en")
    assert g.evidence.meta(eid).status == AUTO_REMOVED and bot.to(GROUP) == []


def test_auto_removed_in_batch_get_restore_buttons():
    g, bot = guard(batch_wait=0.01), FakeBot()

    async def go():
        for i in range(1, 6):
            await g.flag(bot, msg(i), UNSURE)
        assert await g.flag(bot, msg(6), result()) == zb.BATCHED  # removed, alert batched
        assert await g.flag(bot, msg(7), UNSURE) == zb.BATCHED
        assert (GROUP, 6) in bot.deleted
        await asyncio.sleep(0.3)  # batch_wait 0.01; generous for a busy CPU
    run(go())
    body, kw = bot.to(ADMIN)[-1]
    rows = kw["reply_markup"].inline_keyboard
    assert [b.callback_data.split(":")[1] for b in rows[0]] == ["rs", "kr", "ban", "warn", "mute", "sup", "rep"]
    assert [b.callback_data.split(":")[1] for b in rows[1]] == ["rm", "keep", "ban", "warn", "mute", "sup", "rep"]
    assert "removed automatically" in body.splitlines()[2]
    assert "https://t.me/c/1234567890/6" not in body and "https://t.me/c/1234567890/7" in body


def test_caption_is_checked():
    g, bot = guard(), FakeBot()
    assert run(g.check_message(bot, msg(body=None, caption=THREAT))) == zb.ALERTED
    assert g.evidence.get(g.evidence.find(GROUP, 1))["media"] is True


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
    assert len(rows) == 3 and all(len(r) == 7 for r in rows)
    assert len(g.evidence) == 8 and g.batches == {} and g.batch_tasks == {}


# ---------- buttons: admins only ----------

def _flagged(g, bot, **kw):
    """An unsure case: left in the group, Remove / Keep / Help the targeted woman."""
    run(g.flag(bot, msg(3, **kw), UNSURE))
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
    assert rec["sender"] == {"id": SENDER, "username": "sender_x", "first_name": None}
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
    assert "Auto-remove serious cases: ON\n" in out + "\n"
    out = run(g.status_text(FakeBot(bot_status="member", can_delete=False), GROUP, "en"))
    assert "Protection: Off" in out and "Delete Messages right: No" in out
    assert "I need the Delete Messages right" in out
    g.toggle(GROUP, "auto")
    assert "Auto-remove serious cases: OFF" in run(g.status_text(FakeBot(), GROUP, "en"))


# ---------- /settings ----------

@pytest.mark.parametrize("lang", LANGS)
def test_settings_view_and_toggles(lang):
    g = guard()
    body, kb = g.settings_view(GROUP, lang)
    datas = [row[0].callback_data for row in kb.inline_keyboard]
    assert datas == ["zb:lvl:all", "zb:lvl:medium", "zb:lvl:high", "zb:tog:auto", "zb:tog:note",
                     "zb:tog:mute"]
    assert kb.inline_keyboard[5][0].text.endswith(text("zebegna.off", lang))  # auto-mute OFF by default
    on, off = text("zebegna.on", lang), text("zebegna.off", lang)
    assert kb.inline_keyboard[0][0].text.startswith("• ")  # current level marked
    assert kb.inline_keyboard[3][0].text.endswith(on) and kb.inline_keyboard[4][0].text.endswith(off)
    g.toggle(GROUP, "auto")
    g.toggle(GROUP, "note")
    g.levels[GROUP] = "high"
    body, kb = g.settings_view(GROUP, lang)
    assert kb.inline_keyboard[2][0].text.startswith("• ")
    assert kb.inline_keyboard[3][0].text.endswith(off) and kb.inline_keyboard[4][0].text.endswith(on)
    assert text("zebegna.levels.high", lang) in body


class FakeQuery:
    def __init__(self, data, uid, chat_id=GROUP):
        self.data = data
        self.from_user = SimpleNamespace(id=uid, language_code="en", first_name="x")
        self.message = SimpleNamespace(chat=SimpleNamespace(id=chat_id), message_id=77)
        self.answers, self.edits = [], []

    async def answer(self, *a, **kw):
        self.answers.append((a, kw))

    async def edit_message_text(self, body, **kw):
        self.edits.append((body, kw))


def _press(g, bot, data, uid):
    q = FakeQuery(data, uid)
    update = SimpleNamespace(callback_query=q, effective_user=q.from_user)
    ctx = SimpleNamespace(application=SimpleNamespace(bot_data={zb.GUARD: g}), bot=bot)
    run(zb.on_button(update, ctx))
    return q


def test_settings_toggle_button_admin_only():
    g, bot = guard(), FakeBot(admins=(ADMIN,))
    q = _press(g, bot, "zb:tog:auto", MEMBER)
    assert g.auto_remove(GROUP) is True and q.edits == []
    assert q.answers[0][1].get("show_alert")
    q = _press(g, bot, "zb:tog:auto", ADMIN)
    assert g.auto_remove(GROUP) is False
    [(body, kw)] = q.edits
    assert "Auto-remove serious cases: OFF" in body and kw["reply_markup"]
    _press(g, bot, "zb:tog:note", ADMIN)
    assert g.removed_note(GROUP) is True
    _press(g, bot, "zb:lvl:medium", ADMIN)
    assert g.level(GROUP) == "medium"
    _press(g, bot, "zb:tog:bogus", ADMIN)
    assert g.auto_remove(GROUP) is False and g.removed_note(GROUP) is True


# ---------- private /report ----------

def _report_cmd(target, reporter_id=MEMBER, cmd_id=50):
    return msg(cmd_id, body="/report", reply_to=target, sender_id=reporter_id, sender_username="rep")


def test_report_deleted_and_confirmed_privately():
    g, bot = guard(), FakeBot(admins=(ADMIN,), started=(ADMIN, MEMBER))
    cmd = _report_cmd(msg(8, body="you are ugly"))
    key = run(g.report(bot, cmd, cmd.from_user, "en"))
    assert key == "report_sent"
    assert (GROUP, 50) in bot.deleted  # the /report command is gone at once
    assert bot.to(MEMBER) == [(text("zebegna.report_sent", "en"), {})]
    assert bot.to(GROUP) == []  # nothing in the group
    [(body, _)] = bot.to(ADMIN)
    assert text("zebegna.alert.reported", "en") in body


def test_report_serious_message_is_auto_removed():
    g, bot = guard(), FakeBot(started=(ADMIN, MEMBER))
    cmd = _report_cmd(msg(8))
    assert run(g.report(bot, cmd, cmd.from_user, "en")) == "report_sent"
    assert set(bot.deleted) == {(GROUP, 50), (GROUP, 8)}
    assert bot.to(GROUP) == []


def test_report_without_start_neutral_line_deletes_itself():
    g, bot = guard(), FakeBot(admins=(ADMIN,), started=(ADMIN,))
    g.report_ttl = 0.01
    cmd = _report_cmd(msg(8, body="you are ugly"))

    async def go():
        await g.report(bot, cmd, cmd.from_user, "en")
        [(body, kw)] = bot.to(GROUP)
        assert "Thanks, sent to the admins." in body and text("zebegna.report_thanks_group", "am") in body
        assert "rep" not in body and "sender_x" not in body and "U13" not in body
        assert "reply_to_message_id" not in kw  # not a reply: mentions no one
        line_id = 1001 + [c for c, _, _ in bot.sent].index(GROUP)
        assert (GROUP, line_id) not in bot.deleted
        await asyncio.sleep(0.05)
        assert (GROUP, line_id) in bot.deleted and g.tasks == set()
    run(go())
    assert (GROUP, 50) in bot.deleted


@pytest.mark.parametrize("target,key", [
    (None, "report_usage"),
    (msg(8, body=SAFE_TEXT), "report_safe"),
])
def test_report_other_outcomes_private(target, key):
    g, bot = guard(), FakeBot(started=(ADMIN, MEMBER))
    cmd = _report_cmd(target)
    assert run(g.report(bot, cmd, cmd.from_user, "en")) == key
    assert bot.to(MEMBER) == [(text(f"zebegna.{key}", "en"), {})]
    assert bot.to(GROUP) == [] and (GROUP, 50) in bot.deleted


def test_report_twice_already_sent():
    g, bot = guard(), FakeBot(started=(ADMIN, MEMBER))
    target = msg(8, body="you are ugly")
    run(g.report(bot, _report_cmd(target), user(MEMBER), "en"))
    assert run(g.report(bot, _report_cmd(target, cmd_id=51), user(MEMBER), "en")) == "report_already"


def test_report_command_not_deletable_still_works():
    g, bot = guard(), FakeBot(started=(ADMIN, MEMBER), can_delete=False,
                              delete_error=BadRequest("Message can't be deleted"))
    cmd = _report_cmd(msg(8, body="you are ugly"))
    assert run(g.report(bot, cmd, cmd.from_user, "en")) == "report_sent"
    assert len(bot.to(MEMBER)) == 1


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
