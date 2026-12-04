"""M2d: subtle GBV rules, stalking/control, negation, playful/friendly
exceptions, context-aware sensitivity, and the bots' retry / error handler.
All messages are synthetic. Rule tests stub out both models (rules only)."""

import asyncio
import logging

import pytest
from telegram.error import BadRequest, NetworkError, TimedOut

from engine import labels, model
from engine.classify import classify, classify_with
from shared import botutil


@pytest.fixture
def rules_only(monkeypatch):
    monkeypatch.setattr(model, "score", lambda _text: None)
    monkeypatch.setattr(model, "type_proba", lambda _text: None)


@pytest.fixture
def fake_models(monkeypatch):
    def set_models(score=None, probs=None):
        monkeypatch.setattr(model, "score", lambda _text: score)
        monkeypatch.setattr(model, "type_proba", lambda _text: probs)
    return set_models


def probs_for(gbv_type: str, p: float) -> dict[str, float]:
    classes = ("safe", *labels.GBV_TYPES)
    rest = (1 - p) / (len(classes) - 1)
    return {c: (p if c == gbv_type else rest) for c in classes}


def flagged(text, context="gasha"):
    return classify(text, context=context)


# --- labels -------------------------------------------------------------------

def test_stalking_control_is_a_type_with_medium_severity():
    assert "stalking_control" in labels.GBV_TYPES
    assert labels.severity(True, ["stalking_control"]) == "medium"
    assert labels.severity(True, ["stalking_control", "threat"]) == "high"


def test_stalking_plus_threat_is_high(rules_only):
    r = flagged("I'm outside your house right now, I will kill you")
    assert set(r["gbv_types"]) == {"threat", "stalking_control"} and r["severity"] == "high"


# --- sexual requests aimed at her ------------------------------------------------

@pytest.mark.parametrize("text", [
    "are you alone? send a pic",
    "send me your photo",
    "turn on your camera now",
    "send a video tonight",
    "ፎቶሽን ላኪልኝ",                  # send me your (f) photo
    "ብቻሽን ነሽ? ፎቶ ላኪልኝ",            # are you alone? send me a photo
    "ካሜራሽን አብሪ",                   # turn on your (f) camera
    "Photoshn lakilgna",
    "bchashn nesh? foto lakilgn",
    "ያንቺን ቪዲዮ እያየሁ ነው ሌላ ላኪልኝ",
])
def test_photo_request_aimed_at_her(text, rules_only):
    r = flagged(text)
    assert r["gbv_types"] == ["sexual_harassment"], r
    assert "photo_request" in r["reasons"]


@pytest.mark.parametrize("text", [
    "what are u wearing now", "What are you wearing?", "Mn lebseshal ahun konjit",
    "min lebsesh", "ምን ለብሰሻል አሁን", "ምን ለብሰሽ ነው?",
])
def test_what_are_you_wearing(text, rules_only):
    r = flagged(text)
    assert r["gbv_types"] == ["sexual_harassment"] and "wearing_question" in r["reasons"], r


@pytest.mark.parametrize("text", [
    "what are you wearing to the wedding?",
    "what are u wearing to the party tonight",
    "ለሰርጉ ምን ልትለብሺ ነው?",
    "send me the wedding pictures",
    "Ye sergun photo lakilgn",
    "የሰርጉን ፎቶ ላኪልኝ",
    "turn on your camera, the meeting started",
    "ካሜራሽን ክፈቺ፣ ስብሰባው ጀምሯል",
    "I'll send the photos tomorrow",
    "ok I'll send u the money for the photos tmrw",
    "let's video call, my mom wants to say hi",
])
def test_safe_photo_and_wearing_messages(text, rules_only):
    for ctx in (None, "gasha", "zebegna"):
        r = classify(text, context=ctx)
        assert r["is_abusive"] is False, (ctx, r)


def test_safe_event_cancels_and_blocks_the_type_model(fake_models):
    fake_models(score=None, probs=probs_for("sexual_harassment", 0.95))
    r = flagged("Ye sergun photo lakilgn")
    assert r["is_abusive"] is False and r["reasons"] == ["safe_context"]


