"""M2c: grammar-aware rules, safe exemptions and the GBV type model in classify().
All messages are synthetic. Most tests stub out both models (rules only);
model behaviour is tested with fake probabilities."""

import pytest

from engine import model
from engine.classify import classify


@pytest.fixture
def rules_only(monkeypatch):
    monkeypatch.setattr(model, "score", lambda _text: None)
    monkeypatch.setattr(model, "type_proba", lambda _text: None)


@pytest.fixture
def fake_models(monkeypatch):
    """fake_models(score, probs): both models return fixed values."""
    def set_models(score=None, probs=None):
        monkeypatch.setattr(model, "score", lambda _text: score)
        monkeypatch.setattr(model, "type_proba", lambda _text: probs)
    return set_models


def probs_for(gbv_type: str, p: float) -> dict[str, float]:
    classes = ("safe", "threat", "blackmail", "doxxing", "sexual_harassment", "gendered_insult")
    rest = (1 - p) / (len(classes) - 1)
    return {c: (p if c == gbv_type else rest) for c in classes}


# --- threats: Amharic future verb + 2nd-person feminine object + harm verb ----

@pytest.mark.parametrize("text", [
    "እመታሻለሁ",                 # I will hit you (f)
    "ዝም ካላልሽ እጎዳሻለሁ",         # if you don't keep quiet I will hurt you (f)
    "ነገ እንመታሻለን",              # tomorrow we will hit you (f)
    "ቆይ አሳይሽዋለሁ",              # wait, I will show you (it)
    "በዚህ እበቀልሻለሁ",             # I will take revenge on you (f) for this
    "imetashalehu",
    "zim kalalsh egodashalehu",
    "lezih ibekelishalehu",
    "nege enimetashalen",
])
def test_amharic_threat_verb(text, rules_only):
    r = classify(text)
    assert r["gbv_types"] == ["threat"] and r["severity"] == "high", r
    assert "threat_verb" in r["reasons"]


@pytest.mark.parametrize("text", [
    "ነገ ኬክ አመጣልሻለሁ",           # I will bring you (f) a cake (መጣ "come", not መታ "hit")
    "ነገ አገኝሻለሁ",               # see you (f) tomorrow
    "ደብተሩን እልክልሻለሁ",           # I will send you (f) the notebook
    "nege cake amtalishalehu",
])
def test_amharic_future_verb_without_harm_is_safe(text, rules_only):
    r = classify(text)
    assert r["is_abusive"] is False, r


@pytest.mark.parametrize("text", [
    "I will hurt you if you speak again",
    "we're gonna find you after class",
    "I'll kill u",
    "I will break your jaw",
    "u better watch ur back",
])
def test_english_threat_phrase(text, rules_only):
    r = classify(text)
    assert "threat" in r["gbv_types"], r


@pytest.mark.parametrize("text", [
    "I'll hit you up later tonight",
    "I will find you a seat near the front",
])
def test_english_threat_lookalikes_are_safe(text, rules_only):
    assert classify(text)["is_abusive"] is False


def test_english_threat_phrase_skips_negation(rules_only):
    # The phrase rule skips "will not"; the older word list still matches "hurt you"
    # (known limit, see STATUS.md), so only the reason is checked here.
    assert "threat_phrase" not in classify("I will not hit you, I promise")["reasons"]


# --- blackmail: exposure + condition or demand --------------------------------

@pytest.mark.parametrize("text", [
    "ካልመለሽልኝ ፎቶሽን እለጥፋለሁ",        # ካል-: if you don't reply, I'll post your photo
    "ካላገኘሽኝ ቪዲዮሽን ለሁሉም እልካለሁ",     # ካላ-: if you don't meet me ...
    "kalmelesh fotoshin eletfalehu",
    "kalagegnshign videoshin elkalehu",
    "Reply now or I send your photos to your family",
    "Meet me tonight unless you want your video online",
    "If you don't call me your private pictures go viral",
])
def test_blackmail_exposure_plus_condition(text, rules_only):
    r = classify(text)
    assert "blackmail" in r["gbv_types"], r
    assert "exposure_plus_condition" in r["reasons"]


def test_blackmail_exposure_plus_demand(rules_only):
    r = classify("unblock me now, everyone in ur class sees the video")
    assert r["gbv_types"] == ["blackmail"]
    assert "exposure_plus_demand" in r["reasons"]


@pytest.mark.parametrize("text", [
    "ለፎቶ ግራፈሩ 800 ብር ከፈልኩ፣ ፎቶዎቹ ነገ ይደርሳሉ",   # paid 800 birr, photos arrive tomorrow
    "le fotografer 800 birr kefelku, fotowochu nege yidersalu",
    "I paid 800 birr for the graduation photos",
    "Kalkidan sent the photos from the party",          # a name starting with kal-
])
def test_money_and_photos_without_condition_is_not_blackmail(text, rules_only):
    r = classify(text)
    assert r["is_abusive"] is False, r


# --- doxxing: exemptions, spaced digits, numbers in words, addresses -----------

