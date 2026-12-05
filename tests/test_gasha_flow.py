"""Gasha full flow (Dec 5): handoff /start <code>, actions after every summary,
evidence report, support check-in with consents, referral + evidence upload,
dashboard down, caseworker replies. Synthetic, fictional data only."""

import asyncio
import re
import threading
from datetime import datetime, timezone
from io import BytesIO, StringIO
from types import SimpleNamespace

import httpx
import pytest
from pypdf import PdfReader

from engine.classify import classify
from gasha import main as gm
from gasha import referral, support
from gasha.report import ReportItem, build_pdf, replace_emoji, sha256
from gasha.session import SessionStore
from mock_dashboard.server import make_server
from shared import referral_schema
from shared.content import LANGS, get, text
from shared.handoff import HandoffStore, handoff_item
from tests.test_zebegna import ADMIN, FakeBot, guard, user
from tests.test_zebegna import msg as group_msg
from tests.test_zebegna import run
from zebegna import alerts

SECRET = "berbere"
CHAT = 55
THREAT = "I will kill you tonight 🔪"
BLACKMAIL = "send me 5000 birr or I will post your photos"


# ---------- fakes ----------

class Bot:
    def __init__(self):
        self.sent, self.docs, self.deleted = [], [], []

    async def send_message(self, chat_id, body, **kw):
        self.sent.append((chat_id, body, kw))
        return SimpleNamespace(message_id=500 + len(self.sent) + len(self.docs))

    async def send_document(self, chat_id, document, **kw):
        self.docs.append((chat_id, document, kw))
        return SimpleNamespace(message_id=900 + len(self.docs))

    async def delete_message(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))
        return True

    async def delete_messages(self, chat_id, ids):
        self.deleted += [(chat_id, i) for i in ids]
        return True

    def bodies(self):
        return [b for _, b, _ in self.sent]


class Query:
    def __init__(self, data, log):
        self.data, self.log, self.toasts = data, log, []

    async def answer(self, body=None, **kw):
        self.toasts.append(body)

    async def edit_message_text(self, body, reply_markup=None, **kw):
        self.log.append((body, reply_markup))


class Harness:
    """Gasha handlers driven without Telegram."""

    def __init__(self, lang="en", dashboard=None, transport=None, handoff=None):
        self.bot = Bot()
        self.store = SessionStore()
        self.handoff = handoff or HandoffStore()
        self.edits = []
        self.app = SimpleNamespace(bot=self.bot, bot_data={
            gm.STORE: self.store, gm.SECRET: gm.disguise.parse_secrets(SECRET),
            gm.HANDOFF: self.handoff, gm.ROUTES: support.RefRoutes(),
            gm.REFERRAL: {"base_url": dashboard or "http://127.0.0.1:9", "backoff": 0,
                          "transport": transport}})
        if lang:
            self.store.set_lang(CHAT, lang)

    def ctx(self, args=None):
        return SimpleNamespace(application=self.app, bot=self.bot, args=args or [])

    def _update(self, **kw):
        return SimpleNamespace(effective_chat=SimpleNamespace(id=CHAT),
                               effective_user=SimpleNamespace(language_code="en"), **kw)

    def message(self, body, forwarded=False, message_id=7):
        m = SimpleNamespace(message_id=message_id, text=body, caption=None,
                            forward_origin=SimpleNamespace(date=datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc))
                            if forwarded else None)
        run(gm.on_message(self._update(effective_message=m), self.ctx()))

    def start(self, *args):
        m = SimpleNamespace(message_id=3, text="/start", caption=None, forward_origin=None)
        run(gm.cmd_start(self._update(effective_message=m), self.ctx(list(args))))

    def press(self, data):
        q = Query(data, self.edits)
        run(gm.on_button(self._update(callback_query=q), self.ctx()))
        return q

    @property
    def session(self):
        return self.store.peek(CHAT)

    def unlock_and_forward(self, *texts):
        self.message(SECRET)
        for i, t in enumerate(texts):
            self.message(t, forwarded=True, message_id=20 + i)
        s = self.session
        s.cancel_timer()
        run(gm.send_summary(self.ctx(), s, "en" if self.store.lang_of(CHAT) != "am" else "am"))

    def last_markup(self):
        for _, _, kw in reversed(self.bot.sent):
            if kw.get("reply_markup"):
                return kw["reply_markup"]
        return None

    def checkin_to_consent(self, danger="no"):
        self.press(support.ACT_SUPPORT)
        self.press(f"sup:danger:{danger}")
        self.press("sup:need:protection")
        self.press("sup:method:gasha")
        self.press("sup:window:morning")


