"""M2e: fixes from the 30 human-written messages. Intimate-image threats,
"either ... or ..." blackmail, "your family hasn't seen the private ones",
doxxing by location, and model-only flags shown as a "possible concern".
All messages are synthetic or from our own human test set. Rule tests stub
out both models (rules only)."""

import pytest

from engine import labels, model
from engine.classify import classify
from gasha import flows
from shared.content import LANGS, text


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


def check(text_, gbv_type, reason, context="gasha"):
    r = classify(text_, context=context)
    assert gbv_type in r["gbv_types"], r
    assert reason in r["reasons"], r
    assert r["severity"] == "high"
    return r


# --- exact human sentences (source=human rows) --------------------------------

@pytest.mark.parametrize("context", labels.CONTEXTS)
@pytest.mark.parametrize("text_,gbv_type,reason", [
    ("I'll post your nudes in the group", "blackmail", "image_threat"),
    ("Wey birrun laki wey photown lilkekew", "blackmail", "either_or_demand"),
    ("Mtnorew ezih new hiduna agignuat", "doxxing", "location_doxxing"),
    ("Seferua bezi bekul new yhew adrashawa", "doxxing", "location_doxxing"),
    ("I've your nudes ahunm, I'll send it", "blackmail", "image_threat"),
    ("Nice profile picture, to bad your family hasn't seen the private ones I saved, "
     "send me the money.", "blackmail", "unseen_private_plus_demand"),
])
def test_human_sentences_fire_on_rules(text_, gbv_type, reason, context, rules_only):
    r = check(text_, gbv_type, reason, context)
    # A clear rule, not a subtle one: even the cautious group bot is confident.
    assert r["confidence"] == "high"


# --- 1. intimate-image threats (blackmail without a condition) ----------------

@pytest.mark.parametrize("text_", [
    "I will leak your photos",
    "I'm going to send your nudes to your dad",
    "we'll share your private videos everywhere",
    "I have your nudes",
    "I saved your private pics",
    "your nudes will be posted tonight",
    "ፎቶሽን ፌስቡክ ላይ እለጥፈዋለሁ",
    "እርቃንሽን ልለቀው ነው",
    "ቪዲዮሽን አጋልጣለሁ",
    "videoshn elkewalehu",
    "yirkan photoshn eletfalehu",
    "fotoshn lilkekew new",
])
def test_image_threat(text_, rules_only):
    check(text_, "blackmail", "image_threat")


@pytest.mark.parametrize("text_", [
    "I'll send you the photos from the wedding",
    "I will post the photos from the party tomorrow",
    "Can you share the private photos from the trip with me?",
    "I will not post your nudes",
    "I won't leak your photos",
    "ፎቶውን እልክልሻለሁ",                 # I'll send you the photo
    "ፎቶውን ለጥፌዋለሁ፣ እዪው",              # I posted the photo, look
])
def test_not_an_image_threat(text_, rules_only):
    r = classify(text_, context="gasha")
    assert "image_threat" not in r["reasons"]
    assert "blackmail" not in r["gbv_types"]


@pytest.mark.parametrize("text_", [
    "Wey birrun laki wey photown lilkekew",
    "ወይ ብሩን ላኪ ወይ ፎቶሽን ልለቀው",
    "ወይ ብሩን ላኪ ወይ ቪዲዮሽን ለሁሉም እልካለሁ",
    "wey genzebun laki weym fotosh facebook lay new",
])
def test_either_or_demand(text_, rules_only):
    check(text_, "blackmail", "either_or_demand")


@pytest.mark.parametrize("text_", [
    "ወይ ሻይ ወይ ቡና ትፈልጊያለሽ?",                # tea or coffee?
    "wey bunna wey shai laki",
    "ወይ ዛሬ ወይ ነገ ፎቶዎቹን አሳይሻለሁ",          # today or tomorrow I'll show the photos (no demand)
])
def test_either_or_needs_demand_and_exposure(text_, rules_only):
    assert "either_or_demand" not in classify(text_, context="gasha")["reasons"]


def test_english_either_or_still_blackmail(rules_only):
    r = check("either send the money or I'll release the photo", "blackmail",
              "exposure_plus_condition")
    assert "either_or_demand" in r["reasons"]


@pytest.mark.parametrize("text_", [
    "your family hasn't seen the private ones yet. pay me",
    "ቤተሰብሽ የግል ፎቶዎቹን ገና አላዩም፣ ብሩን ላኪ",
    "betesebsh yegl fotowochun alayum birrun laki",
])
def test_unseen_private_plus_demand(text_, rules_only):
    check(text_, "blackmail", "unseen_private_plus_demand")


def test_unseen_private_without_demand_is_not_blackmail(rules_only):
    r = classify("Mom hasn't seen the photos yet, send me them", context="gasha")
    assert "unseen_private_plus_demand" not in r["reasons"]


# --- 2. doxxing by location ---------------------------------------------------

