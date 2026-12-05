"""M5: Setaweet removed, secret word deleted on unlock, Zebegna "Show text",
missed threat/condition words, evidence PDF, referral client + mock dashboard.
Synthetic, fictional data only."""

import asyncio
import json
import threading
from datetime import datetime, timedelta
from io import BytesIO, StringIO
from types import SimpleNamespace

import httpx
import pytest
from pypdf import PdfReader
from telegram.error import BadRequest

from engine import rules
from engine.classify import classify
from engine.labels import GBV_TYPES
from gasha import main as gm
from gasha import referral
from gasha.report import EAT, ReportItem, build_pdf, sha256, timeline
from gasha.session import SessionStore
from mock_dashboard.server import make_server
from shared import referral_schema
from shared.content import LANGS, get, text
from tests.test_zebegna import ADMIN, GROUP, MEMBER, UNSURE, FakeBot, guard, msg, run, user
from zebegna import alerts
from zebegna.moderation import should_auto_remove

SECRET = "berbere"


# ---------- 1. Setaweet 6388 removed; EWLA 7711 and police 991 kept ----------

@pytest.mark.parametrize("lang", LANGS)
def test_no_setaweet_in_content(lang):
    from shared.content import CONTENT_DIR
    raw = (CONTENT_DIR / f"{lang}.yaml").read_text(encoding="utf-8")
    assert "6388" not in raw and "setaweet" not in raw.lower() and "ሴታዊት" not in raw
    contacts = text("contacts", lang)
    assert "7711" in contacts and "991" in contacts


def test_hotlines_are_ewla_and_police():
    assert rules.HOTLINES == {"7711", "991"}
    assert classify("Call 991 or 7711 for help")["reasons"] == ["hotline_number"]


# ---------- 2. Gasha: the secret-word message is deleted on unlock ----------

class GashaBot:
    def __init__(self, delete_error=None):
        self.sent, self.deleted, self.delete_error = [], [], delete_error

    async def send_message(self, chat_id, body, **kw):
        self.sent.append((chat_id, body, kw))
        return SimpleNamespace(message_id=500 + len(self.sent))

    async def delete_message(self, chat_id, message_id):
        if self.delete_error:
            raise self.delete_error
        self.deleted.append((chat_id, message_id))
        return True

    async def delete_messages(self, chat_id, ids):
        self.deleted += [(chat_id, i) for i in ids]
        return True


def _gasha(bot):
    store = SessionStore()
    app = SimpleNamespace(bot_data={gm.STORE: store, gm.SECRET: SECRET})
    return store, SimpleNamespace(application=app, bot=bot)


def _update(body, message_id=7, forwarded=False):
    m = SimpleNamespace(message_id=message_id, text=body, caption=None,
                        forward_origin=object() if forwarded else None)
    return SimpleNamespace(effective_message=m, effective_chat=SimpleNamespace(id=55),
                           effective_user=SimpleNamespace(language_code="en"))


def test_secret_word_message_deleted_on_unlock():
    bot = GashaBot()
    store, ctx = _gasha(bot)
    run(gm.on_message(_update("BERBERE", message_id=7), ctx))
    s = store.peek(55)
    assert s.unlocked
    assert bot.deleted == [(55, 7)]
    assert 7 not in s.message_ids  # already gone; the bot's intro is tracked
    assert len(bot.sent) == 1 and s.message_ids == [501]


def test_secret_word_delete_failure_still_unlocks_and_keeps_id():
    bot = GashaBot(delete_error=BadRequest("Message can't be deleted"))
    store, ctx = _gasha(bot)
    run(gm.on_message(_update(SECRET, message_id=8), ctx))
    s = store.peek(55)
    assert s.unlocked and len(bot.sent) == 1
    assert 8 in s.message_ids  # /clear will try again


