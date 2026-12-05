"""Contact consent in Gasha's 🤝 Get support (Task D, part 1): through Gasha
only / Telegram username / phone call, the phone-safety question, number
validation and deletion, what consent 1 shows, the referral "contact"
field and the schema's PII rules. Fictional numbers and usernames only."""

import logging
from types import SimpleNamespace

import pytest
from pypdf import PdfReader
from io import BytesIO
from telegram import ReplyKeyboardMarkup, ReplyKeyboardRemove

from gasha import main as gm
from gasha import support
from shared import contact as sc
from shared import referral_schema
from shared.content import LANGS, text
from tests.test_gasha_flow import (CHAT, THREAT, Harness, Query, callbacks,  # noqa: F401
                                   dashboard, run)
from tests.test_m5 import _request

PHONE_LOCAL = "0911000123"
PHONE_E164 = "+251911000123"


# ---------- helpers ----------

def press_as(h, data, username=None):
    q = Query(data, h.edits)
    q.from_user = SimpleNamespace(username=username)
    run(gm.on_button(h._update(callback_query=q), h.ctx()))
    return q


def send_text(h, body, message_id=70):
    h.message(body, message_id=message_id)


def send_contact(h, phone, message_id=71):
    m = SimpleNamespace(message_id=message_id, text=None, caption=None, forward_origin=None,
                        contact=SimpleNamespace(phone_number=phone))
    run(gm.on_message(h._update(effective_message=m), h.ctx()))


def to_method(h, danger="no"):
    h.press(support.ACT_SUPPORT)
    h.press(f"sup:danger:{danger}")
    h.press("sup:need:protection")


def to_phone_step(h, safe=True):
    to_method(h)
    h.press("sup:method:phone")
    assert h.edits[-1][0] == text("support.phone_safe_q", h.store.lang_of(CHAT))
    h.press("sup:psafe:yes" if safe else "sup:psafe:no")


def finish(h, evidence="no"):
    h.press("sup:window:morning")
    h.press("sup:c1:yes")
    if h.session.checkin is not None and h.session.checkin.step == support.CONSENT_EV:
        h.press(f"sup:c2:{evidence}")


def sent_kw(h, i=-1):
    return h.bot.sent[i][2]


# ---------- shared/contact.py ----------

@pytest.mark.parametrize("raw", ["0911000123", "0911 000 123", "0911-000-123", "+251911000123",
                                 "251911000123", "+251 91 100 0123", "0711000123", "+251711000123"])
def test_valid_ethiopian_numbers(raw):
    assert sc.normalize_phone(raw) in (PHONE_E164, "+251711000123")


@pytest.mark.parametrize("raw", ["", None, "091100012", "09110001234", "0811000123", "+251811000123",
                                 "+1 202 555 0100", "hello", "0911abc123", "+2519110001234"])
def test_invalid_numbers(raw):
    assert sc.normalize_phone(raw) is None


def test_masks():
    assert sc.mask_phone(PHONE_E164) == "09••••••23"
    assert sc.mask_phone("+251711000167") == "07••••••67"
    assert sc.mask_username("@hanna_demo") == "@ha•••"
    assert sc.mask("gasha", None) == ""


def test_contains_pii():
    assert sc.contains_pii("call 0911 000 123") and sc.contains_pii("dm @demo_user_a")
    assert not sc.contains_pii("2026-12-05T11:20:00+03:00") and not sc.contains_pii("08:00-12:00")
    assert not sc.contains_pii("GSH-7K2M9QXA") and not sc.contains_pii("mail a@b.com")


# ---------- each method ----------

@pytest.mark.parametrize("lang", LANGS)
def test_method_question_offers_three_options_gasha_first(lang):
    h = Harness(lang=lang)
    h.unlock_and_forward(THREAT)
    to_method(h)
    assert h.edits[-1][0] == text("support.method_q", lang)
    assert callbacks(h.edits[-1][1]) == ["sup:method:gasha", "sup:method:username",
                                         "sup:method:phone", support.STOP]