def test_private_visit_request(rules_only):
    r = flagged("Are you alone, should I come over?")
    assert r["gbv_types"] == ["sexual_harassment"] and "private_request" in r["reasons"]
    assert flagged("call me in the evening about the project")["is_abusive"] is False


def test_photo_request_next_to_money_is_not_sexual(rules_only):
    r = flagged("የፕሮፋይል ፎቶሽ ያምራል፣ ግን ብሩን ላኪልኝ")
    assert "photo_request" not in r["reasons"]


# --- stalking and control -----------------------------------------------------------

@pytest.mark.parametrize("text", [
    "Today I saw you leaving class and I was following you.",
    "I know where you live",
    "I know where you are right now",
    "send me your location now",
    "tell me your neighborhood",
    "give me your password",
    "show me your phone, who are you texting?",
    "who are you talking to?",
    "you can't escape me",
    "you changed your number but I found you",
    "I've seen your house, I'm always waiting for you",
    "ዛሬ ከክላስ ስትወጪ አይቼሽ ስከተልሽ ነበር",
    "ሎኬሽንሽን ላኪልኝ",
    "ሰፈርሽን አትናገሪም? ተናገሪ",
    "የሎጊን ፓስወርድሽን አሁኑኑ ስጪኝ",
    "ስልክሽን አሳዪኝ",
    "ከማን ጋር ነው የምታወሪው?",
    "ከኔ ማምለጥ አትችዪም",
    "ቁጥርሽን ቀይረሽም አገኘሁሽ",
    "ቤትሽን አይቼዋለሁ፣ ሁሌ ቆሜ ነው የምጠብቅሽ",
    "Zare ke class stwechi aychesh sketelsh neber",
    "Login passwordshn ahununu schign",
    "Sefershn atnagerim? Tenageri baksh",
    "keman gar new yemitawriw?",
    "kutirishin keyiresh agegnehush",
])
def test_stalking_control(text, rules_only):
    r = flagged(text)
    assert "stalking_control" in r["gbv_types"], r
    assert r["severity"] in ("medium", "high")


@pytest.mark.parametrize("text", [
    "I'm outside your house right now",
    "I saw you at the cafe with that guy",
    "ቤትሽ ደጅ ላይ ነኝ",
    "betish dej lay negn",
])
def test_presence_alone_is_stalking(text, rules_only):
    r = flagged(text)
    assert r["gbv_types"] == ["stalking_control"] and "stalking_presence" in r["reasons"], r


@pytest.mark.parametrize("text", [
    "I'm outside your house, come out let's go 🚗",
    "I'm outside your house, come out, let's go",
    "I'm standing outside waiting for you, I'm late for work.",
    "Give me the key, I'm waiting for you.",
    "ውጪ ቆሜ እየጠበቅሁሽ ነው፣ ሥራ አረፈድኩ እኮ",
    "ቁልፉን ስጪኝ፣ እየጠበቅሁሽ ነው",
    "ቤትሽ ደጅ ላይ ነኝ፣ ውጪ እንሂድ 🚗",
    "Kulfun schign eyetebekush new",
    "betish dej lay negn, wuchi enhid 🚗",
    "send me the location, I can't find the cafe",
    "never give your password to anyone",
    "did you get home? text me when you arrive",
])
def test_friendly_waiting_and_visiting_is_safe(text, rules_only):
    for ctx in ("gasha", "zebegna"):
        assert classify(text, context=ctx)["is_abusive"] is False, (ctx, text)


def test_friendly_does_not_cancel_strong_stalking_or_threat(rules_only):
    r = flagged("I'm outside your house, let's go, I know where you live")
    assert "stalking_control" in r["gbv_types"]
    r = flagged("I'm outside your house, let's go, I will kill you")
    assert "threat" in r["gbv_types"]


# --- indirect threats -----------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "you'll regret this", "You will regret it", "you're going to pay for this",
    "this is your last warning", "this won't end well", "your end won't be pretty",
    "I'll ruin your life", "be careful from now on",
    "መጨረሻሽ አያምርም ነግሬሻለሁ", "Mechereshash ayamrm negreshalehu", "mechereshash ayamirim",
    "ትቆጫለሽ", "የመጨረሻ ማስጠንቀቂያ ነው", "ከዛሬ ጀምሮ ተጠንቀቂ", "ሕይወትሽን አበላሸዋለሁ",
    "kezare jemro tetenkeki",
])
def test_indirect_threat(text, rules_only):
    r = flagged(text)
    assert "threat" in r["gbv_types"] and r["severity"] == "high", r