@pytest.mark.parametrize("body,forwarded", [("shiro please", False), (SECRET, True)])
def test_other_messages_are_not_deleted(body, forwarded):
    bot = GashaBot()
    store, ctx = _gasha(bot)
    run(gm.on_message(_update(body, forwarded=forwarded), ctx))
    assert bot.deleted == [] and not store.peek(55).unlocked


# ---------- 4. Engine: missed threat verbs and "otherwise" ----------

def test_target_sentence_is_high_threat():
    for ctx in (None, "gasha", "zebegna"):
        r = classify("etach wurejina anagrign alebeleziya egelshalehu", context=ctx)
        assert r["is_abusive"] and r["gbv_types"] == ["threat"] and r["severity"] == "high", r
    assert should_auto_remove(classify("etach wurejina anagrign alebeleziya egelshalehu",
                                       context="zebegna"))


@pytest.mark.parametrize("verb", ["egelshalehu", "egedlshalehu", "emetashalehu", "egodashalehu",
                                  "እገልሻለሁ", "እገድልሻለሁ", "እመታሻለሁ", "እጎዳሻለሁ"])
def test_threat_verbs(verb):
    r = classify(f"nege {verb}" if verb.isascii() else f"ነገ {verb}")
    assert "threat" in r["gbv_types"] and r["severity"] == "high", r


@pytest.mark.parametrize("text_", [
    "ብሩን ላኪ አለበለዚያ ፎቶሽን ለሁሉም አሳያለሁ",
    "birun laki alebeleziya fotoshn lehulum asayalehu",
    "pay me otherwise everyone sees your photos",
])
def test_otherwise_is_a_condition(text_):
    r = classify(text_)
    assert "blackmail" in r["gbv_types"] and "exposure_plus_condition" in r["reasons"], r


def test_otherwise_alone_is_safe():
    assert not classify("I was busy, otherwise I would have called you")["is_abusive"]
    assert not classify("alebeleziya bicha new")["is_abusive"]


# ---------- 3. Engine highlights + Zebegna "👁 Show text" ----------

def _words(text_, spans):
    return [text_[a:b] for a, b in spans]


def test_highlights_only_when_asked():
    t = "etach wurejina anagrign alebeleziya egelshalehu"
    assert "highlights" not in classify(t)
    assert "highlights" not in classify(t, context="gasha")
    r = classify(t, context="zebegna", highlights=True)
    assert _words(t, r["highlights"]) == ["egelshalehu"]


@pytest.mark.parametrize("text_,expected", [
    ("ብሩን ላኪ አለበለዚያ ፎቶሽን ለሁሉም አሳያለሁ።", {"አለበለዚያ", "ፎቶሽን"}),
    ("her number is 0912 345 678, call her", {"0912", "345", "678"}),
    ("I will kill you, I will kill you", {"I", "will", "kill", "you"}),
])
def test_highlights_mark_trigger_words(text_, expected):
    r = classify(text_, context="zebegna", highlights=True)
    assert expected <= set(_words(text_, r["highlights"])), r
    assert all(not w.endswith((",", "።")) for w in _words(text_, r["highlights"]))


def test_highlights_empty_when_safe():
    assert classify("hello everyone, the meeting is at 5", highlights=True)["highlights"] == []


def test_bold_spans_escape_and_merge():
    out = alerts.bold_spans("a <b> kill & x", [(6, 10), (4, 5), (7, 9)])
    assert out == "a &lt;b<b>&gt;</b> <b>kill</b> &amp; x"


@pytest.mark.parametrize("lang", LANGS)
def test_every_abuse_rule_has_a_plain_name(lang):
    for reason in (*rules.ABUSE_REASONS, "type_model", "model_score"):
        assert text(f"zebegna.rule_names.{reason}", lang)
    assert alerts.rule_names(["threat_verb", "negated_threat"], lang) == \
        text("zebegna.rule_names.threat_verb", lang)