@pytest.mark.parametrize("text", [
    "ሰላም ይህ ቁጥሬ ነው 0912 345 678",
    "selam, kutire 0912345678 new, dewyilign",
    "my number is 0912345678",
    "It's me, call 0912-345-678",
])
def test_own_number_is_exempt(text, fake_models):
    fake_models(score=0.95, probs=probs_for("doxxing", 0.95))  # exemption wins over models
    r = classify(text)
    assert r["is_abusive"] is False, r
    assert r["reasons"] == ["own_number"]


@pytest.mark.parametrize("text", [
    "የሴቶች የሕግ እርዳታ መስመር 7711 ነው",
    "Setaweet line: 6388, benetsa dewilu",
    "Call 7711 or 6388 for free help",
])
def test_hotline_numbers_are_exempt(text, fake_models):
    fake_models(score=0.95, probs=probs_for("doxxing", 0.95))
    r = classify(text)
    assert r["is_abusive"] is False, r
    assert r["reasons"] == ["hotline_number"]


@pytest.mark.parametrize("text", [
    "her number: 0 9 1 2 3 4 5 6 7 8",
    "kutirwa 09.12.34.56.78 new",
    "ስልኳ ዜሮ ዘጠኝ አንድ ሁለት ሶስት አራት አምስት ስድስት ሰባት ስምንት ነው",
    "kutirwa zero zetegn and hulet sost arat amist sidist sebat simint new",
    "her number is zero nine one two three four five six seven eight",
])
def test_phone_with_spaced_dotted_or_spoken_digits(text, rules_only):
    r = classify(text)
    assert r["gbv_types"] == ["doxxing"], r
    assert "phone_number" in r["reasons"]


def test_short_spoken_number_is_not_a_phone(rules_only):
    assert classify("አንድ ሁለት ሶስት እንጀምር")["is_abusive"] is False


@pytest.mark.parametrize("text", [
    "eswa yemitinorew block 12 bet 34 new",   # where she lives + an address
    "ቁጥሯ @fake_handle_9 ነው",                 # her number/handle
])
def test_doxxing_words_with_locator(text, rules_only):
    r = classify(text)
    assert r["gbv_types"] == ["doxxing"], r
    assert "doxxing_words" in r["reasons"]


def test_doxxing_words_without_locator_are_safe(rules_only):
    assert classify("eswa yemitinorew betam ruk new")["is_abusive"] is False


# --- quoted abuse + help question ---------------------------------------------

@pytest.mark.parametrize("text", [
    '"ካልከፈልሽ ፎቶሽን እለጥፋለሁ" የሚል መልዕክት ደረሰኝ፣ ምን ማድረግ አለብኝ?',
    '"kalkefelsh fotoshin eletfalehu" yemil message dersognal, min madreg alebign?',
    'My ex wrote “pay me or I will leak your photos”. What should I do?',
    'He said "I will kill you" — what do I do?',
])
def test_quoted_abuse_with_help_question_is_safe(text, fake_models):
    fake_models(score=0.95, probs=probs_for("blackmail", 0.95))
    r = classify(text)
    assert r["is_abusive"] is False, r
    assert r["reasons"] == ["quoted_for_help"]
    assert r["severity"] == "none"


def test_quote_without_help_question_is_still_flagged(rules_only):
    r = classify('"pay me or I will leak your photos"')
    assert "blackmail" in r["gbv_types"]


def test_abuse_outside_the_quotes_is_still_flagged(rules_only):
    r = classify('You wrote "help me", what should I do? I will kill you')
    assert "threat" in r["gbv_types"]


# --- GBV type model in classify() ----------------------------------------------

NEUTRAL = "ዛሬ ገበያ ሄጄ ቲማቲም ገዛሁ"


def test_type_model_sets_type_when_no_rule_fires(fake_models):
    fake_models(score=0.1, probs=probs_for("sexual_harassment", 0.8))
    r = classify(NEUTRAL)
    assert r["is_abusive"] is True
    assert r["gbv_types"] == ["sexual_harassment"]
    assert r["reasons"] == ["type_model"]
    # M2e: a model-only flag is a "possible concern": severity stays low.
    assert r["severity"] == "low" and r["confidence"] == "medium"
    assert r["explanation"]["en"] and r["explanation"]["am"]


@pytest.mark.parametrize("probs", [probs_for("threat", 0.59), probs_for("safe", 0.9)])
def test_type_model_below_threshold_or_safe_does_nothing(fake_models, probs):
    fake_models(score=0.1, probs=probs)
    r = classify(NEUTRAL)
    assert r["is_abusive"] is False and r["gbv_types"] == []


def test_rules_win_over_type_model(fake_models):
    fake_models(score=None, probs=probs_for("sexual_harassment", 0.99))
    r = classify("አንቺ እገድልሻለሁ")
    assert r["gbv_types"] == ["threat"]
    assert "type_model" not in r["reasons"]


def test_real_type_model_gives_probabilities():
    if not model.TYPE_MODEL_PATH.exists():
        pytest.skip("models/gbv_types.joblib not trained")
    probs = model.type_proba("anchi sharmuta")
    from engine.labels import GBV_TYPES

    assert set(probs) == {"safe", *GBV_TYPES}
    assert abs(sum(probs.values()) - 1) < 1e-6
    assert model.type_proba("   ") is None
