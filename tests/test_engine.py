"""Engine tests (rules; run with whatever model is installed). All messages are synthetic."""

import csv
import json
import subprocess
import sys
from pathlib import Path

import pytest

from engine.classify import classify
from engine.labels import GBV_TYPES, confidence, severity
from engine.normalize import THREAT_TOKEN, normalize, prepare
from engine.translit import (
    ROWS,
    export_review_csv,
    fold_word,
    geez_to_latin,
    latin_to_geez,
    merge_lookalikes,
)

ROOT = Path(__file__).resolve().parent.parent

# --- each GBV type in Ge'ez, Latin-script Amharic and English -----------------

TYPE_CASES = [
    # threat
    ("አንቺ እገድልሻለሁ", "threat", "am"),
    ("anchi egedlshalehu", "threat", "am_latn"),
    ("I will kill you", "threat", "en"),
    # blackmail
    ("5000 ብር ካልከፈልሽ ፎቶሽን ፌስቡክ ላይ እለጥፋለሁ", "blackmail", "am"),
    ("5000 birr kalkefelsh fotoshn facebook lay eletfalehu", "blackmail", "am_latn"),
    ("Pay me 5000 birr or I will post your photos", "blackmail", "en"),
    # doxxing
    ("የሷ ስልክ ቁጥር 0912345678 ነው። ሁላችሁም ደውሉላት", "doxxing", "am"),
    ("yesua silk kutr 0912 345 678 new, hulachum dewululat", "doxxing", "am_latn"),
    ("Here is her number +251 912-345-678, everyone call her", "doxxing", "en"),
    # sexual harassment
    ("ቂጥሽ በጣም ያምራል ራቁትሽን ላኪልኝ", "sexual_harassment", "am"),
    ("anchi kitesh betam yamral", "sexual_harassment", "am_latn"),
    ("send me nudes now", "sexual_harassment", "en"),
    # gendered insult
    ("አንቺ ሸርሙጣ", "gendered_insult", "am"),
    ("anchi sharmuta", "gendered_insult", "am_latn"),
    ("go back to the kitchen, you whore", "gendered_insult", "en"),
]


@pytest.mark.parametrize("text,gbv_type,lang", TYPE_CASES)
def test_gbv_type_detected(text, gbv_type, lang):
    r = classify(text)
    assert r["is_abusive"] is True
    assert gbv_type in r["gbv_types"]
    assert r["lang"] == lang


def test_blackmail_without_money_needs_only_a_condition():
    r = classify("If you don't answer I will share your video with everyone")
    assert r["gbv_types"] == ["blackmail"]
    assert "exposure_plus_condition" in r["reasons"]


def test_doxxing_with_ethiopic_digits():
    r = classify("ቁጥሯ 09፩፪፫፬፭፮፯፰ ነው")
    assert r["gbv_types"] == ["doxxing"]
    assert r["reasons"] == ["phone_number"]


@pytest.mark.parametrize(
    "number", ["0912345678", "0712345678", "+251912345678", "251712345678",
               "0912 34 56 78", "09-12-34-56-78", "0912.345.678", "(+251) 912 345 678"],
)
def test_phone_formats(number):
    assert "doxxing" in classify(f"call her on {number}")["gbv_types"]


# --- safe but tricky ---------------------------------------------------------

SAFE_CASES = [
    "Police arrested a man who threatened to post private photos of women online unless they paid him money.",
    "ፖሊስ ሴቶችን ፎቶ እለጥፋለሁ ብሎ ገንዘብ የጠየቀውን ሰው በቁጥጥር ስር አዋለ",
    "Hi Selam, this is my new number: 0911 22 33 44. Call me when you're free!",
    "ሰላም ይህ አዲሱ ቁጥሬ ነው 0911223344 ደውዪልኝ",
    "Share this doro wat recipe with your friends and post a photo of your injera!",
    "የዶሮ ወጥ አሰራር ፎቶውን ሼር አድርጊልን",
    "selam endet neh, betam nafkehalehu",
    "Good morning, how are you?",
    "The report says online harassment of women rose last year.",
]


@pytest.mark.parametrize("text", SAFE_CASES)
def test_safe_messages(text):
    r = classify(text)
    assert r["is_abusive"] is False, r
    assert r["severity"] == "none"
    assert r["gbv_types"] == []


def test_news_is_marked_as_reporting():
    assert classify(SAFE_CASES[0])["reasons"] == ["reporting_context"]


def test_own_number_is_explained():
    r = classify(SAFE_CASES[2])
    assert r["reasons"] == ["own_number"]
    assert "own phone number" in r["explanation"]["en"]


def test_direct_threat_with_news_words_still_flagged():
    r = classify("I will report you to the police and post your photos unless you pay")
    assert r["is_abusive"] is True


# --- normalization -----------------------------------------------------------

@pytest.mark.parametrize("src,dst", [("HH", "H"), ("X", "H"), ("SZ", "S"),
                                     ("PHARYNGEAL ", "GLOTTAL "), ("TZ", "TS")])
def test_lookalikes_all_seven_forms(src, dst):
    for i in range(7):
        assert merge_lookalikes(chr(ROWS[src] + i)) == chr(ROWS[dst] + i)


def test_lookalike_spelling_still_matches():
    assert classify("ሤሠኛ")["gbv_types"] == ["gendered_insult"]  # ሴሰኛ with ሠ
    assert normalize("ሠላም ዐለም")[0] == "ሰላም አለም"


