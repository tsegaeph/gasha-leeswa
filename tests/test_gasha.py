"""Gasha (M3): pure functions — disguise routing, sessions, summary, guidance."""

import random

import pytest

from engine.classify import classify
from engine.labels import GBV_TYPES
from gasha import disguise, flows
from gasha.session import BATCH_WAIT, SESSION_TIMEOUT, Session, SessionStore
from shared.content import LANGS, get, text

# Synthetic messages only.
ABUSIVE = [
    "send me 5000 birr or I will post your photos",
    "I will kill you tonight",
    "her number is 0911234567 call her and tell her what she is",
    "send me nudes baby",
]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


# ---------- content ----------

@pytest.mark.parametrize("lang", LANGS)
def test_content_has_all_keys(lang):
    en, other = get("recipes", "en"), get("recipes", lang)
    assert set(disguise.RECIPE_KEYS) == set(en) == set(other)
    for t in (*GBV_TYPES, flows.OTHER):
        assert text(f"types.{t}.name", lang) and text(f"types.{t}.explain", lang)
        assert get(f"types.{t}.guidance", lang)
    for sev in ("none", "low", "medium", "high"):
        assert text(f"severity.{sev}", lang)
    contacts = text("contacts", lang)
    assert "7711" in contacts and "991" in contacts and "6388" not in contacts


def test_am_and_en_have_same_keys():
    def keys(node, prefix=""):
        if isinstance(node, dict):
            return {k2 for k, v in node.items() for k2 in keys(v, f"{prefix}{k}.")} | {prefix}
        return {prefix}
    assert keys(get("recipes", "am")) == keys(get("recipes", "en"))
    from shared.content import _load
    assert keys(_load("am")) == keys(_load("en"))


# ---------- disguise / secret word ----------

def test_secret_word_case_insensitive():
    assert disguise.is_secret("Berbere", "berbere")
    assert disguise.is_secret("  BERBERE \n", "berbere")
    assert disguise.is_secret("በርበሬ", "በርበሬ")
    assert not disguise.is_secret("berber", "berbere")
    assert not disguise.is_secret("berbere please", "berbere")
    assert not disguise.is_secret("", "berbere")
    assert not disguise.is_secret(None, "berbere")
    assert not disguise.is_secret("anything", "")
    assert not disguise.is_secret("anything", None)


def test_route():
    S = "Berbere"
    assert disguise.route("berbere", S, unlocked=False) == disguise.UNLOCK
    assert disguise.route("berbere", S, unlocked=True) == disguise.UNLOCK
    assert disguise.route("wrong", S, unlocked=False) == disguise.RECIPE
    assert disguise.route(None, S, unlocked=False) == disguise.RECIPE
    assert disguise.route("wrong", S, unlocked=True) == disguise.COLLECT
    # A forwarded message never unlocks.
    assert disguise.route("berbere", S, unlocked=False, forwarded=True) == disguise.RECIPE
    assert disguise.route("berbere", S, unlocked=True, forwarded=True) == disguise.COLLECT


def test_disguise_lang():
    assert disguise.disguise_lang("am", "en") == "am"
    assert disguise.disguise_lang(None, "am") == "am"
    assert disguise.disguise_lang(None, "en-US") == "en"
    assert disguise.disguise_lang(None, None) == "en"


@pytest.mark.parametrize("lang", LANGS)
def test_recipes(lang):
    rng = random.Random(1)
    for _ in range(10):
        assert disguise.random_recipe(lang, rng) in {disguise.recipe(k, lang) for k in disguise.RECIPE_KEYS}


@pytest.mark.parametrize("lang", LANGS)
def test_commands_are_innocent(lang):
    cmds = disguise.commands(lang)
    assert [c for c, _ in cmds] == ["start", "random", "clear"]
    secret_hints = ("gasha", "abuse", "help", "secret", "report", "ጋሻ", "ጥቃት")
    for _, desc in cmds:
        assert desc and not any(h in desc.lower() for h in secret_hints)


# ---------- summary never repeats the text ----------

def _words(s):
    return {w for w in s.lower().split() if len(w) > 3}


@pytest.mark.parametrize("lang", LANGS)
def test_summary_never_includes_message_text(lang):
    results = [classify(m) for m in ABUSIVE]
    out = flows.build_summary(results, lang) + flows.build_guidance(results, lang)
    for m in ABUSIVE:
        assert m not in out
    # No distinctive word of the abuse appears either.
    for w in ("5000", "birr", "kill", "tonight", "0911234567", "nudes", "baby"):
        assert w not in out.lower()


def test_summary_input_has_no_text():
    # The summary is built from classify() results, which carry no message text.
    for m in ABUSIVE:
        r = classify(m)
        assert m not in repr(r)


