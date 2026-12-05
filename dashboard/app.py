"""Caseworker dashboard: FastAPI + Jinja2, plain CSS/JS, no build step, no
CDN (fonts from assets/fonts), works offline. Memory only.

Run inside run_all (same asyncio loop as the bots, so "Message her through
Gasha" calls gasha.main.deliver_caseworker_message) or alone:
python -m dashboard (then messages cannot be delivered).

API (the referral contract in AGENTS.md; header
"Authorization: Bearer <DASHBOARD_API_TOKEN>"):
  POST /api/requests                 201 new, 200 duplicate ref, 400 invalid
  POST /api/requests/<ref>/evidence  multipart "file" (PDF, max 10 MB)
  GET  /api/requests                 cases without contact details

Pages (login required; bilingual am/en): / (queue), /cases/<ref>.
GET /healthz: "ok", no login, no data (for the host's health check).

Hosting (Render): with PORT set it listens on 0.0.0.0:$PORT, else
127.0.0.1 on DASHBOARD_URL's port (8001). DASHBOARD_SECURE_COOKIES=1 marks
every cookie Secure (behind an HTTPS proxy).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, time as dtime
from pathlib import Path
from typing import Awaitable, Callable
from urllib.parse import urlencode

import yaml
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from dashboard import auth
from dashboard.store import EAT, STATUSES, URGENCY_ORDER, CaseError, CaseStore, max_count
from shared.content import LANGS, get, text
from shared.referral_schema import GBV_TYPES, NEEDS, REF_RE, validate

log = logging.getLogger("dashboard")

HERE = Path(__file__).resolve().parent
FONTS_DIR = HERE.parent / "assets" / "fonts"
FONTS = {"NotoSansEthiopic-Regular.ttf", "NotoSansEthiopic-Bold.ttf",
         "NotoSans-Regular.ttf", "NotoSans-Bold.ttf"}
DIRECTORY_FILE = HERE / "directory.yaml"
SESSION_COOKIE, PRE_COOKIE, LANG_COOKIE = "gl_session", "gl_pre", "gl_lang"
MAX_JSON = 64 * 1024
MAX_EVIDENCE = 10 * 1024 * 1024
MESSAGE_MAX = 1000
SWEEP_EVERY = 60  # seconds

Deliver = Callable[[str, str], Awaitable[bool]]

# Self only. Pages may not be framed by anyone (X-Frame-Options DENY); only the
# evidence PDF may be framed by the dashboard's own case page.
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
       "font-src 'self'; object-src 'self'; frame-src 'self'; frame-ancestors 'none'; "
       "base-uri 'none'; form-action 'self'")
EVIDENCE_CSP = "default-src 'none'; frame-ancestors 'self'; object-src 'self'"


# ---------- settings ----------

@dataclass
class Settings:
    users: str = ""  # DASHBOARD_USERS
    api_token: str | None = None  # DASHBOARD_API_TOKEN
    fernet_key: bytes | None = None  # FERNET_KEY
    demo: bool = False  # DASHBOARD_DEMO=1
    secure_cookies: bool = False  # DASHBOARD_SECURE_COOKIES=1
    idle_timeout: float = auth.IDLE_TIMEOUT


def _real(value: str | None) -> str | None:
    value = (value or "").strip()
    return value if value and not value.startswith("replace-with") else None


def settings_from_env() -> Settings:
    from dotenv import load_dotenv

    from shared.botutil import ENV_PATH

    load_dotenv(ENV_PATH)
    key = _real(os.getenv("FERNET_KEY"))
    return Settings(users=_real(os.getenv("DASHBOARD_USERS")) or "",
                    api_token=_real(os.getenv("DASHBOARD_API_TOKEN")),
                    fernet_key=key.encode() if key else None,
                    demo=(os.getenv("DASHBOARD_DEMO") or "").strip() == "1",
                    secure_cookies=(os.getenv("DASHBOARD_SECURE_COOKIES") or "").strip() == "1")


def port_from_url(url: str, default: int = 8001) -> int:
    """The port of DASHBOARD_URL (http://localhost:8001 -> 8001)."""
    from urllib.parse import urlsplit

    try:
        return urlsplit(url).port or default
    except ValueError:
        return default


def listen_address(url: str) -> tuple[str, int]:
    """(host, port) to serve on: 0.0.0.0:$PORT when PORT is set (Render),
    else 127.0.0.1 on DASHBOARD_URL's port."""
    port = (os.getenv("PORT") or "").strip()
    if port.isdigit():
        return "0.0.0.0", int(port)
    return "127.0.0.1", port_from_url(url)


def uvicorn_options() -> dict:
    """Trust X-Forwarded-Proto/For from the host's proxy. On Render (PORT set)
    the proxy's address is not fixed, and only the proxy can reach the app."""
    opts = {"proxy_headers": True}
    if (os.getenv("PORT") or "").strip():
        opts["forwarded_allow_ips"] = "*"
    return opts


def startup_warnings(settings: Settings) -> list[str]:
    out = []
    if not auth.parse_users(settings.users):
        out.append("DASHBOARD_USERS is not set: nobody can log in to the dashboard.")
    if not settings.api_token:
        out.append("DASHBOARD_API_TOKEN is not set: the dashboard refuses every referral.")
    if not settings.fernet_key:
        out.append("FERNET_KEY is not set: the dashboard uses a temporary key (fine: memory only).")
    return out


# ---------- state ----------

class Dashboard:
    def __init__(self, settings: Settings, store: CaseStore, deliver: Deliver | None,
                 session_clock=None):
        self.settings = settings
        self.store = store
        self.deliver = deliver
        self.users = auth.Users(settings.users)
        self.sessions = auth.Sessions(settings.idle_timeout, **({"clock": session_clock} if session_clock else {}))
        self.throttle = auth.Throttle(**({"clock": session_clock} if session_clock else {}))
        self.directory = load_directory()


def load_directory(path: Path = DIRECTORY_FILE) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return [{"id": c.get("id", ""), "name": c.get("name") or {}, "phone": str(c.get("phone") or "").strip()}
            for c in data.get("contacts") or []]


def in_window(window: str, now: datetime) -> bool:
    """Is `now` (converted to EAT) inside "HH:MM-HH:MM"?"""
    start, _, end = window.partition("-")
    try:
        a = dtime.fromisoformat(start)
        b = dtime.fromisoformat(end)
    except ValueError:
        return True
    t = now.astimezone(EAT).time().replace(tzinfo=None)
    return a <= t < b


# ---------- app ----------

def create_app(settings: Settings | None = None, store: CaseStore | None = None,
               deliver: Deliver | None = None, clock=None, session_clock=None) -> FastAPI:
    settings = settings or settings_from_env()
    store = store or CaseStore(settings.fernet_key, **({"clock": clock} if clock else {}))
    dash = Dashboard(settings, store, deliver, session_clock)
    if settings.demo:
        from dashboard.demo import seed
        seed(store, dash.users.names())

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        async def sweep() -> None:  # evidence 30-day expiry, idle sessions
            while True:
                await asyncio.sleep(SWEEP_EVERY)
                dash.store.sweep()
                dash.sessions.expire()
        task = asyncio.create_task(sweep())
        try:
            yield
        finally:
            task.cancel()

    # Telemetry off: nothing about requests (paths carry refs) may leave this machine.
    app = FastAPI(title="Gasha caseworker dashboard", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan, telemetry={"tracing": False, "metrics": False, "logs": False,
                                                "operation_spans": False, "auto_configure": False})
    app.state.dash = dash
    templates = Jinja2Templates(directory=str(HERE / "templates"))
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("Content-Security-Policy", CSP)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers.setdefault("X-Frame-Options", "DENY")
        if not request.url.path.startswith(("/static/", "/fonts/")):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    # ---------- helpers ----------

    def lang_of(request: Request) -> str:
        lang = request.cookies.get(LANG_COOKIE)
        return lang if lang in LANGS else "en"

    def session(request: Request, touch: bool = True) -> auth.Session | None:
        return dash.sessions.get(request.cookies.get(SESSION_COOKIE), touch=touch)

    def secure(request: Request) -> bool:
        return settings.secure_cookies or request.url.scheme == "https"

    def to_login(expired: bool = False) -> RedirectResponse:
        resp = RedirectResponse("/login" + ("?expired=1" if expired else ""), status_code=303)
        resp.delete_cookie(SESSION_COOKIE)
        return resp

    def render(request: Request, name: str, sess: auth.Session | None, status_code: int = 200,
               **ctx) -> HTMLResponse:
        lang = lang_of(request)

        def t(key: str, **fmt) -> str:
            return text(f"dashboard.{key}", lang, **fmt)

        def bt(key: str, **fmt) -> str:  # bot-wide keys (types, severity)
            return text(key, lang, **fmt)

        flash = list(sess.flash) if sess else []
        if sess:
            sess.flash.clear()
        base = dict(t=t, bt=bt, lang=lang, other_lang="am" if lang == "en" else "en",
                    user=sess.user if sess else None, csrf=sess.csrf if sess else "",
                    flash=flash, directory=dash.directory, path=request.url.path,
                    query=request.url.query, fmt_time=fmt_time, GBV_TYPES=GBV_TYPES,
                    STATUSES=STATUSES, NEEDS=NEEDS, URGENCIES=tuple(URGENCY_ORDER))
        base.update(ctx)
        return templates.TemplateResponse(request, name, base, status_code=status_code)

    def check_csrf(sess: auth.Session, form) -> bool:
        return auth.same(form.get("csrf"), sess.csrf)

    def flash(sess: auth.Session, kind: str, key: str, lang: str, **fmt) -> None:
        sess.flash.append((kind, text(f"dashboard.{key}", lang, **fmt)))

    def back(ref: str) -> RedirectResponse:
        return RedirectResponse(f"/cases/{ref}", status_code=303)

    @app.get("/healthz")
    async def healthz():
        return Response("ok", media_type="text/plain")

    # ---------- login / logout / language ----------

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        if session(request):
            return RedirectResponse("/", status_code=303)
        pre = secrets.token_urlsafe(24)
        resp = render(request, "login.html", None, pre=pre, expired=request.query_params.get("expired") == "1",
                      error=None)
        resp.set_cookie(PRE_COOKIE, pre, httponly=True, samesite="strict", secure=secure(request))
        return resp

    @app.post("/login")
    async def login(request: Request):
        form = await request.form()
        lang = lang_of(request)
        name = str(form.get("username") or "").strip()[:64]
        password = str(form.get("password") or "")
        error = None
        if not auth.same(form.get("csrf"), request.cookies.get(PRE_COOKIE)):
            error = "errors.csrf"
        elif dash.throttle.locked(name):
            error = "errors.locked"
        elif not dash.users.verify(name, password):
            dash.throttle.fail(name)
            error = "errors.login_failed"
            log.warning("dashboard: failed login")
        if error:
            pre = secrets.token_urlsafe(24)
            resp = render(request, "login.html", None, status_code=401 if error != "errors.csrf" else 403,
                          pre=pre, expired=False, error=text(f"dashboard.{error}", lang))
            resp.set_cookie(PRE_COOKIE, pre, httponly=True, samesite="strict", secure=secure(request))
            return resp
        dash.throttle.ok(name)
        dash.sessions.destroy(request.cookies.get(SESSION_COOKIE))  # never reuse a session id
        token, _ = dash.sessions.create(name)
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="strict", secure=secure(request),
                        path="/")
        resp.delete_cookie(PRE_COOKIE)
        return resp

    @app.post("/logout")
    async def logout(request: Request):
        sess = session(request)
        form = await request.form()
        if sess and not check_csrf(sess, form):
            return Response("CSRF", status_code=403)
        dash.sessions.destroy(request.cookies.get(SESSION_COOKIE))
        return to_login()

    @app.get("/lang/{lang}")
    async def set_lang(request: Request, lang: str):
        nxt = request.query_params.get("next") or "/"
        if not nxt.startswith("/") or nxt.startswith("//") or "\\" in nxt:
            nxt = "/"
        resp = RedirectResponse(nxt, status_code=303)
        if lang in LANGS:
            resp.set_cookie(LANG_COOKIE, lang, samesite="strict", secure=secure(request),
                            max_age=365 * 24 * 3600)
        return resp

    @app.get("/fonts/{name}")
    async def font(name: str):
        if name not in FONTS:
            return Response(status_code=404)
        return FileResponse(FONTS_DIR / name, media_type="font/ttf",
                            headers={"Cache-Control": "public, max-age=86400"})

    # ---------- queue ----------

    def filters(request: Request) -> dict:
        q = request.query_params
        status = q.get("status") or "open"
        return {"status": status if status in (*STATUSES, "open", "all") else "open",
                "need": q.get("need") if q.get("need") in NEEDS else "",
                "urgency": q.get("urgency") if q.get("urgency") in URGENCY_ORDER else "",
                "ref": (q.get("ref") or "").strip()[:20]}

    @app.get("/", response_class=HTMLResponse)
    async def queue(request: Request):
        sess = session(request)
        if sess is None:
            return to_login(expired=SESSION_COOKIE in request.cookies)
        f = filters(request)
        return render(request, "queue.html", sess, cases=dash.store.query(**f), counts=dash.store.counts(),
                      f=f, query_string=urlencode(f))

    @app.get("/queue/rows")
    async def queue_rows(request: Request):
        sess = session(request, touch=False)  # auto-refresh does not keep the session alive
        if sess is None:
            return JSONResponse({"login": True}, status_code=401)
        cases = dash.store.query(**filters(request))
        html = render(request, "_rows.html", sess, cases=cases).body.decode()
        return JSONResponse({"rows": html, "counts": dash.store.counts(), "refs": [c.ref for c in cases]})

    # ---------- case detail ----------

    def case_page(request: Request, sess: auth.Session, ref: str, revealed: str | None = None,
                  status_code: int = 200):
        case = dash.store.get(ref)
        if case is None:
            return render(request, "missing.html", sess, status_code=404, ref=ref)
        now = dash.store.clock()
        return render(request, "case.html", sess, status_code=status_code, case=case, revealed=revealed,
                      mine=case.assigned_to == sess.user, in_window=in_window(case.window, now),
                      max_count=max_count(case), templates=message_templates(),
                      gasha_connected=dash.deliver is not None)

    @app.get("/cases/{ref}", response_class=HTMLResponse)
    async def case_detail(request: Request, ref: str):
        sess = session(request)
        if sess is None:
            return to_login(expired=SESSION_COOKIE in request.cookies)
        return case_page(request, sess, ref)

    async def action(request: Request, ref: str):
        """(session, form) for a POST on a case page, or a Response to return."""
        sess = session(request)
        if sess is None:
            return to_login(expired=True), None, None
        form = await request.form()
        if not check_csrf(sess, form):
            return Response("CSRF check failed", status_code=403), None, None
        return None, sess, form

    @app.post("/cases/{ref}/assign")
    async def assign(request: Request, ref: str):
        early, sess, _ = await action(request, ref)
        if early:
            return early
        try:
            dash.store.assign(ref, sess.user)
        except CaseError as e:
            flash(sess, "error", f"errors.{e.key}", lang_of(request))
        return back(ref)

    @app.post("/cases/{ref}/status")
    async def set_status(request: Request, ref: str):
        early, sess, form = await action(request, ref)
        if early:
            return early
        lang = lang_of(request)
        try:
            dash.store.set_status(ref, sess.user, str(form.get("status") or ""), str(form.get("note") or ""))
            flash(sess, "ok", "flash.status_changed", lang)
        except CaseError as e:
            flash(sess, "error", f"errors.{e.key}", lang)
        return back(ref)

    @app.post("/cases/{ref}/reveal", response_class=HTMLResponse)
    async def reveal(request: Request, ref: str):
        early, sess, _ = await action(request, ref)
        if early:
            return early
        try:
            value = dash.store.reveal_contact(ref, sess.user)
        except CaseError as e:
            flash(sess, "error", f"errors.{e.key}", lang_of(request))
            return back(ref)
        return case_page(request, sess, ref, revealed=value)  # shown once, never stored in the page URL

    @app.get("/cases/{ref}/evidence")
    async def evidence(request: Request, ref: str):
        sess = session(request)
        if sess is None:
            return to_login(expired=True)
        download = request.query_params.get("download") == "1"
        try:
            pdf = dash.store.evidence(ref, sess.user, download=download)
        except CaseError:
            return Response(status_code=404)
        disposition = "attachment" if download else "inline"
        return Response(pdf, media_type="application/pdf", headers={
            "Content-Disposition": f'{disposition}; filename="{ref}-evidence.pdf"',
            "Content-Security-Policy": EVIDENCE_CSP, "X-Frame-Options": "SAMEORIGIN"})

    @app.post("/cases/{ref}/evidence/delete")
    async def delete_evidence(request: Request, ref: str):
        early, sess, _ = await action(request, ref)
        if early:
            return early
        lang = lang_of(request)
        try:
            dash.store.delete_evidence(ref, sess.user)
            flash(sess, "ok", "flash.evidence_deleted", lang)
        except CaseError as e:
            flash(sess, "error", f"errors.{e.key}", lang)
        return back(ref)

    @app.post("/cases/{ref}/message")
    async def message(request: Request, ref: str):
        early, sess, form = await action(request, ref)
        if early:
            return early
        lang = lang_of(request)
        case = dash.store.get(ref)
        body = str(form.get("text") or "").strip()
        if case is None:
            flash(sess, "error", "errors.unknown_case", lang)
        elif case.assigned_to != sess.user:
            flash(sess, "error", "errors.not_assigned", lang)
        elif not case.is_open:
            flash(sess, "error", "errors.closed", lang)
        elif not body:
            flash(sess, "error", "errors.message_empty", lang)
        elif len(body) > MESSAGE_MAX:
            flash(sess, "error", "errors.message_too_long", lang, n=MESSAGE_MAX)
        elif not in_window(case.window, dash.store.clock()) and form.get("confirm_outside") != "1":
            flash(sess, "error", "errors.outside_window_confirm", lang)
        else:
            delivered = await deliver_message(ref, body)
            dash.store.log_message(ref, sess.user, delivered)
            if delivered:
                flash(sess, "ok", "flash.delivered", lang)
            elif dash.deliver is None:
                flash(sess, "error", "errors.gasha_offline", lang)
            else:
                flash(sess, "error", "flash.failed", lang)
        return back(ref)

    async def deliver_message(ref: str, body: str) -> bool:
        if dash.deliver is None:
            return False
        try:
            return bool(await dash.deliver(ref, body))
        except Exception as e:  # noqa: BLE001 - Gasha not connected yet, network, ...
            log.warning("caseworker message not delivered: %s", type(e).__name__)
            return False

    # ---------- API (Gasha -> dashboard) ----------

    def api_ok(request: Request) -> bool:
        header = request.headers.get("authorization") or ""
        scheme, _, token = header.partition(" ")
        return (dash.settings.api_token is not None and scheme.lower() == "bearer"
                and auth.same(token.strip(), dash.settings.api_token))

    def denied() -> JSONResponse:
        return JSONResponse({"ok": False, "errors": ["missing or wrong API token"]}, status_code=401)

    def length(request: Request) -> int:
        try:
            return int(request.headers.get("content-length") or 0)
        except ValueError:
            return -1

    @app.post("/api/requests")
    async def api_create(request: Request):
        if not api_ok(request):
            return denied()
        if not 0 < length(request) <= MAX_JSON:
            return JSONResponse({"ok": False, "errors": ["body: JSON object required (max 64 KB)"]},
                                status_code=400)
        raw = await request.body()
        try:
            req = json.loads(raw[:MAX_JSON + 1].decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JSONResponse({"ok": False, "errors": ["body: not valid JSON"]}, status_code=400)
        errors = validate(req)
        if errors:
            log.warning("referral rejected: %d problem(s)", len(errors))  # never the body
            return JSONResponse({"ok": False, "errors": errors}, status_code=400)
        case, created = dash.store.add(req)
        if not created:
            return JSONResponse({"ok": True, "ref": case.ref, "duplicate": True}, status_code=200)
        log.warning("new referral %s (%s, %s)", case.ref, case.urgency, case.need)
        return JSONResponse({"ok": True, "ref": case.ref}, status_code=201)

    @app.post("/api/requests/{ref}/evidence")
    async def api_evidence(request: Request, ref: str):
        if not api_ok(request):
            return denied()
        if not REF_RE.match(ref):
            return JSONResponse({"ok": False, "errors": ["bad ref"]}, status_code=400)
        if not 0 < length(request) <= MAX_EVIDENCE + 64 * 1024:
            return JSONResponse({"ok": False, "errors": ["body: multipart PDF required (max 10 MB)"]},
                                status_code=413 if length(request) > 0 else 400)
        if dash.store.get(ref) is None:
            return JSONResponse({"ok": False, "errors": [f"unknown ref {ref}"]}, status_code=404)
        try:
            form = await request.form(max_files=1, max_fields=5, max_part_size=MAX_EVIDENCE)
        except Exception:  # noqa: BLE001 - malformed multipart
            return JSONResponse({"ok": False, "errors": ['multipart field "file" required']}, status_code=400)
        upload = form.get("file")
        if upload is None or isinstance(upload, str):
            return JSONResponse({"ok": False, "errors": ['multipart field "file" required']}, status_code=400)
        pdf = await upload.read(MAX_EVIDENCE + 1)
        await form.close()
        if len(pdf) > MAX_EVIDENCE:
            return JSONResponse({"ok": False, "errors": ["file: max 10 MB"]}, status_code=413)
        if not pdf.startswith(b"%PDF-"):
            return JSONResponse({"ok": False, "errors": ["file: not a PDF"]}, status_code=400)
        try:
            dash.store.add_evidence(ref, pdf)
        except CaseError:
            return JSONResponse({"ok": False, "errors": ["no evidence consent for this ref"]}, status_code=403)
        return JSONResponse({"ok": True, "ref": ref, "bytes": len(pdf)}, status_code=201)

    @app.get("/api/requests")
    async def api_list(request: Request):
        if not api_ok(request):
            return denied()
        return {"requests": [c.public() for c in dash.store.query(status="all")]}

    return app


def fmt_time(dt: datetime | None) -> str:
    return dt.astimezone(EAT).strftime("%Y-%m-%d %H:%M") if dt else ""


def message_templates() -> list[dict]:
    """Ready messages to her, in both languages (content/*.yaml)."""
    keys = get("dashboard.message_templates", "en")
    return [{"key": k, **{lang: text(f"dashboard.message_templates.{k}", lang) for lang in LANGS}}
            for k in keys]