def callbacks(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


@pytest.fixture
def dashboard():
    out = StringIO()
    server = make_server("127.0.0.1", 0, out=out)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server, f"http://127.0.0.1:{server.server_address[1]}", out
    server.shutdown()
    server.server_close()


# ---------- content ----------

@pytest.mark.parametrize("lang", LANGS)
def test_flow_text_in_both_languages(lang):
    for key in ("actions.report_button", "actions.support_button", "actions.clear_button",
                "evidence.ask", "evidence.with_text", "evidence.hashes_only", "evidence.caption",
                "support.danger_q", "support.danger_now", "support.consent_referral",
                "support.consent_evidence", "support.declined", "support.down",
                "handoff_loaded", "report.from_group"):
        assert text(key, lang)
    assert "991" in text("support.danger_now", lang)
    down = text("support.down", lang)
    assert "7711" in down and "991" in down
    for n in support.NEEDS:
        assert text(f"support.need.{n}", lang)
    for m in support.METHODS:
        assert text(f"support.method.{m}", lang) and text(f"support.how.{m}", lang)
    for w in support.WINDOWS:
        assert text(f"support.window.{w}", lang)
    assert "GSH-1" in text("caseworker_message", lang, ref="GSH-1", text="x")
    assert set(get("report.emoji", lang)) == set(get("report.emoji", "en"))


def test_consent_text_promises_no_names_no_messages():
    assert "no names, no messages" in text("support.consent_referral", "en").lower()


# ---------- references ----------

def test_new_ref_format():
    refs = {referral.new_ref() for _ in range(200)}
    assert len(refs) == 200
    assert all(re.fullmatch(r"GSH-[A-Z0-9]{8}", r) for r in refs)
    assert all(referral_schema.REF_RE.match(r) for r in refs)


# ---------- actions after every summary ----------

@pytest.mark.parametrize("lang", LANGS)
def test_actions_after_summary(lang):
    h = Harness(lang=lang)
    h.unlock_and_forward(THREAT)
    assert callbacks(h.last_markup()) == [support.ACT_REPORT, support.ACT_SUPPORT, support.ACT_CLEAR]
    assert text("actions.report_button", lang) in str(h.last_markup())
    assert THREAT not in "\n".join(h.bot.bodies())  # summary only
    s = h.session
    assert len(s.evidence) == 1 and s.evidence[0].text == THREAT
    assert s.evidence[0].received_at == datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def test_actions_ignored_when_locked():
    h = Harness()
    h.message("shiro please")
    for data in (support.ACT_REPORT, support.ACT_SUPPORT, support.ACT_CLEAR, "sup:danger:yes"):
        h.press(data)
    assert h.bot.docs == [] and h.session.checkin is None
    assert len(h.bot.sent) == 1  # only the recipe


def test_clear_button_wipes_session_and_refs():
    h = Harness()
    h.unlock_and_forward(THREAT)
    h.app.bot_data[gm.ROUTES].add("GSH-AAAA1111", CHAT, "en")
    ids = list(h.session.message_ids)
    h.press(support.ACT_CLEAR)
    assert h.session is None or not h.session.evidence
    assert all((CHAT, i) in h.bot.deleted for i in ids)
    assert h.app.bot_data[gm.ROUTES].get("GSH-AAAA1111") is None
    assert text("cleared", "en") in h.bot.bodies()[-1]


# ---------- evidence report ----------

def _pdf_text(pdf: bytes) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(BytesIO(pdf)).pages)


@pytest.mark.parametrize("lang", LANGS)
def test_evidence_report_with_text(lang):
    h = Harness(lang=lang)
    h.unlock_and_forward(THREAT, BLACKMAIL)
    h.press(support.ACT_REPORT)
    assert callbacks(h.last_markup()) == [support.EV_TEXT, support.EV_HASH, support.EV_NO]
    h.press(support.EV_TEXT)
    (chat, pdf, kw), = h.bot.docs
    assert chat == CHAT and kw["filename"] == "recipe_notes.pdf"
    assert kw["caption"] == text("evidence.caption", lang)
    body = _pdf_text(pdf)
    assert "5000 birr" in body and "[" in body and "knife" in body and "🔪" not in body
    assert sha256(THREAT) in body.replace("\n", "")  # fingerprint of the original, emoji included
    assert 901 in h.session.message_ids  # /clear deletes it