def test_through_gasha_shares_nothing(dashboard):
    server, url, _ = dashboard
    h = Harness(dashboard=url)
    h.unlock_and_forward(THREAT)
    to_method(h)
    h.press("sup:method:gasha")
    h.press("sup:window:morning")
    consent = h.edits[-1][0]
    assert text("support.share.gasha", "en") in consent
    h.press("sup:c1:yes")
    h.press("sup:c2:no")
    (req,) = server.store.all()
    assert req["contact"] == {"method": "gasha"}
    assert req["safe_contact"]["method"] == "telegram_message"


def test_username_shared_masked_in_consent(dashboard):
    server, url, _ = dashboard
    h = Harness(dashboard=url)
    h.unlock_and_forward(THREAT)
    to_method(h)
    press_as(h, "sup:method:username", username="demo_selam_x")
    assert h.edits[-1][0] == text("support.window_q", "en")
    h.press("sup:window:evening")
    consent = h.edits[-1][0]
    assert "@de•••" in consent and "demo_selam_x" not in consent
    h.press("sup:c1:yes")
    h.press("sup:c2:no")
    (req,) = server.store.all()
    assert req["contact"] == {"method": "username", "value": "@demo_selam_x"}
    assert req["safe_contact"] == {"method": "telegram_message", "window": "17:00-20:00"}
    assert text("support.how.username", "en") in h.bot.bodies()[-1]


@pytest.mark.parametrize("lang", LANGS)
def test_no_username_said_kindly_and_other_two_offered(dashboard, lang):
    server, url, _ = dashboard
    h = Harness(dashboard=url, lang=lang)
    h.unlock_and_forward(THREAT)
    to_method(h)
    press_as(h, "sup:method:username", username=None)
    body, kb = h.edits[-1]
    assert body == text("support.no_username", lang)
    assert callbacks(kb) == ["sup:method:gasha", "sup:method:phone", support.STOP]
    h.press("sup:method:gasha")
    finish(h)
    (req,) = server.store.all()
    assert req["contact"] == {"method": "gasha"}


def test_phone_shared_with_button(dashboard):
    server, url, _ = dashboard
    h = Harness(dashboard=url)
    h.unlock_and_forward(THREAT)
    to_phone_step(h)
    assert h.edits[-1][0] == text("support.phone_chosen", "en")
    assert h.bot.bodies()[-1] == text("support.phone_q", "en")
    kb = sent_kw(h)["reply_markup"]
    assert isinstance(kb, ReplyKeyboardMarkup)
    assert kb.keyboard[0][0].request_contact is True
    assert h.session.checkin.step == support.PHONE

    send_contact(h, "251911000123", message_id=71)
    assert (CHAT, 71) in h.bot.deleted  # her message with the number is gone
    assert 71 not in h.session.message_ids
    assert h.bot.sent[-2][1] == text("support.phone_ok", "en")
    assert isinstance(h.bot.sent[-2][2]["reply_markup"], ReplyKeyboardRemove)  # keyboard removed
    assert h.bot.bodies()[-1] == text("support.window_q", "en")
    h.press("sup:window:afternoon")
    consent = h.edits[-1][0]
    assert "09••••••23" in consent and PHONE_LOCAL not in consent
    h.press("sup:c1:yes")
    h.press("sup:c2:no")
    (req,) = server.store.all()
    assert req["contact"] == {"method": "phone", "value": PHONE_E164}
    assert req["safe_contact"] == {"method": "callback", "window": "12:00-17:00"}
    assert text("support.how.phone", "en") in h.bot.bodies()[-1]


def test_phone_typed_is_validated_and_deleted(dashboard):
    server, url, _ = dashboard
    h = Harness(dashboard=url)
    h.unlock_and_forward(THREAT)
    to_phone_step(h)
    send_text(h, "0911 000 12", message_id=80)  # too short
    assert (CHAT, 80) in h.bot.deleted
    assert h.bot.bodies()[-1] == text("support.phone_invalid", "en")
    assert isinstance(sent_kw(h)["reply_markup"], ReplyKeyboardMarkup)  # keyboard stays
    assert h.session.checkin.step == support.PHONE and h.session.checkin.contact_value is None
    send_text(h, "+251 911 000 123", message_id=81)
    assert (CHAT, 81) in h.bot.deleted
    assert h.session.checkin.contact_value == PHONE_E164
    finish(h)
    (req,) = server.store.all()
    assert req["contact"]["value"] == PHONE_E164