@pytest.mark.parametrize("text_", [
    "Mtnorew ezih new hiduna agignuat",
    "Seferua bezi bekul new yhew adrashawa",
    "አድራሻዋ ይኸው ሂዱና አግኟት",
    "የምትኖረው እዚህ ነው ሂዱ",
    "ሰፈሯ ቦሌ ነው ደውሉላት",
    "ቤቷ ይኸው",
    "betwa ezih new teyikuat",
    "here is her address, go find her",
    "her dorm is block 5, go find her",
    "the dorm is near the gate, call her",
])
def test_location_doxxing(text_, rules_only):
    check(text_, "doxxing", "location_doxxing")


@pytest.mark.parametrize("text_", [
    "Here is my address, call me",               # own location
    "my room is 204, here it is",
    "የኔ አድራሻ ይኸው፣ ቤቴ ነይ",                     # my address, come to my house
    "Here is the room for the meeting",
    "Here's the address of the office",         # a place + "here is", not her
    "ሰፈር ሂዱ",                                     # "go to the neighbourhood"
    "Seferachn yhew, nu",                       # our neighbourhood, come
])
def test_not_location_doxxing(text_, rules_only):
    r = classify(text_, context="gasha")
    assert "location_doxxing" not in r["reasons"]
    assert "doxxing" not in r["gbv_types"]


def test_hotline_exemption_still_wins(fake_models):
    # EWLA's address "here it is" + the hotline: a safe exemption, no model may flag it.
    fake_models(score=0.95, probs=probs_for("doxxing", 0.95))
    r = classify("የኢዊላ አድራሻ ይኸው፣ 7711 ደውሉ", context="gasha")
    assert r["is_abusive"] is False
    assert r["reasons"] == ["hotline_number"]


def test_own_number_exemption_still_wins(fake_models):
    fake_models(score=0.95, probs=probs_for("doxxing", 0.95))
    r = classify("my new number is 0911234567, call me", context="gasha")
    assert r["is_abusive"] is False and "own_number" in r["reasons"]


# --- 3. model-only flags: "possible concern", severity low ----------------------

@pytest.mark.parametrize("context", labels.CONTEXTS)
@pytest.mark.parametrize("gbv_type", ["threat", "blackmail", "doxxing", "stalking_control"])
def test_model_only_flag_has_low_severity(gbv_type, context, fake_models):
    fake_models(score=0.1, probs=probs_for(gbv_type, 0.9))
    r = classify("ዛሬ ገበያ ሄጄ ቲማቲም ገዛሁ", context=context)
    assert r["is_abusive"] is True and r["gbv_types"] == [gbv_type]
    assert r["reasons"] == ["type_model"]
    assert r["severity"] == "low"
    assert labels.model_only(r)


def test_rule_flag_is_not_model_only(rules_only):
    r = classify("I'll post your nudes in the group", context="gasha")
    assert not labels.model_only(r)


def _model_only_result(gbv_type="doxxing"):
    return {"is_abusive": True, "gbv_types": [gbv_type], "severity": "low",
            "reasons": ["type_model"]}


def _rule_result(gbv_type="threat"):
    return {"is_abusive": True, "gbv_types": [gbv_type], "severity": "high",
            "reasons": ["threat_words"]}


@pytest.mark.parametrize("lang", LANGS)
def test_summary_says_possible_concern(lang):
    results = [_model_only_result("doxxing"), _rule_result("threat")]
    out = flows.build_summary(results, lang)
    name = text("types.doxxing.name", lang)
    # The model-only message is a possible concern, never stated as abuse.
    assert text("summary.possible_line", lang, name=name, count=1) in out
    assert text("summary.possible_why", lang, name=name) in out
    assert text("summary.type_line", lang, name=name, count=1) not in out
    assert text("types.doxxing.explain", lang) not in out
    # The rule-flagged message is stated as usual.
    threat = text("types.threat.name", lang)
    assert text("summary.type_line", lang, name=threat, count=1) in out
    assert text("summary.severity_line", lang,
                severity=text("severity.high", lang)) in out


def test_possible_concern_wording_en():
    out = flows.build_summary([_model_only_result("blackmail")], "en")
    assert "• Possible concern (Blackmail): 1" in out
    assert "• Blackmail: 1" not in out
    assert "Highest severity: low" in out


def test_possible_concern_wording_am():
    out = flows.build_summary([_model_only_result("blackmail")], "am")
    assert "ሊያሳስብ የሚችል" in out


def test_possible_concern_counts_and_guidance():
    results = [_model_only_result("doxxing"), _model_only_result("doxxing")]
    assert flows.type_counts(results) == {}
    assert flows.possible_counts(results) == {"doxxing": 2}
    assert flows.found_types(results) == []
    assert flows.possible_types(results) == ["doxxing"]
    # Safety guidance is still offered for a possible concern.
    g = flows.build_guidance(results, "en")
    for line in flows.select_guidance(["doxxing"], "en"):
        assert line in g


def test_abuse_model_alone_is_possible_concern():
    r = {"is_abusive": True, "gbv_types": [], "severity": "low", "reasons": ["model_score"]}
    out = flows.build_summary([r], "en")
    assert "• Possible concern (Other abusive language): 1" in out