def test_evidence_report_fingerprints_only():
    h = Harness()
    h.unlock_and_forward(THREAT)
    h.press(support.ACT_REPORT)
    h.press(support.EV_HASH)
    body = _pdf_text(h.bot.docs[0][1])
    assert "kill" not in body and sha256(THREAT) in body.replace("\n", "")


def test_evidence_report_cancel_and_nothing():
    h = Harness()
    h.unlock_and_forward(THREAT)
    h.press(support.ACT_REPORT)
    h.press(support.EV_NO)
    assert h.bot.docs == [] and h.edits[-1][0] == text("evidence.cancelled", "en")
    h2 = Harness()
    h2.message(SECRET)
    h2.press(support.ACT_REPORT)
    assert h2.bot.bodies()[-1] == text("evidence.nothing", "en") and h2.bot.docs == []


def test_replace_emoji():
    assert replace_emoji("I will 🔪 you") == "I will [ቢላዋ / knife] you"
    assert replace_emoji("☠️ 👍🏽") == "[የራስ ቅልና አጥንት / skull and crossbones] [thumbs up sign]"
    assert replace_emoji("ሰላም hello") == "ሰላም hello"


# ---------- handoff /start <code> ----------

def _code(handoff, result=None, body=THREAT):
    record = {"text": body, "sha256": sha256(body), "time": "2026-12-04T20:15:00+00:00",
              "result": {**(result or classify(body, context="zebegna", highlights=True))},
              "sender": {"id": 42, "username": "x"}, "group": {"id": -1, "title": "g"}}
    return handoff.create("ev1", handoff_item(record))


def test_handoff_item_has_no_text():
    record = {"text": THREAT, "sha256": sha256(THREAT), "time": None,
              "result": classify(THREAT, context="zebegna", highlights=True),
              "sender": {"id": 42, "username": "x"}, "group": {"id": -1, "title": "g"}}
    item = handoff_item(record)
    assert set(item) == {"result", "sha256", "time"} and "highlights" not in item["result"]
    assert "kill" not in str(item)


def test_zebegna_support_link_carries_item():
    g, bot = guard(), FakeBot()
    from tests.test_zebegna import result
    run(g.flag(bot, group_msg(body=THREAT), result()))
    eid = g.evidence.find(group_msg().chat.id, 1)
    reply = run(g.on_action(bot, user(ADMIN), alerts.SUPPORT, eid, "en"))
    code = re.search(r"start=([A-Za-z0-9_-]+)", reply).group(1)
    entry = g.handoff.redeem_entry(code)
    assert entry.evidence_id == eid and entry.item["sha256"] == sha256(THREAT)
    assert THREAT not in str(entry.item)


@pytest.mark.parametrize("lang", LANGS)
def test_handoff_new_user_asks_language_then_welcome_intro_summary(lang):
    h = Harness(lang=None)
    code = _code(h.handoff)
    h.start(code)
    s = h.session
    assert s.unlocked and len(s.evidence) == 1 and s.evidence[0].text is None
    assert h.bot.bodies() == [gm.flows.choose_lang()]
    h.press(f"lang:{lang}")
    bodies = h.bot.bodies()
    assert h.edits[-1][0] == text("welcome", lang)
    assert bodies[1] == text("intro", lang)
    assert bodies[2].startswith(text("handoff_loaded", lang))
    assert text("types.threat.name", lang) in bodies[2]
    assert callbacks(h.last_markup()) == [support.ACT_REPORT, support.ACT_SUPPORT, support.ACT_CLEAR]
    assert all("kill" not in b for b in bodies)
    assert h.handoff.redeem_entry(code) is None  # used up


def test_handoff_known_language_goes_straight_in():
    h = Harness(lang="am")
    h.start(_code(h.handoff))
    bodies = h.bot.bodies()
    assert bodies[0] == text("welcome", "am") and bodies[1] == text("intro", "am")
    assert bodies[2].startswith(text("handoff_loaded", "am"))