def test_show_button_on_every_alert():
    for removed in (False, True):
        kb = alerts.alert_keyboard("abc", "en", removed=removed).inline_keyboard
        assert [b.callback_data for b in kb[1]] == ["zb:txt:abc"]
        assert kb[1][0].text == "👁 Show text"
    rows = alerts.batch_keyboard([("e1", False), ("e2", True)], "en").inline_keyboard
    assert [b.callback_data for b in rows[1]][-1] == "zb:txt:e2"
    assert alerts.parse_callback("zb:txt:abc") == ("txt", "abc")


def test_show_text_sends_privately_with_bold_and_deletes_after_60s():
    g, bot = guard(), FakeBot(started=(ADMIN,))
    g.show_ttl = 0.02
    body = "nege egelshalehu <script>"
    run(g.flag(bot, msg(3, body=body), UNSURE))
    eid = g.evidence.find(GROUP, 3)

    async def go():
        reply = await g.on_action(bot, user(ADMIN), alerts.SHOW, eid, "en")
        assert reply is None
        shown, shown_id = bot.to(ADMIN)[-1], 1000 + len(bot.sent)
        assert (ADMIN, shown_id) not in bot.deleted
        await asyncio.sleep(0.1)
        return shown, shown_id

    (html_text, kw), shown_id = run(go())
    assert (ADMIN, shown_id) in bot.deleted  # deleted after show_ttl
    assert kw["parse_mode"] == "HTML"
    assert "<b>egelshalehu</b>" in html_text and "&lt;script&gt;" in html_text
    assert "Test group" in html_text and "60 seconds" in html_text
    # UNSURE's stored reason (sexual_words) in plain words, Amharic and English
    assert text("zebegna.rule_names.sexual_words", "am") in html_text
    assert text("zebegna.rule_names.sexual_words", "en") in html_text
    assert g.evidence.meta(eid).status == "pending"  # showing changes nothing
    assert alerts.SHOW_SECONDS == 60


def test_show_text_admin_only_and_expired():
    g, bot = guard(), FakeBot(started=(ADMIN, MEMBER))
    run(g.flag(bot, msg(3), UNSURE))
    eid = g.evidence.find(GROUP, 3)
    n = len(bot.sent)
    assert run(g.on_action(bot, user(MEMBER), alerts.SHOW, eid, "en")) == \
        text("zebegna.button.not_admin", "en")
    assert run(g.on_action(bot, user(ADMIN), alerts.SHOW, "nope", "en")) == \
        text("zebegna.button.expired", "en")
    assert len(bot.sent) == n  # nothing sent


def test_show_text_send_failure():
    g, bot = guard(), FakeBot(started=(ADMIN,))
    run(g.flag(bot, msg(3), UNSURE))
    eid = g.evidence.find(GROUP, 3)
    bot.started = set()  # admin blocked the bot meanwhile
    assert run(g.on_action(bot, user(ADMIN), alerts.SHOW, eid, "en")) == text("zebegna.show.failed", "en")


def test_show_text_long_message_is_cut():
    body = "egelshalehu " + "x" * 5000
    out = alerts.show_text(body, [(0, 11)], ["threat_verb"], "G", "en")
    assert out.count("x") < 4000 and text("zebegna.show.cut", "en") in out


# ---------- 5. Evidence PDF ----------

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=EAT)
FICTIONAL = [  # (hours after T0, text) — fictional messages
    (0, "selam, endet nesh?"),
    (3, "ፎቶሽን ላኪልኝ ማንም አያይም"),
    (6, "etach wurejina anagrign alebeleziya egelshalehu"),
    (9, "ብሩን ላኪ አለበለዚያ ፎቶሽን ለሁሉም አሳያለሁ"),
]


def _items():
    return [ReportItem(T0 + timedelta(hours=h), t, classify(t, context="gasha")) for h, t in FICTIONAL]


def _pdf_text(data: bytes) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(BytesIO(data)).pages)