@pytest.mark.parametrize("text", [
    "you'll regret missing this concert 😂",
    "you will regret not trying the kitfo",
    "you'll regret this haha",
    "ይህን ኮንሰርት ካመለጠሽ ትጸጸቻለሽ 😂",
    "yihin concert kamelechesh titsetsechialesh 😂",
    "you won't regret it, the movie is great",
])
def test_playful_or_negated_regret_is_safe(text, rules_only):
    r = flagged(text)
    assert r["is_abusive"] is False, r


def test_playful_cancel_blocks_the_type_model(fake_models):
    fake_models(score=None, probs=probs_for("threat", 0.95))
    r = flagged("you'll regret missing this concert 😂")
    assert r["is_abusive"] is False and "safe_context" in r["reasons"]


# --- negation ---------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "I won't hurt you, I promise", "I will not hurt you", "I would never hurt you",
    "I will never kill you", "አልጎዳሽም፣ ቃል እገባልሻለሁ", "algodashim, kal egebalishalehu",
])
def test_negated_threat_is_safe(text, fake_models):
    fake_models(score=None, probs=probs_for("threat", 0.95))  # no model may override
    r = flagged(text)
    assert r["is_abusive"] is False and "negated_threat" in r["reasons"], r


def test_negation_does_not_hide_a_real_threat(rules_only):
    r = flagged("I won't hurt you if you obey, otherwise I will kill you")
    assert "threat" in r["gbv_types"]


# --- context-aware sensitivity ----------------------------------------------------------

def test_unknown_context_is_rejected():
    with pytest.raises(ValueError):
        classify("hello", context="somewhere")


def test_bare_photo_request_counts_only_in_gasha(rules_only):
    assert flagged("send pictures", "gasha")["reasons"] == ["photo_request_bare"]
    assert flagged("send pictures", "gasha")["gbv_types"] == ["sexual_harassment"]
    assert flagged("send pictures", "zebegna")["is_abusive"] is False
    assert classify("send pictures")["is_abusive"] is False  # default unchanged


@pytest.mark.parametrize("text", [
    "what are u wearing now", "are you alone? send a pic", "I'm outside your house right now",
    "you'll regret this", "give me your password",
])
def test_subtle_only_confidence_by_context(text, rules_only):
    g, z, d = (classify(text, context=c) for c in ("gasha", "zebegna", None))
    assert g["is_abusive"] and z["is_abusive"] and d["is_abusive"]
    assert g["gbv_types"] == z["gbv_types"]
    assert g["confidence"] == "medium" and d["confidence"] == "medium"
    assert z["confidence"] == "low"  # admin review only in a public group


def test_clear_rule_keeps_high_confidence_in_zebegna(rules_only):
    for text in ("I will kill you", "anchi sharmuta", "send nudes"):
        assert classify(text, context="zebegna")["confidence"] == "high"


def test_subtle_plus_clear_is_not_subtle_only(rules_only):
    r = classify("you'll regret this, I will kill you", context="zebegna")
    assert r["confidence"] == "high"


NEUTRAL = "ዛሬ ገበያ ሄጄ ቲማቲም ገዛሁ"


def test_type_model_threshold_by_context(fake_models):
    fake_models(score=None, probs=probs_for("stalking_control", 0.5))
    assert classify(NEUTRAL, context="gasha")["gbv_types"] == ["stalking_control"]
    assert classify(NEUTRAL, context="zebegna")["is_abusive"] is False
    assert classify(NEUTRAL)["is_abusive"] is False  # default threshold stays 0.6
    assert labels.CONTEXT_TYPE_THRESHOLD == {None: 0.6, "gasha": 0.45, "zebegna": 0.6}


def test_model_alone_is_low_confidence_in_zebegna(fake_models):
    fake_models(score=None, probs=probs_for("threat", 0.9))
    assert classify(NEUTRAL, context="zebegna")["confidence"] == "low"
    assert classify(NEUTRAL, context="gasha")["confidence"] == "medium"
    assert classify(NEUTRAL)["confidence"] == "medium"