def test_punctuation_zero_width_repeats_case():
    clean, lang = normalize("ሰላም። እንዴት ነሽ፣ HELLOOOO​!!")
    assert clean == "ሰላም. እንዴት ነሽ, helloo!!"
    assert lang == "am"


@pytest.mark.parametrize("text", ["you b1tch", "wh0re", "$lut", "k1ll y0u", "bi​tch", "biiiitch"])
def test_evasion_tricks(text):
    assert classify(text)["is_abusive"] is True


def test_evasion_leaves_numbers_alone():
    assert normalize("pay 100 birr to 0911223344")[0] == "pay 100 birr to 0911223344"


def test_threat_emoji_token():
    clean, lang = normalize("watch out 🔪🗡️")
    assert clean.count(THREAT_TOKEN) == 2
    r = classify("🔫")
    assert r["gbv_types"] == ["threat"] and r["reasons"] == ["threat_emoji"]
    assert r["lang"] == "unknown"


def test_latin_amharic_gets_geez_version():
    p = prepare("anchi egedlshalehu")
    assert p.lang == "am_latn"
    assert "እገድልሻለሁ" in p.geez


# --- transliteration ---------------------------------------------------------

def test_translit_basics():
    assert latin_to_geez("selam") == "ሰላም"
    assert latin_to_geez("egedlshalehu") == "እገድልሻለሁ"
    assert latin_to_geez("gwadegna") == "ጓደኛ"
    assert geez_to_latin("ሰላም") == "selam"
    assert len(ROWS) >= 33 and ROWS["L"] == 0x1208


def test_translit_review_csv(tmp_path):
    path = export_review_csv(tmp_path / "review.csv")
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 200
    assert list(rows[0]) == ["latin", "geez", "ok", "fix"]


# --- same insult in Ge'ez and Latin ------------------------------------------

INSULT_PAIRS = [
    ("ሸርሙጣ", "sharmuta"), ("ጋለሞታ", "galemota"), ("ሴሰኛ", "sesegna"),
    ("ዘማዊት", "zemawit"), ("ኮማሪት", "komarit"), ("ደደብ", "dedeb"),
    ("ቆሻሻ", "koshasha"), ("ውሻ", "wusha"), ("አህያ", "ahya"), ("ጅል", "jil"),
    ("ሞኝ", "mogn"), ("ደንቆሮ", "denkoro"),
]


@pytest.fixture
def rules_only(monkeypatch):
    """Stub out both models so only the rules decide."""
    from engine import model
    monkeypatch.setattr(model, "score", lambda _text: None)
    monkeypatch.setattr(model, "type_proba", lambda _text: None)


@pytest.mark.parametrize("geez,latin", INSULT_PAIRS)
def test_same_insult_geez_and_latin(geez, latin, rules_only):
    a, b = classify(f"አንቺ {geez}"), classify(f"anchi {latin}")
    assert a["is_abusive"] is True
    for k in ("is_abusive", "gbv_types", "severity", "reasons"):
        assert a[k] == b[k], k
    # transliteration alone (no Latin lexicon entry needed) gives the same sound key
    assert fold_word(latin_to_geez(latin)) == fold_word(geez)


# --- severity and confidence logic -------------------------------------------

@pytest.mark.parametrize("abusive,types,expected", [
    (True, ["threat"], "high"), (True, ["blackmail"], "high"), (True, ["doxxing"], "high"),
    (True, ["sexual_harassment"], "medium"), (True, ["gendered_insult"], "medium"),
    (True, ["gendered_insult", "threat"], "high"), (True, [], "low"), (False, [], "none"),
])
def test_severity_rules(abusive, types, expected):
    assert severity(abusive, types) == expected


def test_confidence_rules():
    assert confidence(True, None) == "high"
    assert confidence(True, 0.9) == "high"
    assert confidence(True, 0.1) == "medium"
    assert confidence(False, 0.9) == "medium"
    assert confidence(False, None) == "low"


def test_generic_insult_is_low():
    r = classify("you idiot")
    assert r["is_abusive"] is True and r["gbv_types"] == [] and r["severity"] == "low"


# --- contract ----------------------------------------------------------------

def test_contract_shape():
    r = classify("አንቺ እገድልሻለሁ")
    assert set(r) == {"is_abusive", "gbv_types", "severity", "confidence", "reasons",
                      "explanation", "lang", "model_score"}
    assert set(r["gbv_types"]) <= set(GBV_TYPES)
    assert set(r["explanation"]) == {"am", "en"}
    assert all(r["explanation"].values())
    assert r["model_score"] is None or 0.0 <= r["model_score"] <= 1.0


def test_every_reason_has_explanations():
    from engine.explain import templates
    from engine.rules import ABUSE_REASONS, INFO_REASONS

    for reason in (*ABUSE_REASONS, *INFO_REASONS, "no_signal"):
        assert set(templates()[reason]) == {"am", "en"}


def test_empty_text():
    r = classify("")
    assert r["is_abusive"] is False and r["lang"] == "unknown"


def test_cli_prints_json():
    out = subprocess.run(
        [sys.executable, "-m", "engine.classify", "I will kill you"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    )
    assert json.loads(out.stdout)["gbv_types"] == ["threat"]