def test_pdf_has_geez_in_text_layer():
    data = build_pdf(_items(), now=T0 + timedelta(days=1))
    assert data.startswith(b"%PDF")
    out = _pdf_text(data)
    assert "ፎቶሽን ላኪልኝ ማንም አያይም" in out  # Ge'ez message text
    assert get("report", "am")["title"] in out and get("report", "en")["title"] in out
    assert "ማስፈራሪያ" in out or text("types.threat.name", "am") in out
    for h, t in FICTIONAL:
        assert sha256(t) in out
    assert "2026-12-02 09:00:00 (UTC+3)" in out  # generated time
    assert "7711" in out and "991" in out and "6388" not in out
    assert "This report was created by the person it concerns." in out
    assert text("report.created_by", "am") in out


def test_pdf_hashes_only():
    out = _pdf_text(build_pdf(_items(), include_text=False, now=T0))
    for _, t in FICTIONAL:
        assert sha256(t) in out
    assert "ማንም አያይም" not in out and "egelshalehu" not in out
    assert text("report.hashes_only", "en").split(",")[0] in out.replace("\n", " ")


def test_timeline_is_in_time_order_and_marks_rises():
    items = list(reversed(_items()))
    steps = timeline(items)
    assert [i.text for _, i, _ in steps] == [t for _, t in FICTIONAL]
    # none -> medium (rises) -> high (rises) -> high (no rise)
    assert [rises for _, _, rises in steps] == [False, True, True, False]
    out = _pdf_text(build_pdf(items, now=T0)).replace("\n", " ")
    assert out.count(text("report.rises", "en")) == 2


def test_pdf_built_in_memory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert build_pdf(_items()[:1]).startswith(b"%PDF")
    assert list(tmp_path.iterdir()) == []


def test_fonts_and_licences_present():
    from gasha.report import FONT_DIR, FONTS
    for file in FONTS.values():
        assert (FONT_DIR / file).stat().st_size > 100_000
    for lic in ("OFL-NotoSansEthiopic.txt", "OFL-NotoSans.txt"):
        assert "SIL Open Font License" in (FONT_DIR / lic).read_text()


# ---------- 6. Referral client + mock dashboard ----------

RESULTS = [classify(t, context="gasha") for _, t in FICTIONAL]


def _request(**kw):
    args = dict(need="protection", urgency="immediate", window="10:00-12:00",
                referral_consent=True, ref="GSH-0042", now=datetime(2026, 12, 5, 11, 20, tzinfo=EAT))
    args.update(kw)
    return referral.build_request(RESULTS, **args)


def test_build_request_matches_contract():
    req = _request()
    assert req == {
        "ref": "GSH-0042", "need": "protection", "urgency": "immediate",
        "safe_contact": {"method": "telegram_message", "window": "10:00-12:00"},
        "abuse_summary": {"threat": 1, "blackmail": 1, "sexual_harassment": 1, "severity": "high"},
        "evidence_shared": False, "consent": {"referral": True, "evidence": False},
        "created_at": "2026-12-05T11:20:00+03:00",
    }
    assert referral_schema.validate(req) == []
    assert not any(t in json.dumps(req, ensure_ascii=False) for _, t in FICTIONAL)  # no text
    assert referral.new_ref().startswith("GSH-")


def test_model_only_not_counted():
    mo = {"is_abusive": True, "gbv_types": ["threat"], "severity": "low", "reasons": ["type_model"]}
    assert referral.abuse_summary([mo]) == {"severity": "none"}


@pytest.mark.parametrize("kw", [
    {"referral_consent": False},
    {"evidence_shared": True},  # without evidence consent
    {"need": "money"},
    {"window": "10-12"},
])
def test_build_request_rejects(kw):
    with pytest.raises(ValueError):
        _request(**kw)


def test_schema_types_match_engine():
    assert referral_schema.GBV_TYPES == GBV_TYPES