@pytest.mark.parametrize("lang", LANGS)
def test_unsafe_phone_recommends_gasha(dashboard, lang):
    server, url, _ = dashboard
    h = Harness(dashboard=url, lang=lang)
    h.unlock_and_forward(THREAT)
    to_phone_step(h, safe=False)
    body, kb = h.edits[-1]
    assert body == text("support.phone_unsafe", lang)
    assert callbacks(kb) == ["sup:punsafe:gasha", "sup:punsafe:phone", support.STOP]
    h.press("sup:punsafe:gasha")
    assert h.edits[-1][0] == text("support.window_q", lang)
    finish(h)
    (req,) = server.store.all()
    assert req["contact"] == {"method": "gasha"}


def test_unsafe_phone_she_can_insist(dashboard):
    server, url, _ = dashboard
    h = Harness(dashboard=url)
    h.unlock_and_forward(THREAT)
    to_phone_step(h, safe=False)
    h.press("sup:punsafe:phone")
    assert h.session.checkin.step == support.PHONE
    send_text(h, PHONE_LOCAL, message_id=90)
    finish(h)
    (req,) = server.store.all()
    assert req["contact"] == {"method": "phone", "value": PHONE_E164}


def test_through_gasha_instead_from_phone_keyboard(dashboard):
    server, url, _ = dashboard
    h = Harness(dashboard=url)
    h.unlock_and_forward(THREAT)
    to_phone_step(h)
    send_text(h, text("support.phone_gasha_button", "en"), message_id=91)
    assert h.bot.sent[-2][1] == text("support.phone_gasha_instead", "en")
    assert isinstance(h.bot.sent[-2][2]["reply_markup"], ReplyKeyboardRemove)
    finish(h)
    (req,) = server.store.all()
    assert req["contact"] == {"method": "gasha"}


# ---------- nothing shared on decline ----------

def test_stop_on_phone_keyboard_sends_nothing(dashboard):
    server, url, _ = dashboard
    h = Harness(dashboard=url)
    h.unlock_and_forward(THREAT)
    to_phone_step(h)
    send_text(h, text("support.stop_button", "en"), message_id=92)
    assert h.bot.bodies()[-1] == text("support.declined", "en")
    assert isinstance(sent_kw(h)["reply_markup"], ReplyKeyboardRemove)
    assert h.session.checkin is None and server.store.all() == []


def test_inline_stop_while_phone_keyboard_shown_removes_it(dashboard):
    server, url, _ = dashboard
    h = Harness(dashboard=url)
    h.unlock_and_forward(THREAT)
    to_phone_step(h)
    h.press(support.STOP)
    assert isinstance(sent_kw(h)["reply_markup"], ReplyKeyboardRemove)
    assert h.session.checkin is None and server.store.all() == []


@pytest.mark.parametrize("stop_at", ["psafe", "punsafe", "window", "c1"])
def test_decline_after_choosing_phone_shares_nothing(dashboard, stop_at):
    server, url, _ = dashboard
    h = Harness(dashboard=url)
    h.unlock_and_forward(THREAT)
    to_method(h)
    h.press("sup:method:phone")
    if stop_at == "psafe":
        h.press(support.STOP)
    elif stop_at == "punsafe":
        h.press("sup:psafe:no")
        h.press(support.STOP)
    else:
        h.press("sup:psafe:yes")
        send_contact(h, PHONE_E164)
        if stop_at == "window":
            h.press(support.STOP)
        else:
            h.press("sup:window:morning")
            h.press("sup:c1:no")
    assert server.store.all() == [] and h.session.checkin is None
    assert h.bot.bodies()[-1] == text("support.declined", "en") or \
        h.edits[-1][0] == text("support.declined", "en")