def test_handoff_pdf_has_fingerprint_not_text():
    h = Harness()
    h.start(_code(h.handoff))
    h.press(support.ACT_REPORT)
    h.press(support.EV_TEXT)
    body = _pdf_text(h.bot.docs[0][1]).replace("\n", "")
    assert sha256(THREAT) in body and "kill" not in body and "fingerprint was kept" in body


@pytest.mark.parametrize("code", ["used", "bogus", ""])
def test_invalid_or_used_handoff_code_is_normal_recipe_start(code):
    h = Harness()
    real = _code(h.handoff)
    if code == "used":
        h.handoff.redeem_entry(real)
        code = real
    h.start(code)
    s = h.session
    assert not s.unlocked and s.evidence == []
    assert h.bot.bodies() == [text("recipe_menu", "en")]


def test_expired_handoff_code():
    clock = [0.0]
    handoff = HandoffStore(ttl=10, clock=lambda: clock[0])
    h = Harness(handoff=handoff)
    code = _code(handoff)
    clock[0] = 11
    h.start(code)
    assert not h.session.unlocked


# ---------- support check-in ----------

def test_checkin_full_path_to_mock_with_evidence(dashboard):
    server, url, out = dashboard
    h = Harness(dashboard=url)
    h.unlock_and_forward(THREAT, BLACKMAIL)
    h.press(support.ACT_SUPPORT)
    assert h.bot.bodies()[-1] == text("support.danger_q", "en")
    assert callbacks(h.last_markup())[-1] == support.STOP
    h.press("sup:danger:yes")
    assert h.edits[-1][0] == text("support.danger_now", "en")  # police 991 first
    assert h.bot.bodies()[-1] == text("support.need_q", "en")
    h.press("sup:need:medical")
    assert h.edits[-1][0] == text("support.method_q", "en")
    h.press("sup:method:gasha")
    assert h.edits[-1][0] == text("support.window_q", "en")
    h.press("sup:window:evening")
    consent = h.edits[-1][0]
    assert consent.startswith("Send a support request") and "through Gasha only" in consent
    assert "Threat 1" in consent and "Blackmail 1" in consent and "now — you are in danger" in consent
    h.press("sup:c1:yes")
    assert h.edits[-1][0] == text("support.consent_evidence", "en")
    h.press("sup:c2:yes")
    (req,) = server.store.all()
    assert req["need"] == "medical" and req["urgency"] == "immediate"
    assert req["safe_contact"] == {"method": "telegram_message", "window": "17:00-20:00"}
    assert req["contact"] == {"method": "gasha"}
    assert req["abuse_summary"]["threat"] == 1 and req["abuse_summary"]["blackmail"] == 1
    assert req["consent"] == {"referral": True, "evidence": True} and req["evidence_shared"]
    assert req["evidence"] == "yes"
    assert re.fullmatch(r"GSH-[A-Z0-9]{8}", req["ref"])
    pdf = server.store.get_evidence(req["ref"])
    assert pdf.startswith(b"%PDF-") and "5000 birr" in _pdf_text(pdf)
    final = h.bot.bodies()[-1]
    assert req["ref"] in final and text("support.evidence_shared", "en") in final
    assert h.app.bot_data[gm.ROUTES].get(req["ref"]).chat_id == CHAT
    assert h.session.checkin is None
    assert "📎 evidence for " + req["ref"] in out.getvalue()
    listed = httpx.get(f"{url}/api/requests").json()["requests"]
    assert listed[0]["evidence"] == "yes"
    assert httpx.get(f"{url}/api/requests/{req['ref']}/evidence").content == pdf


def test_checkin_no_danger_no_evidence_consent(dashboard):
    server, url, _ = dashboard
    h = Harness(dashboard=url, lang="am")
    h.unlock_and_forward(THREAT)
    h.checkin_to_consent(danger="no")
    assert text("support.danger_now", "am") not in [e[0] for e in h.edits]
    h.press("sup:c1:yes")
    h.press("sup:c2:no")
    (req,) = server.store.all()
    assert req["urgency"] == "soon" and req["consent"]["evidence"] is False
    assert req["evidence_shared"] is False and req["evidence"] == "no"
    assert server.store.get_evidence(req["ref"]) is None
    assert req["ref"] in h.bot.bodies()[-1]
    assert text("support.sent", "am", ref=req["ref"], how=text("support.how.gasha", "am"),
                window=text("support.window.morning", "am")) == h.bot.bodies()[-1]