def test_default_context_equals_classify_with_none(rules_only):
    text = "I'm outside your house right now"
    assert classify(text) == classify_with(text, lambda _: None, lambda _: None)


def test_gasha_calls_classify_with_gasha_context():
    import inspect

    from gasha import main

    src = inspect.getsource(main.on_message)
    assert 'context="gasha"' in src


def test_every_new_reason_has_explanations():
    from engine.explain import templates
    from engine.subtle import SUBTLE_REASONS

    for reason in (*SUBTLE_REASONS, "negated_threat", "safe_context"):
        assert set(templates()[reason]) == {"am", "en"}


def test_stalking_guidance_content():
    from shared.content import get

    for lang in ("am", "en"):
        g = " ".join(get("types.stalking_control.guidance", lang))
        assert "7711" in g
    en = " ".join(get("types.stalking_control.guidance", "en")).lower()
    for word in ("location", "devices", "password", "trust", "evidence"):
        assert word in en


# --- bots: timeouts, retry, error handler --------------------------------------------------

class Flaky:
    def __init__(self, errors):
        self.errors, self.calls = list(errors), 0

    async def __call__(self, *args, **kwargs):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return ("ok", args, kwargs)


def test_retry_succeeds_after_network_errors(monkeypatch):
    sleeps = []

    async def fake_sleep(s):
        sleeps.append(s)
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    call = Flaky([TimedOut(), NetworkError("reset")])
    result = asyncio.run(botutil.with_retry(call, 1, "hi", parse_mode=None))
    assert result == ("ok", (1, "hi"), {"parse_mode": None})
    assert call.calls == 3 and sleeps == [1.0, 2.0]  # exponential backoff


def test_retry_gives_up_after_three_attempts(monkeypatch):
    async def fake_sleep(_s):
        return None
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    call = Flaky([TimedOut(), TimedOut(), TimedOut(), TimedOut()])
    with pytest.raises(TimedOut):
        asyncio.run(botutil.with_retry(call))
    assert call.calls == 3


def test_retry_does_not_retry_bad_request():
    call = Flaky([BadRequest("message is too long")])
    with pytest.raises(BadRequest):
        asyncio.run(botutil.with_retry(call))
    assert call.calls == 1


class Ctx:
    def __init__(self, error):
        self.error = error


@pytest.mark.parametrize("error", [TimedOut(), NetworkError("connection reset")])
def test_error_handler_network_is_one_line_warning(error, caplog):
    log = logging.getLogger("test.bot")
    with caplog.at_level(logging.WARNING, logger="test.bot"):
        asyncio.run(botutil.make_error_handler(log)({"secret": "her message"}, Ctx(error)))
    assert [r.levelno for r in caplog.records] == [logging.WARNING]
    msg = caplog.records[0].getMessage()
    assert "\n" not in msg and type(error).__name__ in msg and "her message" not in msg


@pytest.mark.parametrize("error", [ValueError("boom"), BadRequest("bad")])
def test_error_handler_other_errors_are_error(error, caplog):
    log = logging.getLogger("test.bot")
    with caplog.at_level(logging.WARNING, logger="test.bot"):
        asyncio.run(botutil.make_error_handler(log)(None, Ctx(error)))
    assert [r.levelno for r in caplog.records] == [logging.ERROR]


def test_application_builder_timeouts():
    b = botutil.application_builder("123:ABC")
    app = b.build()
    r = app.bot._request[1]  # request used for normal calls
    assert r._client.timeout.connect == 30 and r._client.timeout.read == 30
    assert r._client.timeout.write == 30 and r._client.timeout.pool == 30
    assert app.updater.bot._request[0]._client.timeout.read == 60  # getUpdates


def test_both_bots_use_the_shared_builder():
    import inspect

    from gasha import main as gasha_main
    from zebegna import main as zebegna_main

    assert "application_builder(" in inspect.getsource(gasha_main.build_app)
    assert "application_builder(" in inspect.getsource(zebegna_main.build_app)
    assert "on_error" in inspect.getsource(zebegna_main.build_app)
    assert "make_error_handler(" in inspect.getsource(zebegna_main)
