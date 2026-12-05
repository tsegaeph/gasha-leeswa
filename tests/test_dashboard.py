"""Caseworker dashboard (Task D, part 2): auth on pages, API token, CSRF,
encryption, contact reveal audit, contact deleted on close, evidence
deletion and expiry, status workflow, message delivery through Gasha, and
Gasha -> dashboard end to end. Fictional data only."""

import re
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from dashboard import demo
from dashboard.app import Settings, create_app, in_window, load_directory, port_from_url
from dashboard.store import EAT, CaseError, CaseStore
from gasha import main as gm
from gasha import referral, support
from shared.content import get, text
from tests.test_gasha_flow import CHAT, THREAT, Harness, run
from tests.test_m5 import _request

TOKEN = "test-api-token"
USERS = "almaz:pw-one,tigist:pw-two"
PHONE = "+251911000123"
PDF = b"%PDF-1.4 fictional evidence"


class Clock:
    def __init__(self, at=datetime(2026, 12, 5, 9, 30, tzinfo=EAT)):
        self.now = at

    def __call__(self):
        return self.now


class Mono:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def phone_request(ref="GSH-PHONE001", evidence=True, **kw):
    req = _request(ref=ref, evidence_consent=evidence, evidence_shared=evidence, **kw)
    req["safe_contact"] = {"method": "callback", "window": "08:00-12:00"}
    req["contact"] = {"method": "phone", "value": PHONE}
    return req


class Dash:
    """A dashboard app with fake clocks, a fake Gasha delivery and helpers."""

    def __init__(self, deliver="ok", demo_=False, api_token=TOKEN):
        self.clock, self.mono = Clock(), Mono()
        self.delivered = []

        async def fake_deliver(ref, body):
            self.delivered.append((ref, body))
            return deliver == "ok"
        self.store = CaseStore(clock=self.clock)
        self.app = create_app(Settings(users=USERS, api_token=api_token, demo=demo_), store=self.store,
                              deliver=fake_deliver if deliver else None, clock=self.clock,
                              session_clock=self.mono)
        self.c = TestClient(self.app)
        self.csrf = None

    def api(self, req):
        return self.c.post("/api/requests", json=req, headers={"Authorization": f"Bearer {TOKEN}"})

    def upload(self, ref, pdf=PDF, token=TOKEN):
        return self.c.post(f"/api/requests/{ref}/evidence", files={"file": ("e.pdf", pdf, "application/pdf")},
                           headers={"Authorization": f"Bearer {token}"} if token else {})

    def login(self, user="almaz", pw="pw-one"):
        r = self.c.get("/login")
        pre = re.search(r'name="csrf" value="([^"]+)"', r.text).group(1)
        r = self.c.post("/login", data={"username": user, "password": pw, "csrf": pre},
                        follow_redirects=False)
        if r.status_code == 303:
            self.csrf = re.search(r'name="csrf" value="([^"]+)"', self.c.get("/").text).group(1)
        return r

    def post(self, path, csrf=True, **data):
        if csrf:
            data["csrf"] = self.csrf
        return self.c.post(path, data=data, follow_redirects=False)

    def page(self, ref):
        return self.c.get(f"/cases/{ref}").text

    def audit(self, ref):
        return [(e.who, e.action) for e in self.store.get(ref).audit]


@pytest.fixture
def d():
    return Dash()


# ---------- auth on pages ----------

