"""Zebegna admin actions on alerts (Task C): ⛔ Ban (confirm, announce or
silently, cancel, 🔓 Unban), 🚩 Report guidance, ⚠️ Warn with strikes,
🔇 Mute 24 h and auto-mute after 3 strikes. Telegram is replaced by a fake bot. Synthetic
data only: "Hana" and "Ex" are fictional test accounts."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from telegram.error import BadRequest

from shared.content import LANGS, text
from tests.test_language_alerts import boss, ev
from tests.test_zebegna import (ADMIN, ADMIN2, GROUP, SENDER, THREAT, UNSURE, Clock, FakeBot,
                                _press, guard, msg, result, run)
from zebegna import alerts
from zebegna import main as zb
from zebegna.evidence import AUTO_REMOVED, KEPT, PENDING, REMOVED

OWNER = 10
# The abusive message names the woman it targets (fictional): none of this may
# ever appear in the group announcement.
TARGETED = "Hana @hana_t I will kill you tonight"


class ModBot(FakeBot):
    """FakeBot that can also ban / unban and knows the group owner."""

    def __init__(self, can_restrict=True, owner=OWNER, ban_error=None, **kw):
        super().__init__(**kw)
        self.can_restrict, self.owner, self.ban_error = can_restrict, owner, ban_error
        self.banned, self.bans, self.unbans = set(), [], []
        self.mutes = []

    async def get_chat_member(self, chat_id, user_id):
        if user_id == self.id:
            return SimpleNamespace(status=self.bot_status, can_delete_messages=self.can_delete,
                                   can_restrict_members=self.can_restrict)
        if user_id == self.owner:
            return SimpleNamespace(status="creator")
        if user_id in self.admins:
            return SimpleNamespace(status="administrator")
        return SimpleNamespace(status="kicked" if user_id in self.banned else "member")

    async def ban_chat_member(self, chat_id, user_id, **kw):
        if self.ban_error:
            raise self.ban_error
        self.bans.append((chat_id, user_id))
        self.banned.add(user_id)
        return True

    async def restrict_chat_member(self, chat_id, user_id, permissions, until_date=None, **kw):
        if self.ban_error:
            raise self.ban_error
        self.mutes.append((chat_id, user_id, permissions, until_date))
        return True

    async def unban_chat_member(self, chat_id, user_id, only_if_banned=False, **kw):
        self.unbans.append((chat_id, user_id, only_if_banned))
        self.banned.discard(user_id)
        return True

    def group_posts(self):
        return [body for c, body, _ in self.sent if c == GROUP]


def setup(case=UNSURE, body=THREAT, sender_username="sender_x", first_name=None, date=None, **kw):
    """A flagged message from SENDER; returns (guard, bot, evidence id)."""
    g = guard(clock=Clock())
    bot = ModBot(admins=(ADMIN, ADMIN2), started=(ADMIN, ADMIN2), **kw)
    m = msg(5, body=body, sender_username=sender_username, date=date)
    m.from_user.first_name = first_name
    run(g.flag(bot, m, case))
    return g, bot, g.evidence.find(GROUP, 5)


def act(g, bot, action, eid, who=None):
    return run(g.on_action(bot, who or boss(), action, eid, "en"))


def actions(kb):
    return [b.callback_data.split(":")[1] for row in kb.inline_keyboard for b in row]


# ---------- the confirmation ----------

def test_ban_asks_first():
    g, bot, eid = setup()
    prompt, kb = act(g, bot, alerts.BAN, eid)
    assert prompt == "Remove @sender_x from Test group and block them from rejoining?"
    assert [[b.text for b in row] for row in kb.inline_keyboard] == [
        ["📢 Ban and announce", "🔕 Ban silently"], ["✖️ Cancel"]]
    assert actions(kb) == ["bana", "bans", "banc"]
    assert bot.bans == [] and bot.edits == [] and g.evidence.meta(eid).status == PENDING


@pytest.mark.parametrize("lang", LANGS)
def test_confirmation_in_admin_language(lang):
    g, bot, eid = setup()
    prompt, kb = run(g.on_action(bot, boss(), alerts.BAN, eid, lang))
    assert prompt == text("zebegna.ban.confirm", lang, user="@sender_x", group="Test group")
    assert kb.inline_keyboard[1][0].text == text("zebegna.ban.cancel_button", lang)


def test_cancel_changes_nothing():
    g, bot, eid = setup()
    act(g, bot, alerts.BAN, eid)
    assert act(g, bot, alerts.BAN_CANCEL, eid) == text("zebegna.ban.cancelled", "en")
    assert bot.bans == [] and bot.deleted == [] and bot.group_posts() == [] and bot.edits == []
    assert g.evidence.meta(eid).status == PENDING and g._item(eid).body == THREAT


# ---------- refusals: never silent ----------

def test_missing_ban_right_says_how_to_give_it():
    g, bot, eid = setup(can_restrict=False)
    reply = act(g, bot, alerts.BAN, eid)
    assert reply == text("zebegna.ban.no_right", "en", user="@sender_x")
    assert "Ban users" in reply and "Administrators" in reply
    # also checked again when the confirmation is pressed (the right may be gone)
    for action in (alerts.BAN_ANNOUNCE, alerts.BAN_SILENT):
        assert act(g, bot, action, eid) == reply
    assert bot.bans == [] and bot.group_posts() == [] and g.evidence.meta(eid).status == PENDING


def test_not_an_admin_at_all_is_missing_right():
    g, bot, eid = setup(bot_status="member", can_restrict=True)
    assert act(g, bot, alerts.BAN, eid) == text("zebegna.ban.no_right", "en", user="@sender_x")


def test_owner_cannot_be_banned():
    g, bot, eid = setup(owner=SENDER)
    reply = act(g, bot, alerts.BAN, eid)
    assert reply == text("zebegna.ban.is_owner", "en", user="@sender_x")
    assert act(g, bot, alerts.BAN_ANNOUNCE, eid) == reply
    assert bot.bans == [] and bot.group_posts() == []


def test_admin_cannot_be_banned():
    g, bot, eid = setup()
    bot.admins.append(SENDER)  # the sender is (now) an admin
    reply = act(g, bot, alerts.BAN, eid)
    assert reply == text("zebegna.ban.is_admin", "en", user="@sender_x")
    assert "owner" in reply and bot.bans == []


def test_telegram_refusal_is_explained():
    g, bot, eid = setup(ban_error=BadRequest("Not enough rights to restrict/unrestrict chat member"))
    assert act(g, bot, alerts.BAN_SILENT, eid) == text("zebegna.ban.no_right", "en", user="@sender_x")
    bot.ban_error = BadRequest("Can't remove chat owner")
    assert act(g, bot, alerts.BAN_SILENT, eid) == text("zebegna.ban.is_owner", "en", user="@sender_x")
    bot.ban_error = BadRequest("User is an administrator of the chat")
    assert act(g, bot, alerts.BAN_SILENT, eid) == text("zebegna.ban.is_admin", "en", user="@sender_x")
    bot.ban_error = BadRequest("something else")
    assert act(g, bot, alerts.BAN_SILENT, eid) == text("zebegna.ban.failed", "en", user="@sender_x")
    assert g.banned == set() and g.evidence.meta(eid).status == PENDING


def test_unknown_sender_cannot_be_banned():
    g = guard(clock=Clock())
    bot = ModBot()
    m = msg(5)
    m.from_user = None  # sent anonymously / as a channel
    run(g.flag(bot, m, UNSURE))
    eid = g.evidence.find(GROUP, 5)
    assert act(g, bot, alerts.BAN, eid) == text("zebegna.ban.unknown_sender", "en", user="?")


def test_non_admin_cannot_ban():
    g, bot, eid = setup()
    reply = run(g.on_action(bot, SimpleNamespace(id=SENDER, username="x", first_name="x"),
                            alerts.BAN_ANNOUNCE, eid, "en"))
    assert reply == text("zebegna.button.not_admin", "en") and bot.bans == []


# ---------- ban and announce / silently ----------

def test_ban_and_announce_message_still_in_group():
    g, bot, eid = setup()
    reply = act(g, bot, alerts.BAN_ANNOUNCE, eid)
    assert bot.bans == [(GROUP, SENDER)] and (GROUP, 5) in bot.deleted  # deleted as part of the ban
    assert reply == (text("zebegna.ban.done_announced", "en", user="@sender_x") + "\n"
                     + text("zebegna.ban.message_deleted", "en"))
    assert g.evidence.meta(eid).status == REMOVED
    [post] = bot.group_posts()
    assert post == "\n\n".join(text("zebegna.ban.announcement", lg, user="@sender_x") for lg in ("am", "en"))
    assert post.endswith("⛔ @sender_x has been removed from this group for gender-based abuse, which "
                         "breaks our rules. This group does not tolerate harassment, threats or abuse "
                         "of women. If you were affected, you can get help privately.")
    # every admin's alert: the decision recorded, the text gone, 🔓 Unban offered
    assert {c for c, *_ in bot.edits} == {ADMIN, ADMIN2}
    for _, _, body, kw in bot.edits:
        assert "⛔ Banned and announced by @boss · 16:46" in body
        assert "kill" not in body and "<blockquote>" not in body
        assert actions(kw["reply_markup"]) == ["rs", "unban", "sup", "rep"]


def test_ban_silently_after_auto_removal():
    g, bot, eid = setup(case=result())
    assert g.evidence.meta(eid).status == AUTO_REMOVED and (GROUP, 5) in bot.deleted
    reply = act(g, bot, alerts.BAN_SILENT, eid)
    assert reply == text("zebegna.ban.done_silent", "en", user="@sender_x")
    assert bot.bans == [(GROUP, SENDER)] and bot.group_posts() == []
    assert g.evidence.meta(eid).status == REMOVED
    body = bot.edits[-1][2]
    assert ev("banned_silent") in body and "kill" not in body


def test_ban_kept_message_deletes_it():
    g, bot, eid = setup()
    act(g, bot, alerts.KEEP, eid)
    assert g.evidence.meta(eid).status == KEPT
    act(g, bot, alerts.BAN_SILENT, eid)
    assert (GROUP, 5) in bot.deleted and g.evidence.meta(eid).status == REMOVED
    body = bot.edits[-1][2]
    assert body.index(ev("kept")) < body.index(ev("banned_silent"))  # full history


def test_ban_when_message_already_gone():
    g, bot, eid = setup(delete_error=BadRequest("Message to delete not found"))
    reply = act(g, bot, alerts.BAN_SILENT, eid)
    assert bot.bans == [(GROUP, SENDER)] and g.evidence.meta(eid).status == REMOVED
    assert reply.endswith(text("zebegna.ban.message_deleted", "en"))


def test_announcement_failure_is_reported_and_recorded_as_silent():
    g, bot, eid = setup(send_error=BadRequest("not enough rights to send"))
    reply = act(g, bot, alerts.BAN_ANNOUNCE, eid)
    assert reply.startswith(text("zebegna.ban.announce_failed", "en", user="@sender_x"))
    assert ev("banned_silent") in bot.edits[-1][2] and bot.bans


def test_second_ban_says_already():
    g, bot, eid = setup()
    act(g, bot, alerts.BAN_SILENT, eid)
    assert act(g, bot, alerts.BAN, eid) == text("zebegna.ban.already", "en", user="@sender_x")
    assert act(g, bot, alerts.BAN_ANNOUNCE, eid) == text("zebegna.ban.already", "en", user="@sender_x")
    assert len(bot.bans) == 1 and bot.group_posts() == []


def test_banned_outside_zebegna_says_already():
    g, bot, eid = setup()
    bot.banned.add(SENDER)  # banned by hand in Telegram
    assert act(g, bot, alerts.BAN, eid) == text("zebegna.ban.already", "en", user="@sender_x")


def test_announcement_uses_first_name_without_username():
    g, bot, eid = setup(sender_username=None, first_name="Ex")
    prompt, _ = act(g, bot, alerts.BAN, eid)
    assert prompt.startswith("Remove Ex from Test group")
    act(g, bot, alerts.BAN_ANNOUNCE, eid)
    [post] = bot.group_posts()
    assert post.endswith(text("zebegna.ban.announcement", "en", user="Ex"))


def test_announcement_never_quotes_or_points_at_her():
    g, bot, eid = setup(case=result(), body=TARGETED)
    act(g, bot, alerts.BAN_ANNOUNCE, eid)
    [post] = bot.group_posts()
    for word in ("Hana", "hana", "kill", "tonight", TARGETED):
        assert word not in post
    # the wording itself: only the sender's name is filled in
    for lang in LANGS:
        plain = text("zebegna.ban.announcement", lang, user="@X")
        assert plain.count("@") == 1 and "{" not in plain
    assert "@sender_x" in post and "you were affected" in post


def test_ban_marks_other_alerts_about_the_same_sender():
    g = guard(clock=Clock())
    bot = ModBot()
    run(g.flag(bot, msg(5), UNSURE))
    run(g.flag(bot, msg(6, body="stupid girl, send nudes"), UNSURE))
    run(g.flag(bot, msg(7, sender_id=77, sender_username="other"), UNSURE))
    e5, e6, e7 = (g.evidence.find(GROUP, i) for i in (5, 6, 7))
    act(g, bot, alerts.BAN_SILENT, e5)
    edited = {m: kw for _, m, _, kw in bot.edits}
    ids = {e: g.copies[e][0].message_id for e in (e5, e6, e7)}
    assert "unban" in actions(edited[ids[e6]]["reply_markup"])  # same sender: 🔓 Unban
    assert ids[e7] not in edited  # a different sender: untouched
    assert g._item(e6).body is not None  # not decided: its text stays


# ---------- unban ----------

def test_unban_after_mistake():
    g, bot, eid = setup()
    act(g, bot, alerts.BAN_SILENT, eid)
    reply = act(g, bot, alerts.UNBAN, eid, boss(ADMIN2, "boss2"))
    assert reply == text("zebegna.ban.unbanned", "en", user="@sender_x")
    assert bot.unbans == [(GROUP, SENDER, True)] and SENDER not in bot.banned
    _, _, body, kw = bot.edits[-1]
    assert ev("banned_silent") in body and ev("unbanned", name="@boss2") in body
    assert actions(kw["reply_markup"]) == ["rs", "ban", "warn", "mute", "sup", "rep"]  # ⛔ Ban is back
    assert "kill" not in body  # still decided: the text stays hidden
    assert g.evidence.meta(eid).status == REMOVED  # the message stays removed


def test_unban_when_not_banned():
    g, bot, eid = setup()
    assert act(g, bot, alerts.UNBAN, eid) == text("zebegna.ban.not_banned", "en", user="@sender_x")
    assert bot.unbans == [] and bot.edits == []


# ---------- the buttons in Telegram ----------

def test_confirmation_flow_through_buttons():
    g, bot, eid = setup()
    q = _press(g, bot, f"zb:ban:{eid}", ADMIN)
    [(chat, body, kw)] = [s for s in bot.sent if s[0] == ADMIN][-1:]
    assert body.startswith("Remove @sender_x") and actions(kw["reply_markup"]) == ["bana", "bans", "banc"]
    assert kw["reply_to_message_id"] == 77 and q.edits == []
    n = len(bot.sent)
    q = _press(g, bot, f"zb:banc:{eid}", ADMIN)
    assert q.edits == [(text("zebegna.ban.cancelled", "en"), {})] and len(bot.sent) == n
    q = _press(g, bot, f"zb:bana:{eid}", ADMIN)
    assert q.edits[0][0].startswith(text("zebegna.ban.done_announced", "en", user="@sender_x"))
    assert bot.bans == [(GROUP, SENDER)]


def test_callback_data_parses_and_fits():
    for action in (alerts.BAN, alerts.UNBAN, *alerts.CONFIRM):
        data = alerts.callback(action, "x" * 12)
        assert alerts.parse_callback(data) == (action, "x" * 12) and len(data.encode()) <= 64


def test_batch_rows_have_ban_and_fit_telegram_limits():
    kb = alerts.batch_keyboard([(str(i), PENDING) for i in range(alerts.BATCH_MAX)], "en")
    assert sum(len(r) for r in kb.inline_keyboard) <= 100
    assert all(len(r) <= 8 for r in kb.inline_keyboard)
    assert [b.text for b in kb.inline_keyboard[0]] == ["🗑 1", "✅ 1", "⛔ 1", "⚠️ 1", "🔇 1", "💜 1", "🚩 1"]


# =====================================================================
# 🚩 Report guidance (Part 3)
# =====================================================================

SENT_AT = datetime(2026, 12, 5, 8, 20, tzinfo=timezone.utc)  # 11:20 in Ethiopia


def guidance(case=UNSURE, body=TARGETED, status_action=None, lang="en", **kw):
    g, bot, eid = setup(case=case, body=body, date=SENT_AT, **kw)
    g.clock.t = SENT_AT.timestamp() + 60  # so the 48 h delete limit is not hit
    if status_action:
        act(g, bot, status_action, eid)
    return g, bot, eid, run(g.on_action(bot, boss(), alerts.REPORT, eid, lang))


@pytest.mark.parametrize("lang", LANGS)
def test_report_guidance_parts(lang):
    g, bot, eid, reply = guidance(lang=lang)
    for key in ("intro", "note", "steps", "summary_header"):
        assert text(f"zebegna.report.{key}", lang) in reply
    summary = text("zebegna.report.summary", lang,
                   types=text("types.sexual_harassment.name", lang),
                   severity=text("severity.medium", lang), time="2026-12-05 11:20",
                   group="Test group", user="@sender_x", user_id=SENDER)
    assert summary in reply


def test_report_steps_say_menus_vary_and_bots_cannot_report():
    _, _, _, reply = guidance()
    assert "Menus can differ between app versions" in reply
    assert "can't report accounts for you" in reply


def test_report_never_claims_reported_or_leaks():
    for case in (UNSURE, result()):
        for lang in LANGS:
            g, bot, eid, reply = guidance(case=case, lang=lang)
            low = reply.lower()
            assert "reported to telegram" not in low and "has been reported" not in low
            assert "was reported" not in low and "we reported" not in low
            for word in ("Hana", "hana_t", "kill", "tonight"):  # her, and the abusive text
                assert word not in reply
            assert bot.group_posts() == []  # nothing in the group
    # the wording itself never claims it was done
    for lang in LANGS:
        for key in ("intro", "note", "steps", "summary_header", "in_group", "help_her"):
            assert "reported by" not in text(f"zebegna.report.{key}", lang).lower()


def test_report_still_in_group_says_report_before_removing():
    for action in (None, alerts.KEEP):
        *_, reply = guidance(status_action=action)
        assert text("zebegna.report.in_group", "en") in reply
        assert "can't be reported after deletion" in reply
    for action in (alerts.REMOVE,):
        *_, reply = guidance(status_action=action)
        assert text("zebegna.report.in_group", "en") not in reply
    *_, reply = guidance(case=result())  # removed automatically
    assert text("zebegna.report.in_group", "en") not in reply


def test_report_serious_threat_adds_help_for_her():
    *_, reply = guidance(case=result(types=("threat",)))
    assert text("zebegna.report.help_her", "en") in reply
    assert "991" in reply and "7711" in reply and "💜 Help the targeted woman" in reply
    *_, reply = guidance(case=result(types=("blackmail",)))
    assert text("zebegna.report.help_her", "en") in reply
    *_, reply = guidance(case=result(types=("doxxing",)))  # high, but not threat/blackmail
    assert text("zebegna.report.help_her", "en") not in reply
    *_, reply = guidance(case=UNSURE)
    assert text("zebegna.report.help_her", "en") not in reply


def test_report_without_username_uses_first_name_and_id():
    *_, reply = guidance(sender_username=None, first_name="Ex")
    assert "Sender: Ex" in reply and f"Sender user ID: {SENDER}" in reply


def test_report_is_recorded_but_keeps_text_and_status():
    g, bot, eid, _ = guidance()
    assert g.evidence.meta(eid).status == PENDING and g._item(eid).body is not None
    _, _, body, kw = bot.edits[-1]
    assert ev("report_guide", time="11:21") in body and "<blockquote>" in body
    assert actions(kw["reply_markup"]) == ["rm", "keep", "ban", "warn", "mute", "sup", "rep"]


def test_report_admin_only():
    g, bot, eid = setup()
    reply = run(g.on_action(bot, SimpleNamespace(id=SENDER, username="x", first_name="x"),
                            alerts.REPORT, eid, "en"))
    assert reply == text("zebegna.button.not_admin", "en") and bot.edits == []


# =====================================================================
# ⚠️ Warn, strikes, 🔇 Mute 24 h, auto-mute (Part 4)
# =====================================================================

def flag_more(g, bot, *ids, sender_id=SENDER, username="sender_x", chat_id=GROUP):
    """More flagged messages (unsure) from the same sender; their evidence ids."""
    for i in ids:
        run(g.flag(bot, msg(i, chat_id=chat_id, sender_id=sender_id, sender_username=username), UNSURE))
    return [g.evidence.find(chat_id, i) for i in ids]


def warning(n, user="@sender_x", key="group"):
    return "\n\n".join(text(f"zebegna.warn.{key}", lg, user=user, n=n, max=3) for lg in ("am", "en"))


def test_warn_removes_message_and_posts_strike():
    g, bot, eid = setup(body=TARGETED)
    reply = act(g, bot, alerts.WARN, eid)
    assert (GROUP, 5) in bot.deleted and g.evidence.meta(eid).status == REMOVED
    assert reply == text("zebegna.warn.done", "en", user="@sender_x", n=1, max=3)
    [(chat, post, kw)] = [x for x in bot.sent if x[0] == GROUP]
    assert kw["parse_mode"] == "HTML" and post == warning(1)
    assert post.endswith("@sender_x, a message from you was removed for breaking this group's "
                         "rules on harassment. Strike 1 of 3.")
    for word in ("Hana", "hana_t", "kill", "tonight"):  # no quote, nothing about her
        assert word not in post
    assert g.strikes == {(GROUP, SENDER): 1}
    _, _, body, kw = bot.edits[-1]
    assert "⚠️ Warned by @boss · strike 1 of 3 · 16:46" in body
    assert "kill" not in body  # a decision: the text is gone
    assert actions(kw["reply_markup"]) == ["rs", "ban", "mute", "sup", "rep"]  # no second ⚠️


def test_warn_after_auto_removal_does_not_delete_again():
    g, bot, eid = setup(case=result())
    n = len(bot.deleted)
    act(g, bot, alerts.WARN, eid)
    assert len(bot.deleted) == n and g.strikes[(GROUP, SENDER)] == 1
    assert g.evidence.meta(eid).status == REMOVED


def test_warn_once_per_message():
    g, bot, eid = setup()
    act(g, bot, alerts.WARN, eid)
    assert act(g, bot, alerts.WARN, eid) == text("zebegna.warn.already", "en", user="@sender_x")
    assert g.strikes[(GROUP, SENDER)] == 1 and len(bot.group_posts()) == 1


def test_warn_mentions_sender_without_username():
    g, bot, eid = setup(sender_username=None, first_name="Ex <b>")
    act(g, bot, alerts.WARN, eid)
    [post] = bot.group_posts()
    assert f'<a href="tg://user?id={SENDER}">Ex &lt;b&gt;</a>, a message from you' in post
    assert "<b>" not in post


def test_warn_needs_delete_right_when_message_still_there():
    g, bot, eid = setup(can_delete=False)
    reply = act(g, bot, alerts.WARN, eid)
    assert reply == text("zebegna.button.no_right", "en")
    assert g.strikes == {} and bot.group_posts() == [] and g.evidence.meta(eid).status == PENDING


def test_warn_refused_after_restore():
    g, bot, eid = setup(case=result())
    act(g, bot, alerts.RESTORE, eid)
    n = len(bot.group_posts())
    assert act(g, bot, alerts.WARN, eid) == text("zebegna.warn.restored", "en")
    assert g.strikes == {} and len(bot.group_posts()) == n
    assert "warn" not in actions(bot.edits[-1][3]["reply_markup"])


def test_warn_post_failure_still_counts():
    g, bot, eid = setup()
    bot.send_error = BadRequest("not enough rights to send text messages")
    assert act(g, bot, alerts.WARN, eid) == text("zebegna.warn.post_failed", "en",
                                                 user="@sender_x", n=1, max=3)
    assert g.strikes[(GROUP, SENDER)] == 1


def test_strikes_per_group_and_user():
    g, bot, eid = setup()
    e6, = flag_more(g, bot, 6)
    e7, = flag_more(g, bot, 7, sender_id=77, username="other")
    e8, = flag_more(g, bot, 8, chat_id=GROUP - 1)
    for e in (eid, e6, e7, e8):
        act(g, bot, alerts.WARN, e)
    assert g.strikes == {(GROUP, SENDER): 2, (GROUP, 77): 1, (GROUP - 1, SENDER): 1}
    assert bot.group_posts()[1] == warning(2)


def test_three_strikes_auto_mute_off_by_default():
    g, bot, eid = setup()
    ids = [eid, *flag_more(g, bot, 6, 7, 8)]
    assert g.auto_mute(GROUP) is False
    replies = [act(g, bot, alerts.WARN, e) for e in ids]
    assert bot.mutes == [] and g.muted == {}
    assert replies[2] == text("zebegna.warn.done", "en", user="@sender_x", n=3, max=3)
    posts = [b for c, b, _ in bot.sent if c == GROUP]
    assert posts[2] == warning(3) and posts[3] == warning(4, key="group_over")
    assert "Strike 4 (the limit is 3)" in posts[3]


def test_three_strikes_auto_mute_on():
    g, bot, eid = setup()
    ids = [eid, *flag_more(g, bot, 6, 7)]
    assert g.toggle(GROUP, "mute") is True
    act(g, bot, alerts.WARN, ids[0])
    act(g, bot, alerts.WARN, ids[1])
    assert bot.mutes == []
    reply = act(g, bot, alerts.WARN, ids[2])
    [(chat, uid, perms, until)] = bot.mutes
    assert (chat, uid) == (GROUP, SENDER) and not perms.can_send_messages
    assert until.timestamp() == g.clock() + 24 * 3600
    assert reply.endswith(text("zebegna.warn.auto_muted", "en", user="@sender_x", max=3))
    body = bot.edits[-1][2]
    assert "🔇 Muted for 24 h automatically after 3 strikes · 16:46" in body
    assert bot.group_posts()[-1] == warning(3)  # the mute itself posts nothing


def test_auto_mute_without_right_is_explained():
    g, bot, eid = setup(can_restrict=False)
    ids = [eid, *flag_more(g, bot, 6, 7)]
    g.toggle(GROUP, "mute")
    reply = [act(g, bot, alerts.WARN, e) for e in ids][-1]
    assert text("zebegna.warn.auto_mute_failed", "en", user="@sender_x", max=3) in reply
    assert reply.endswith(text("zebegna.mute.no_right", "en", user="@sender_x"))
    assert bot.mutes == []


def test_mute_24h():
    g, bot, eid = setup()
    reply = act(g, bot, alerts.MUTE, eid)
    [(chat, uid, perms, until)] = bot.mutes
    assert (chat, uid) == (GROUP, SENDER)
    assert not any(v for v in perms.to_dict().values())  # no permissions at all
    assert until.timestamp() == g.clock() + 24 * 3600
    assert reply == text("zebegna.mute.done", "en", user="@sender_x", until="16:46")
    assert bot.group_posts() == []  # nothing in the group
    _, _, body, kw = bot.edits[-1]
    assert ev("muted") in body and "<blockquote>" in body  # not a decision: text stays
    assert g.evidence.meta(eid).status == PENDING
    assert act(g, bot, alerts.MUTE, eid) == text("zebegna.mute.already", "en", user="@sender_x",
                                                 until="16:46")
    assert len(bot.mutes) == 1
    g.clock.t += 24 * 3600 + 1  # expired: can mute again
    act(g, bot, alerts.MUTE, eid)
    assert len(bot.mutes) == 2


def test_mute_missing_right_says_how_to_give_it():
    g, bot, eid = setup(can_restrict=False)
    reply = act(g, bot, alerts.MUTE, eid)
    assert reply == text("zebegna.mute.no_right", "en", user="@sender_x")
    assert "Ban users" in reply and bot.mutes == []


def test_mute_owner_or_admin_refused_kindly():
    g, bot, eid = setup(owner=SENDER)
    assert act(g, bot, alerts.MUTE, eid) == text("zebegna.mute.is_owner", "en", user="@sender_x")
    g, bot, eid = setup()
    bot.admins.append(SENDER)
    assert act(g, bot, alerts.MUTE, eid) == text("zebegna.mute.is_admin", "en", user="@sender_x")
    assert bot.mutes == []


def test_mute_banned_sender_says_already_banned():
    g, bot, eid = setup()
    act(g, bot, alerts.BAN_SILENT, eid)
    assert act(g, bot, alerts.MUTE, eid) == text("zebegna.ban.already", "en", user="@sender_x")


def test_warn_and_mute_admin_only():
    g, bot, eid = setup()
    for action in (alerts.WARN, alerts.MUTE):
        reply = run(g.on_action(bot, SimpleNamespace(id=SENDER, username="x", first_name="x"),
                                action, eid, "en"))
        assert reply == text("zebegna.button.not_admin", "en")
    assert g.strikes == {} and bot.mutes == []


@pytest.mark.parametrize("lang", LANGS)
def test_auto_mute_toggle_in_settings(lang):
    g, bot, _ = setup()
    body, kb = g.settings_view(GROUP, lang)
    off = text("zebegna.off", lang)
    assert text("zebegna.settings_prompt", lang, level=text("zebegna.levels.all", lang),
                auto=text("zebegna.on", lang), note=off, mute=off) == body
    q = _press(g, bot, "zb:tog:mute", ADMIN)
    assert g.auto_mute(GROUP) is True and q.edits
    q = _press(g, bot, "zb:tog:mute", SENDER)  # not an admin
    assert g.auto_mute(GROUP) is True and q.answers[0][1].get("show_alert")