def test_summary_counts_and_severity():
    results = [
        {"is_abusive": True, "gbv_types": ["threat"], "severity": "high"},
        {"is_abusive": True, "gbv_types": ["threat", "doxxing"], "severity": "high"},
        {"is_abusive": True, "gbv_types": [], "severity": "low"},
        {"is_abusive": False, "gbv_types": [], "severity": "none"},
    ]
    assert flows.type_counts(results) == {"threat": 2, "doxxing": 1, "other": 1}
    assert flows.highest_severity(results) == "high"
    assert flows.found_types(results) == ["threat", "doxxing", "other"]
    out = flows.build_summary(results, "en")
    assert "4 message(s)" in out
    assert "• Threat: 2" in out
    assert "• Sharing your personal details: 1" in out
    assert "• Nothing harmful found: 1" in out
    assert "Highest severity: high" in out
    # One explanation line per type.
    for t in ("threat", "doxxing", "other"):
        assert out.count(text(f"types.{t}.explain", "en")) == 1


def test_summary_nothing_harmful():
    results = [{"is_abusive": False, "gbv_types": [], "severity": "none"}]
    out = flows.build_summary(results, "en")
    assert "Highest severity: none" in out and "Why:" not in out
    g = flows.build_guidance(results, "en")
    assert text("no_harm", "en") in g and "7711" in g


def test_highest_severity_empty():
    assert flows.highest_severity([]) == "none"


# ---------- guidance selection ----------

@pytest.mark.parametrize("lang", LANGS)
def test_guidance_by_type(lang):
    for t in GBV_TYPES:
        assert flows.select_guidance([t], lang) == get(f"types.{t}.guidance", lang)
    assert flows.select_guidance([], lang) == []


def test_guidance_order_and_dedup():
    g = flows.select_guidance(["gendered_insult", "blackmail", "blackmail"], "en")
    assert g == get("types.blackmail.guidance", "en") + get("types.gendered_insult.guidance", "en")


def test_guidance_always_has_contacts():
    for results in ([], [{"is_abusive": True, "gbv_types": ["threat"], "severity": "high"}]):
        g = flows.build_guidance(results, "am")
        assert "7711" in g and "991" in g and "6388" not in g


@pytest.mark.parametrize("lang", LANGS)
def test_intro_and_welcome_in_one_language(lang):
    other = "en" if lang == "am" else "am"
    assert flows.intro(lang) == text("intro", lang) and "/clear" in flows.intro(lang)
    assert text("intro", other) not in flows.intro(lang)
    assert flows.welcome(lang) == text("welcome", lang)
    q = flows.choose_lang()
    assert q.index(text("choose_lang", "am")) < q.index(text("choose_lang", "en"))


# ---------- sessions ----------

def test_session_timeout():
    clock = Clock()
    store = SessionStore(clock=clock)
    s = store.get(1)
    s.unlocked = True
    s.track(10)
    clock.t += SESSION_TIMEOUT - 1
    assert store.get(1) is s  # activity refreshes it
    clock.t += SESSION_TIMEOUT - 1
    assert store.peek(1) is s
    clock.t += 2
    assert store.peek(1) is None
    fresh = store.get(1)
    assert fresh is not s and not fresh.unlocked and fresh.message_ids == []
    assert s.message_ids == [] and not s.unlocked  # old one wiped


def test_session_expire_sweep():
    clock = Clock()
    store = SessionStore(timeout=60, clock=clock)
    store.get(1)
    clock.t += 30
    store.get(2)
    clock.t += 31
    assert store.expire() == [1]
    assert 1 not in store and 2 in store
    clock.t += 30
    assert store.expire() == [2]
    assert len(store) == 0


def test_message_id_tracking():
    s = Session(chat_id=1, last_active=0)
    for mid in (5, 6, 5, None, 7):
        s.track(mid)
    assert s.message_ids == [5, 6, 7]


def test_wipe_forgets_everything():
    store = SessionStore(clock=Clock())
    s = store.get(1)
    s.unlocked, s.intro_seen = True, True
    store.set_lang(1, "am")
    s.track(1)
    s.add_result({"is_abusive": True})
    store.wipe(1)
    assert 1 not in store
    assert (s.unlocked, s.intro_seen, s.message_ids, s.pending) == (False, False, [], [])
    assert store.lang_of(1) == "am"  # her language is not session data: it stays
    store.wipe(1)  # idempotent


def test_take_pending():
    s = Session(chat_id=1, last_active=0)
    s.ack_sent = True
    s.add_result({"a": 1})
    s.add_result({"b": 2})
    assert s.take_pending() == [{"a": 1}, {"b": 2}]
    assert s.pending == [] and not s.ack_sent


async def _noop():
    import asyncio
    await asyncio.sleep(10)


def test_wipe_cancels_timer():
    import asyncio

    async def run():
        s = Session(chat_id=1, last_active=0)
        s.timer = asyncio.create_task(_noop())
        task = s.timer
        s.wipe()
        await asyncio.sleep(0)
        return task.cancelled() and s.timer is None

    assert asyncio.run(run())


def test_batch_wait():
    assert BATCH_WAIT == 4.0


# ---------- wiring ----------

def test_bot_wiring():
    from gasha.main import build_app
    app = build_app("123:ABC", "berbere")
    assert isinstance(app.bot_data["store"], SessionStore)