def test_forward_during_phone_step_is_still_analysed():
    h = Harness()
    h.unlock_and_forward(THREAT)
    to_phone_step(h)
    h.message(THREAT, forwarded=True, message_id=95)
    assert (CHAT, 95) not in h.bot.deleted
    assert len(h.session.evidence) == 2 and h.session.checkin.step == support.PHONE


def test_clear_removes_phone_keyboard():
    h = Harness()
    h.unlock_and_forward(THREAT)
    to_phone_step(h)
    h.press(support.ACT_CLEAR)
    assert isinstance(sent_kw(h)["reply_markup"], ReplyKeyboardRemove)
    assert h.session is None


# ---------- never in the PDF, never in logs ----------

def _pdf_text(pdf: bytes) -> str:
    return "\n".join(p.extract_text() or "" for p in PdfReader(BytesIO(pdf)).pages)


def test_pdf_and_logs_never_contain_contact(dashboard, caplog):
    server, url, out = dashboard
    caplog.set_level(logging.DEBUG)
    h = Harness(dashboard=url)
    h.unlock_and_forward(THREAT)
    to_phone_step(h)
    send_contact(h, PHONE_E164)
    finish(h, evidence="yes")
    (req,) = server.store.all()
    pdf = server.store.get_evidence(req["ref"])
    flat = _pdf_text(pdf).replace(" ", "")
    for v in (PHONE_E164, PHONE_LOCAL, "911000123"):
        assert v not in flat
        assert v not in caplog.text and v not in out.getvalue()
    assert "09••••••23" in out.getvalue()  # the mock prints the masked form only
    # The user's own PDF too:
    h.press(support.ACT_REPORT)
    h.press(support.EV_TEXT)
    assert "911000123" not in _pdf_text(h.bot.docs[-1][1]).replace(" ", "")


# ---------- schema ----------

def test_schema_accepts_contact_forms():
    base = _request()
    assert referral_schema.validate({**base, "contact": {"method": "gasha"}}) == []
    assert referral_schema.validate({**base, "contact": {"method": "username", "value": "@demo_user_a"}}) == []
    phone = {**base, "safe_contact": {"method": "callback", "window": "10:00-12:00"},
             "contact": {"method": "phone", "value": PHONE_E164}}
    assert referral_schema.validate(phone) == []
    assert referral_schema.validate(base) == []  # contact is optional


@pytest.mark.parametrize("contact,problem", [
    ({"method": "gasha", "value": "@demo_user_a"}, "not allowed"),
    ({"method": "phone", "value": "0911000123"}, "contact.value"),  # not normalised
    ({"method": "phone", "value": "+15550100000"}, "contact.value"),
    ({"method": "username", "value": "demo user"}, "contact.value"),
    ({"method": "email", "value": "a@b.c"}, "contact.method"),
    ({"method": "phone", "value": PHONE_E164, "name": "x"}, "unknown field"),
    ({"method": "username", "value": "@demo_user_a"}, None),
])
def test_schema_contact_rules(contact, problem):
    req = {**_request(), "contact": contact}
    errors = referral_schema.validate(req)
    if problem is None:
        assert errors == []
    else:
        assert any(problem in e for e in errors), errors


def test_schema_phone_needs_callback():
    req = {**_request(), "contact": {"method": "phone", "value": PHONE_E164}}
    assert any("safe_contact.method" in e for e in referral_schema.validate(req))


@pytest.mark.parametrize("field,value", [
    ("ref", "GSH-0911000123"),
    ("need", "call 0911000123"),
    ("created_at", "0911000123"),
])
def test_schema_rejects_pii_outside_contact(field, value):
    req = {**_request(), field: value}
    assert any("no phone numbers or usernames outside contact" in e
               for e in referral_schema.validate(req))


def test_schema_rejects_pii_in_nested_fields():
    req = _request()
    req["safe_contact"] = {"method": "telegram_message", "window": "@demo_user_a"}
    assert any("safe_contact.window: no phone numbers" in e for e in referral_schema.validate(req))
    req = _request()
    req["abuse_summary"] = {"severity": "high", "+251911000123": 1}
    assert any("no phone numbers" in e for e in referral_schema.validate(req))
