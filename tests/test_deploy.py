"""Deploy settings (Render): bind address, PORT -> DASHBOARD_URL default,
RUN_BOTS, /healthz, security headers, Secure cookies, Telegram Conflict
message, runtime-only requirements. Fictional data only."""

import asyncio
import logging
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from telegram.error import Conflict

import run_all
from dashboard.app import Settings, create_app, listen_address, uvicorn_options
from gasha import referral
from shared.botutil import CONFLICT_MESSAGE, make_error_handler, make_polling_error_callback
from tests.test_dashboard import TOKEN, USERS, Dash, phone_request

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def no_port(monkeypatch):
    monkeypatch.delenv("PORT", raising=False)
    monkeypatch.delenv("DASHBOARD_URL", raising=False)


def test_listen_address_local(no_port):
    assert listen_address("http://localhost:8001") == ("127.0.0.1", 8001)
    assert uvicorn_options() == {"proxy_headers": True}


def test_listen_address_render(no_port, monkeypatch):
    monkeypatch.setenv("PORT", "10000")
    assert listen_address("http://localhost:8001") == ("0.0.0.0", 10000)
    assert uvicorn_options() == {"proxy_headers": True, "forwarded_allow_ips": "*"}


def test_gasha_dashboard_url_follows_port(no_port, monkeypatch):
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: None)
    assert referral.dashboard_url() == "http://localhost:8001"
    monkeypatch.setenv("PORT", "10000")
    assert referral.dashboard_url() == "http://127.0.0.1:10000"
    monkeypatch.setenv("DASHBOARD_URL", "http://example.test:9000/")
    assert referral.dashboard_url() == "http://example.test:9000"


def test_run_bots_flag(monkeypatch):
    monkeypatch.delenv("RUN_BOTS", raising=False)
    assert run_all.run_bots()
    monkeypatch.setenv("RUN_BOTS", "0")
    assert not run_all.run_bots()
    monkeypatch.setenv("RUN_BOTS", "1")
    assert run_all.run_bots()


def test_healthz_needs_no_login_and_shows_no_data():
    d = Dash()
    d.api(phone_request())
    r = d.c.get("/healthz")
    assert r.status_code == 200 and r.text == "ok"
    assert "GSH-" not in r.text


def test_security_headers_on_pages_and_case():
    d = Dash()
    d.api(phone_request())
    d.login()
    for path in ("/login", "/", "/cases/GSH-PHONE001", "/healthz"):
        r = d.c.get(path)
        assert r.headers["x-frame-options"] == "DENY", path
        csp = r.headers["content-security-policy"]
        assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
        assert "http" not in csp  # self only, no outside sources
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["referrer-policy"] == "no-referrer"
        assert r.headers["cache-control"] == "no-store"


def test_evidence_pdf_only_framed_by_own_page():
    d = Dash()
    d.api(phone_request())
    d.upload("GSH-PHONE001")
    d.login()
    d.post("/cases/GSH-PHONE001/assign")
    r = d.c.get("/cases/GSH-PHONE001/evidence")
    assert r.status_code == 200
    assert r.headers["x-frame-options"] == "SAMEORIGIN"
    assert "frame-ancestors 'self'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"


def test_secure_cookies_flag():
    plain = Dash()
    assert "secure" not in plain.c.get("/login").headers["set-cookie"].lower()
    app = create_app(Settings(users=USERS, api_token=TOKEN, secure_cookies=True))
    c = TestClient(app)
    r = c.get("/login")
    assert re.search(r";\s*secure", r.headers["set-cookie"], re.I)


def test_conflict_is_explained(caplog):
    caplog.set_level(logging.ERROR)
    log = logging.getLogger("test.conflict")
    make_polling_error_callback(log)(Conflict("terminated by other getUpdates request"))
    ctx = SimpleNamespace(error=Conflict("terminated by other getUpdates request"))
    asyncio.run(make_error_handler(log)(None, ctx))
    assert caplog.text.count(CONFLICT_MESSAGE) == 2
    assert "Another copy of this bot is running with the same token — stop it." == CONFLICT_MESSAGE


def test_deploy_requirements_are_runtime_only():
    names = {re.split(r"[<>=\s#\[]", line.strip())[0].lower()
             for line in (ROOT / "requirements-deploy.txt").read_text().splitlines()
             if line.strip() and not line.lstrip().startswith("#")}
    assert {"python-telegram-bot", "scikit-learn", "fastapi", "uvicorn", "reportlab"} <= names
    assert not names & {"torch", "transformers", "datasets", "pandas", "pytest", "pypdf", "jupyter"}


def test_python_version_pinned():
    assert (ROOT / ".python-version").read_text().strip() == "3.11.9"