@pytest.mark.parametrize("path", ["/", "/cases/GSH-PHONE001", "/cases/GSH-PHONE001/evidence"])
def test_pages_need_login(d, path):
    d.api(phone_request())
    r = d.c.get(path, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")


def test_queue_refresh_needs_login(d):
    assert d.c.get("/queue/rows").status_code == 401


@pytest.mark.parametrize("path", ["/cases/GSH-PHONE001/assign", "/cases/GSH-PHONE001/reveal",
                                  "/cases/GSH-PHONE001/status", "/cases/GSH-PHONE001/message",
                                  "/cases/GSH-PHONE001/evidence/delete"])
def test_actions_need_login(d, path):
    d.api(phone_request())
    r = d.c.post(path, data={"csrf": "x"}, follow_redirects=False)
    assert r.status_code == 303 and "/login" in r.headers["location"]
    assert d.audit("GSH-PHONE001") == [("system", "received")]


def test_login_cookie_flags_and_wrong_password(d):
    assert d.login(pw="nope").status_code == 401
    r = d.login()
    assert r.status_code == 303
    cookie = r.headers["set-cookie"]
    assert "gl_session=" in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie.replace("Strict", "strict")
    assert d.c.get("/").status_code == 200


def test_unknown_user_and_lockout(d):
    assert d.login(user="nobody", pw="x").status_code == 401
    for _ in range(5):
        d.login(pw="wrong")
    r = d.login()  # right password, but locked for 5 minutes
    assert r.status_code == 401 and text("dashboard.errors.locked", "en") in r.text
    d.mono.t += 301
    assert d.login().status_code == 303


def test_passwords_are_hashed():
    from dashboard.auth import Users
    u = Users(USERS)
    assert sorted(u.names()) == ["almaz", "tigist"]
    assert "pw-one" not in repr(vars(u)) and u.verify("almaz", "pw-one") and not u.verify("almaz", "pw-two")


def test_login_needs_csrf(d):
    r = d.c.post("/login", data={"username": "almaz", "password": "pw-one", "csrf": "forged"},
                 follow_redirects=False)
    assert r.status_code == 403


def test_idle_logout_after_30_minutes_and_refresh_does_not_keep_alive(d):
    d.login()
    d.mono.t += 29 * 60
    assert d.c.get("/queue/rows").status_code == 200  # auto-refresh: does not count as activity
    d.mono.t += 2 * 60
    assert d.c.get("/queue/rows").status_code == 401
    r = d.c.get("/", follow_redirects=False)
    assert r.headers["location"] == "/login?expired=1"


def test_activity_keeps_session(d):
    d.login()
    for _ in range(3):
        d.mono.t += 20 * 60
        assert d.c.get("/", follow_redirects=False).status_code == 200


def test_logout(d):
    d.login()
    assert d.post("/logout", csrf=False).status_code == 403  # CSRF
    r = d.post("/logout")
    assert r.status_code == 303 and d.c.get("/", follow_redirects=False).status_code == 303


# ---------- CSRF ----------

@pytest.mark.parametrize("path,data", [
    ("/cases/GSH-PHONE001/assign", {}),
    ("/cases/GSH-PHONE001/reveal", {}),
    ("/cases/GSH-PHONE001/status", {"status": "accepted", "note": "ok"}),
    ("/cases/GSH-PHONE001/message", {"text": "hi"}),
    ("/cases/GSH-PHONE001/evidence/delete", {}),
])
def test_case_forms_need_csrf(d, path, data):
    d.api(phone_request())
    d.upload("GSH-PHONE001")
    d.login()
    d.post("/cases/GSH-PHONE001/assign")
    before = d.audit("GSH-PHONE001")
    r = d.c.post(path, data={**data, "csrf": "forged"}, follow_redirects=False)
    assert r.status_code == 403
    assert d.audit("GSH-PHONE001") == before and d.delivered == []


# ---------- API ----------

def test_api_needs_token(d):
    req = phone_request()
    assert d.c.post("/api/requests", json=req).status_code == 401
    assert d.c.post("/api/requests", json=req, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert d.c.get("/api/requests").status_code == 401
    assert d.upload("GSH-PHONE001", token=None).status_code == 401
    assert d.store.all() == []


def test_api_without_configured_token_refuses_everything():
    d = Dash(api_token=None)
    assert d.api(phone_request()).status_code == 401


def test_api_create_duplicate_invalid(d):
    r = d.api(phone_request())
    assert r.status_code == 201 and r.json() == {"ok": True, "ref": "GSH-PHONE001"}
    r = d.api(phone_request())
    assert r.status_code == 200 and r.json()["duplicate"] is True
    bad = phone_request(ref="GSH-BAD00001")
    bad["need"] = "call 0911000123"
    r = d.api(bad)
    assert r.status_code == 400 and any("outside contact" in e for e in r.json()["errors"])
    assert len(d.store.all()) == 1


def test_api_list_hides_contact(d):
    d.api(phone_request())
    r = d.c.get("/api/requests", headers={"Authorization": f"Bearer {TOKEN}"})
    (case,) = r.json()["requests"]
    assert case["contact"] == {"method": "phone", "masked": "09••••••23"}
    assert "911000123" not in r.text and case["status"] == "new"


def test_api_evidence_rules(d):
    assert d.upload("GSH-NOPE0001").status_code == 404
    d.api(phone_request(ref="GSH-NOEV0001", evidence=False))
    assert d.upload("GSH-NOEV0001").status_code == 403  # no evidence consent
    d.api(phone_request())
    assert d.upload("GSH-PHONE001", pdf=b"not a pdf").status_code == 400
    r = d.c.post("/api/requests/GSH-PHONE001/evidence", files={"other": ("a", b"x")},
                 headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 400
    r = d.upload("GSH-PHONE001")
    assert r.status_code == 201 and r.json()["bytes"] == len(PDF)


# ---------- encryption ----------

def test_contact_and_evidence_encrypted_in_memory(d):
    d.api(phone_request())
    d.upload("GSH-PHONE001")
    case = d.store.get("GSH-PHONE001")
    assert b"911000123" not in case._contact and PDF not in case._evidence
    assert d.store.fernet.decrypt(case._contact).decode() == PHONE
    assert d.store.fernet.decrypt(case._evidence) == PDF
    assert "911000123" not in repr(case)


def test_fernet_key_from_settings():
    from cryptography.fernet import Fernet
    key = Fernet.generate_key()
    store = CaseStore(key)
    store.add(phone_request())
    assert Fernet(key).decrypt(store.get("GSH-PHONE001")._contact).decode() == PHONE


# ---------- contact: masked, reveal audit, deleted on close ----------

def test_contact_masked_until_assigned_reveal(d):
    d.api(phone_request())
    d.login()
    page = d.page("GSH-PHONE001")
    assert "09••••••23" in page and "911000123" not in page
    assert text("dashboard.case.only_window", "en", window="08:00-12:00") in page
    r = d.post("/cases/GSH-PHONE001/reveal")  # not assigned yet
    assert r.status_code == 303 and "contact_revealed" not in str(d.audit("GSH-PHONE001"))
    d.post("/cases/GSH-PHONE001/assign")
    r = d.post("/cases/GSH-PHONE001/reveal")
    assert r.status_code == 200 and PHONE in r.text
    assert ("almaz", "contact_revealed") in d.audit("GSH-PHONE001")
    assert PHONE not in d.page("GSH-PHONE001")  # not kept on the page


def test_other_caseworker_cannot_reveal(d):
    d.api(phone_request())
    d.store.assign("GSH-PHONE001", "tigist")
    with pytest.raises(CaseError):
        d.store.reveal_contact("GSH-PHONE001", "almaz")


def test_username_contact_masked():
    store = CaseStore()
    req = _request(ref="GSH-USER0001")
    req["contact"] = {"method": "username", "value": "@demo_user_a"}
    store.add(req)
    assert store.get("GSH-USER0001").contact_masked == "@de•••"


def test_contact_deleted_on_close(d):
    d.api(phone_request())
    d.login()
    d.post("/cases/GSH-PHONE001/assign")
    d.post("/cases/GSH-PHONE001/status", status="closed", note="She is safe, no further support needed.")
    case = d.store.get("GSH-PHONE001")
    assert case.status == "closed" and case._contact is None and not case.has_contact
    assert ("system", "contact_deleted_closed") in d.audit("GSH-PHONE001")
    assert text("dashboard.case.contact_deleted", "en") in d.page("GSH-PHONE001")
    with pytest.raises(CaseError):
        d.store.reveal_contact("GSH-PHONE001", "almaz")


# ---------- evidence ----------

def test_evidence_view_download_delete(d):
    d.api(phone_request())
    d.upload("GSH-PHONE001")
    d.login()
    r = d.c.get("/cases/GSH-PHONE001/evidence")
    assert r.status_code == 200 and r.content == PDF and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("inline")
    r = d.c.get("/cases/GSH-PHONE001/evidence?download=1")
    assert r.headers["content-disposition"].startswith("attachment")
    d.post("/cases/GSH-PHONE001/evidence/delete")
    assert not d.store.get("GSH-PHONE001").has_evidence
    assert d.c.get("/cases/GSH-PHONE001/evidence").status_code == 404
    assert [a for _, a in d.audit("GSH-PHONE001")][-3:] == ["evidence_viewed", "evidence_downloaded",
                                                             "evidence_deleted"]


def test_evidence_not_shown_without_consent(d):
    d.api(phone_request(ref="GSH-NOEV0001", evidence=False))
    d.login()
    assert d.c.get("/cases/GSH-NOEV0001/evidence").status_code == 404
    assert text("dashboard.evidence.not_consented", "en") in d.page("GSH-NOEV0001")


def test_evidence_auto_deleted_after_30_days(d):
    d.api(phone_request())
    d.upload("GSH-PHONE001")
    d.clock.now += timedelta(days=29, hours=23)
    assert d.store.sweep() == []
    d.clock.now += timedelta(hours=1)
    assert d.store.sweep() == ["GSH-PHONE001"]
    case = d.store.get("GSH-PHONE001")
    assert not case.has_evidence and case.evidence_gone == "expired"
    assert ("system", "evidence_expired") in d.audit("GSH-PHONE001")


# ---------- status workflow ----------

def test_status_workflow(d):
    d.api(phone_request())
    d.login()
    d.post("/cases/GSH-PHONE001/status", status="accepted", note="x")  # not assigned
    assert d.store.get("GSH-PHONE001").status == "new"
    d.post("/cases/GSH-PHONE001/assign")
    d.post("/cases/GSH-PHONE001/status", status="contacted", note="skip")  # must go one step
    d.post("/cases/GSH-PHONE001/status", status="accepted", note="")  # note required
    d.post("/cases/GSH-PHONE001/status", status="accepted", note="call me on 0911 000 123")  # identifying
    assert d.store.get("GSH-PHONE001").status == "new"
    for status in ("accepted", "contacted", "in_progress", "follow_up", "closed"):
        d.post("/cases/GSH-PHONE001/status", status=status, note=f"Moved on ({status}).")
        assert d.store.get("GSH-PHONE001").status == status
    notes = [e.detail for e in d.store.get("GSH-PHONE001").audit if e.action == "status"]
    assert notes[0] == "new → accepted: Moved on (accepted)." and len(notes) == 5
    assert d.store.get("GSH-PHONE001").next_statuses() == []


def test_note_reminder_shown_and_identifying_note_explained(d):
    d.api(phone_request())
    d.login()
    d.post("/cases/GSH-PHONE001/assign")
    page = d.page("GSH-PHONE001")
    assert text("dashboard.case.note_reminder", "en") in page
    d.post("/cases/GSH-PHONE001/status", status="accepted", note="her handle is @demo_user_a")
    assert text("dashboard.errors.note_identifying", "en") in d.page("GSH-PHONE001")


def test_close_from_any_open_status():
    store = CaseStore()
    store.add(phone_request())
    store.assign("GSH-PHONE001", "almaz")
    assert store.get("GSH-PHONE001").next_statuses() == ["accepted", "closed"]
    store.set_status("GSH-PHONE001", "almaz", "closed", "Duplicate request.")
    assert store.get("GSH-PHONE001").status == "closed"


# ---------- queue ----------

def test_queue_sorted_filtered_and_counted(d):
    d.api({**_request(ref="GSH-SOON0001", urgency="soon")})
    d.clock.now += timedelta(minutes=5)
    d.api({**_request(ref="GSH-IMME0001", urgency="immediate", need="legal")})
    d.clock.now += timedelta(minutes=5)
    d.api({**_request(ref="GSH-IMME0002", urgency="immediate")})
    assert [c.ref for c in d.store.query()] == ["GSH-IMME0001", "GSH-IMME0002", "GSH-SOON0001"]
    assert [c.ref for c in d.store.query(need="legal")] == ["GSH-IMME0001"]
    assert [c.ref for c in d.store.query(ref="soon0")] == ["GSH-SOON0001"]
    d.login()
    page = d.c.get("/?urgency=immediate").text
    assert "GSH-IMME0001" in page and "GSH-SOON0001" not in page
    rows = d.c.get("/queue/rows").json()
    assert rows["counts"] == {"new": 3, "in_progress": 0, "closed": 0}
    assert rows["refs"][0] == "GSH-IMME0001" and "urg-immediate" in rows["rows"]


# ---------- message her through Gasha ----------

def test_message_delivered_and_audited(d):
    d.api(phone_request())
    d.login()
    d.post("/cases/GSH-PHONE001/message", text="Hello")  # not assigned
    assert d.delivered == []
    d.post("/cases/GSH-PHONE001/assign")
    hello = text("dashboard.message_templates.hello", "en")
    assert hello in d.page("GSH-PHONE001")  # ready template offered
    d.post("/cases/GSH-PHONE001/message", text=hello)
    assert d.delivered == [("GSH-PHONE001", hello)]
    assert ("almaz", "message_delivered") in d.audit("GSH-PHONE001")
    assert text("dashboard.flash.delivered", "en") in d.page("GSH-PHONE001")
    assert hello not in str([e.detail for e in d.store.get("GSH-PHONE001").audit])  # text not kept


def test_message_failed_shown():
    d = Dash(deliver="fail")
    d.api(phone_request())
    d.login()
    d.post("/cases/GSH-PHONE001/assign")
    d.post("/cases/GSH-PHONE001/message", text="Hello")
    assert ("almaz", "message_failed") in d.audit("GSH-PHONE001")
    assert text("dashboard.flash.failed", "en") in d.page("GSH-PHONE001")


def test_message_without_gasha():
    d = Dash(deliver=None)
    d.api(phone_request())
    d.login()
    d.post("/cases/GSH-PHONE001/assign")
    d.post("/cases/GSH-PHONE001/message", text="Hello")
    assert text("dashboard.errors.gasha_offline", "en") in d.page("GSH-PHONE001")


def test_message_outside_window_needs_confirmation(d):
    d.api(phone_request())  # window 08:00-12:00
    d.clock.now = datetime(2026, 12, 5, 21, 0, tzinfo=EAT)
    d.login()
    d.post("/cases/GSH-PHONE001/assign")
    page = d.page("GSH-PHONE001")
    assert text("dashboard.case.outside_now", "en") in page
    d.post("/cases/GSH-PHONE001/message", text="Hello")
    assert d.delivered == []
    d.post("/cases/GSH-PHONE001/message", text="Hello", confirm_outside="1")
    assert d.delivered == [("GSH-PHONE001", "Hello")]


def test_in_window():
    at = lambda h, m=0: datetime(2026, 12, 5, h, m, tzinfo=EAT)  # noqa: E731
    assert in_window("08:00-12:00", at(8)) and in_window("08:00-12:00", at(11, 59))
    assert not in_window("08:00-12:00", at(12)) and not in_window("17:00-20:00", at(7))
    assert in_window("08:00-12:00", datetime(2026, 12, 5, 6, 0).astimezone(EAT).replace(hour=9))


# ---------- Gasha -> dashboard -> Gasha ----------

def test_gasha_referral_to_dashboard_and_reply(d):
    transport = httpx.ASGITransport(app=d.app)
    h = Harness(dashboard="http://dashboard", transport=transport)
    h.app.bot_data[gm.REFERRAL]["api_token"] = TOKEN
    h.unlock_and_forward(THREAT)
    h.press(support.ACT_SUPPORT)
    h.press("sup:danger:yes")
    h.press("sup:need:protection")
    h.press("sup:method:phone")
    h.press("sup:psafe:yes")
    h.message("0911 000 123", message_id=77)
    h.press("sup:window:morning")
    h.press("sup:c1:yes")
    h.press("sup:c2:yes")
    ref = re.search(r"GSH-[A-Z0-9]{8}", h.bot.bodies()[-1]).group(0)
    case = d.store.get(ref)
    assert case.urgency == "immediate" and case.contact_method == "phone" and case.has_evidence
    assert d.store.fernet.decrypt(case._contact).decode() == PHONE

    async def deliver(r, body):
        return await gm.deliver_caseworker_message(h.app, r, body)
    d.app.state.dash.deliver = deliver
    d.login()
    d.post(f"/cases/{ref}/assign")
    d.post(f"/cases/{ref}/message", text="Hello, are you safe to talk now?", confirm_outside="1")
    assert h.bot.bodies()[-1] == text("caseworker_message", "en", ref=ref, text="Hello, are you safe to talk now?")
    # She clears the chat: the next message fails.
    h.press(support.ACT_CLEAR)
    d.post(f"/cases/{ref}/message", text="Hello again", confirm_outside="1")
    assert [a for _, a in d.audit(ref)][-1] == "message_failed"


def test_referral_client_sends_token():
    seen = []

    def handler(request):
        seen.append(request.headers.get("authorization"))
        return httpx.Response(201, json={"ok": True})
    t = httpx.MockTransport(handler)
    run(referral.send_request(_request(), "http://dash", transport=t, api_token="abc"))
    run(referral.upload_evidence("GSH-0042", PDF, "http://dash", transport=t, api_token="abc"))
    assert seen == ["Bearer abc", "Bearer abc"]


def test_referral_token_from_env(monkeypatch):
    monkeypatch.setenv("DASHBOARD_API_TOKEN", "from-env")
    assert referral.api_token() == "from-env"
    monkeypatch.setenv("DASHBOARD_API_TOKEN", "replace-with-long-random-token")
    assert referral.api_token() is None


# ---------- demo, directory, language, headers ----------

def test_demo_seed_is_fictional():
    d = Dash(demo_=True)
    assert sorted(c.ref for c in d.store.all()) == list(demo.DEMO_REFS)
    values = [d.store.fernet.decrypt(c._contact).decode() for c in d.store.all() if c._contact]
    assert all(v.startswith("+251911000") or v.startswith("@demo_") for v in values)
    assert d.store.counts() == {"new": 1, "in_progress": 1, "closed": 1}
    assert d.store.get("GSH-DEMO0001").has_evidence


def test_directory_never_autofilled():
    entries = {c["id"]: c for c in load_directory()}
    assert entries["ewla"]["phone"] == "7711" and entries["police"]["phone"] == "991"
    assert entries["health"]["phone"] == "" and entries["shelter"]["phone"] == ""


def test_directory_and_language_toggle(d):
    d.login()
    page = d.c.get("/").text
    assert "7711" in page and "991" in page and text("dashboard.directory.not_set", "en") in page
    r = d.c.get("/lang/am?next=//evil.example/x", follow_redirects=False)
    assert r.headers["location"] == "/"
    d.c.get("/lang/am?next=/")
    assert text("dashboard.queue.title", "am") in d.c.get("/").text


def test_security_headers_and_local_assets(d):
    r = d.c.get("/login")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"
    assert "http://" not in r.text and "https://" not in r.text  # no CDN
    assert d.c.get("/fonts/NotoSansEthiopic-Regular.ttf").status_code == 200
    assert d.c.get("/fonts/..%2F..%2F.env").status_code == 404
    css = d.c.get("/static/style.css").text
    assert "http" not in css.replace("/fonts/", "")


def test_dashboard_text_in_both_languages():
    assert set(get("dashboard", "am")) == set(get("dashboard", "en"))
    assert list(get("dashboard.message_templates", "en")) == list(get("dashboard.message_templates", "am"))


def test_port_from_url():
    assert port_from_url("http://localhost:8001") == 8001
    assert port_from_url("http://localhost") == 8001


def test_telemetry_off(d):
    t = d.app._telemetry
    assert not any(t[k] for k in ("tracing", "metrics", "logs", "operation_spans", "auto_configure"))