def test_no_evidence_skips_second_consent(dashboard):
    server, url, _ = dashboard
    h = Harness(dashboard=url)
    h.message(SECRET)
    h.checkin_to_consent()
    h.press("sup:c1:yes")
    (req,) = server.store.all()
    assert req["consent"]["evidence"] is False and req["abuse_summary"] == {"severity": "none"}


DECLINE_AT = ["danger", "need", "method", "window", "c1", "c2"]


@pytest.mark.parametrize("step", DECLINE_AT)
def test_declining_at_each_step_sends_nothing(dashboard, step):
    server, url, _ = dashboard
    h = Harness(dashboard=url)
    h.unlock_and_forward(THREAT)
    answers = [("danger", "sup:danger:no"), ("need", "sup:need:legal"),
               ("method", "sup:method:gasha"), ("window", "sup:window:afternoon"),
               ("c1", "sup:c1:yes")]
    h.press(support.ACT_SUPPORT)
    for name, data in answers:
        if name == step:
            break
        h.press(data)
    h.press("sup:c1:no" if step == "c1" else support.STOP)
    assert server.store.all() == []
    assert h.edits[-1][0] == text("support.declined", "en")
    assert h.session.checkin is None and len(h.app.bot_data[gm.ROUTES]) == 0


def test_stale_and_out_of_order_buttons():
    h = Harness()
    h.unlock_and_forward(THREAT)
    q = h.press("sup:need:legal")  # no check-in yet
    assert q.toasts == [text("actions.expired", "en")]
    h.press(support.ACT_SUPPORT)
    q = h.press("sup:window:morning")  # wrong step
    assert q.toasts == [text("actions.expired", "en")] and h.session.checkin.step == support.DANGER
    q = h.press(support.RETRY)  # nothing failed
    assert q.toasts == [text("actions.expired", "en")]


# ---------- dashboard down / upload fails ----------

def test_dashboard_down_keeps_answers_and_retry_works(dashboard):
    server, url, _ = dashboard
    h = Harness(dashboard="http://127.0.0.1:9")  # nothing listens there
    h.unlock_and_forward(THREAT)
    h.checkin_to_consent(danger="yes")
    h.press("sup:c1:yes")
    h.press("sup:c2:no")
    down = h.bot.bodies()[-1]
    assert down == text("support.down", "en") and "7711" in down and "991" in down
    assert callbacks(h.last_markup()) == [support.RETRY, support.STOP]
    c = h.session.checkin
    assert c.step == support.FAILED and c.request["urgency"] == "immediate"
    ref = c.request["ref"]
    assert len(h.app.bot_data[gm.ROUTES]) == 0
    # The dashboard is back: Try again sends the same request (same ref).
    h.app.bot_data[gm.REFERRAL]["base_url"] = url
    h.press(support.RETRY)
    (req,) = server.store.all()
    assert req["ref"] == ref and req["need"] == "protection"
    assert ref in h.bot.bodies()[-1] and h.session.checkin is None


def test_dashboard_down_then_stop_sends_nothing():
    h = Harness()
    h.unlock_and_forward(THREAT)
    h.checkin_to_consent()
    h.press("sup:c1:yes")
    h.press("sup:c2:no")
    h.press(support.STOP)
    assert h.edits[-1][0] == text("support.declined", "en") and h.session.checkin is None


def test_dashboard_rejects_is_told_kindly():
    transport = httpx.MockTransport(lambda r: httpx.Response(400, json={"ok": False, "errors": ["x"]}))
    h = Harness(dashboard="http://dash", transport=transport)
    h.unlock_and_forward(THREAT)
    h.checkin_to_consent()
    h.press("sup:c1:yes")
    h.press("sup:c2:no")
    assert h.bot.bodies()[-1] == text("support.down", "en")


def test_upload_fails_referral_still_counts():
    posted = []

    def handler(request):
        if request.url.path.endswith("/evidence"):
            return httpx.Response(503)
        posted.append(request)
        return httpx.Response(201, json={"ok": True})
    h = Harness(dashboard="http://dash", transport=httpx.MockTransport(handler))
    h.unlock_and_forward(THREAT)
    h.checkin_to_consent()
    h.press("sup:c1:yes")
    h.press("sup:c2:yes")
    final = h.bot.bodies()[-1]
    assert len(posted) == 1
    assert text("support.evidence_failed", "en") in final
    ref = re.search(r"GSH-[A-Z0-9]{8}", final).group(0)
    assert h.app.bot_data[gm.ROUTES].get(ref) is not None  # the referral counts