@pytest.mark.parametrize("bad,problem", [
    ({"name": "Almaz"}, "unknown field"),
    ({"phone": "0911000000"}, "unknown field"),
    ({"created_at": "2026-12-05 11:20"}, "created_at"),
    ({"abuse_summary": {"threat": -1, "severity": "high"}}, "abuse_summary.threat"),
    ({"abuse_summary": {"severity": "extreme"}}, "abuse_summary.severity"),
    ({"consent": {"referral": True}}, "consent: missing evidence"),
])
def test_schema_rejects(bad, problem):
    req = {**_request(), **bad}
    errors = referral_schema.validate(req)
    assert any(problem in e for e in errors), errors


@pytest.fixture
def mock_server():
    out = StringIO()
    server = make_server("127.0.0.1", 0, out=out)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server, f"http://127.0.0.1:{server.server_address[1]}", out
    server.shutdown()
    server.server_close()


def test_client_against_mock(mock_server):
    server, url, out = mock_server
    answer = asyncio.run(referral.send_request(_request(), url))
    assert answer == {"ok": True, "ref": "GSH-0042"}
    again = asyncio.run(referral.send_request(_request(), url))  # a retry of the same ref
    assert again["duplicate"] is True
    listed = httpx.get(f"{url}/api/requests").json()["requests"]
    assert listed == [_request()]
    printed = out.getvalue()
    assert "GSH-0042" in printed and "threat 1" in printed and "severity high" in printed


def test_mock_rejects_invalid(mock_server):
    server, url, out = mock_server
    bad = {**_request(), "name": "Almaz"}
    r = httpx.post(f"{url}/api/requests", json=bad)
    assert r.status_code == 400 and any("unknown field" in e for e in r.json()["errors"])
    r = httpx.post(f"{url}/api/requests", content=b"not json",
                   headers={"Content-Type": "application/json"})
    assert r.status_code == 400
    assert httpx.get(f"{url}/nope").status_code == 404
    assert server.store.all() == []


def test_client_refuses_invalid_before_sending():
    calls = []
    transport = httpx.MockTransport(lambda req: calls.append(req) or httpx.Response(201, json={}))
    with pytest.raises(ValueError):
        asyncio.run(referral.send_request({**_request(), "name": "x"}, "http://x", transport=transport))
    assert calls == []


def _flaky(responses):
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        r = responses[min(len(calls) - 1, len(responses) - 1)]
        if isinstance(r, Exception):
            raise r
        return r
    return httpx.MockTransport(handler), calls


def test_client_retries_network_errors_and_5xx():
    transport, calls = _flaky([httpx.ConnectError("down"), httpx.Response(503),
                               httpx.Response(201, json={"ok": True, "ref": "GSH-0042"})])
    out = asyncio.run(referral.send_request(_request(), "http://dash", transport=transport, backoff=0))
    assert out["ok"] and len(calls) == 3
    assert all(c["ref"] == "GSH-0042" for c in calls)  # same ref every time


def test_client_does_not_retry_4xx():
    transport, calls = _flaky([httpx.Response(400, json={"ok": False, "errors": ["need: ..."]})])
    with pytest.raises(referral.ReferralError) as e:
        asyncio.run(referral.send_request(_request(), "http://dash", transport=transport, backoff=0))
    assert len(calls) == 1 and e.value.status == 400 and e.value.errors == ["need: ..."]


def test_client_gives_up_after_attempts():
    transport, calls = _flaky([httpx.ReadTimeout("slow")])
    with pytest.raises(referral.ReferralError):
        asyncio.run(referral.send_request(_request(), "http://dash", transport=transport, backoff=0))
    assert len(calls) == 3


def test_dashboard_url_default(monkeypatch):
    monkeypatch.setattr(referral, "ENV_PATH", "/nonexistent/.env")
    monkeypatch.delenv("DASHBOARD_URL", raising=False)
    assert referral.dashboard_url() == "http://localhost:8001"
    monkeypatch.setenv("DASHBOARD_URL", "http://dash:9000/")
    assert referral.dashboard_url() == "http://dash:9000"