def test_upload_evidence_client(dashboard):
    server, url, _ = dashboard
    req = referral.build_request([classify(THREAT)], "legal", "soon", "08:00-12:00",
                                 referral_consent=True, evidence_consent=True, evidence_shared=True)
    run(referral.send_request(req, url))
    pdf = build_pdf([ReportItem(datetime.now(timezone.utc), THREAT, classify(THREAT))])
    assert run(referral.upload_evidence(req["ref"], pdf, url))["ok"]
    assert server.store.get_evidence(req["ref"]) == pdf
    with pytest.raises(referral.ReferralError) as e:  # unknown ref: 404, not retried
        run(referral.upload_evidence("GSH-NOPE0000", pdf, url, backoff=0))
    assert e.value.status == 404
    r = httpx.post(f"{url}/api/requests/{req['ref']}/evidence", files={"other": ("a", b"x")})
    assert r.status_code == 400
    r = httpx.post(f"{url}/api/requests/{req['ref']}/evidence", files={"file": ("a.pdf", b"nope")})
    assert r.status_code == 400


def test_upload_retries_5xx():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503) if len(calls) < 3 else httpx.Response(201, json={"ok": True})
    out = run(referral.upload_evidence("GSH-ABCD1234", b"%PDF-1.4", "http://dash",
                                       transport=httpx.MockTransport(handler), backoff=0))
    assert out["ok"] and len(calls) == 3
    assert b'name="file"' in calls[0].content


# ---------- caseworker messages ----------

def _referred(dashboard_url, lang="en"):
    h = Harness(dashboard=dashboard_url, lang=lang)
    h.unlock_and_forward(THREAT)
    h.checkin_to_consent()
    h.press("sup:c1:yes")
    h.press("sup:c2:no")
    ref = re.search(r"GSH-[A-Z0-9]{8}", h.bot.bodies()[-1]).group(0)
    return h, ref


@pytest.mark.parametrize("lang", LANGS)
def test_caseworker_message_delivered_in_her_language(dashboard, lang):
    _, url, _ = dashboard
    h, ref = _referred(url, lang)
    n = len(h.bot.sent)
    assert run(gm.deliver_caseworker_message(h.app, ref, "Hello, I can call at 10:00.")) is True
    chat, body, _ = h.bot.sent[n]
    assert chat == CHAT
    assert body == text("caseworker_message", lang, ref=ref, text="Hello, I can call at 10:00.")
    assert 500 + n + 1 in h.session.message_ids  # deleted by /clear too


def test_caseworker_message_unknown_expired_or_cleared(dashboard):
    _, url, _ = dashboard
    h, ref = _referred(url)
    assert run(gm.deliver_caseworker_message(h.app, "GSH-UNKNOWN1", "hi")) is False
    h.message("/clear")  # not a command here: clear via the button
    h.press(support.ACT_CLEAR)
    assert run(gm.deliver_caseworker_message(h.app, ref, "hi")) is False

    clock = [0.0]
    routes = support.RefRoutes(clock=lambda: clock[0])
    routes.add("GSH-OLD00000", CHAT, "en")
    h.app.bot_data[gm.ROUTES] = routes
    clock[0] = support.REF_TTL + 1
    assert run(gm.deliver_caseworker_message(h.app, "GSH-OLD00000", "hi")) is False
    assert len(routes) == 0


def test_ref_routes_expire_sweep():
    clock = [0.0]
    r = support.RefRoutes(ttl=10, clock=lambda: clock[0])
    r.add("GSH-A0000000", 1, "en")
    r.add("GSH-B0000000", 2, "am")
    clock[0] = 5
    r.add("GSH-C0000000", 1, "en")
    clock[0] = 11
    assert sorted(r.expire()) == ["GSH-A0000000", "GSH-B0000000"]
    assert r.remove_chat(1) == ["GSH-C0000000"] and len(r) == 0


def test_referral_never_contains_message_text(dashboard):
    server, url, _ = dashboard
    _referred(url)
    assert "kill" not in str(server.store.all())
