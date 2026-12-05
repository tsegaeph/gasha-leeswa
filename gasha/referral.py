"""Consented referral to the caseworker dashboard (partner team).

POST {DASHBOARD_URL}/api/requests with the JSON contract in AGENTS.md
(shared/referral_schema.py). Only counts by GBV type and the highest
severity are sent: no names or message text. Contact details (her @username
or phone number) go only in the optional "contact" field, and only when she
chose that way to be reached; they are never logged.

Every POST carries "Authorization: Bearer <DASHBOARD_API_TOKEN>" (.env).

Slow connections (like shared.botutil): 30 s timeouts, up to 3 attempts
with backoff 1 s, 2 s on network errors, timeouts, 429 and 5xx answers; a
4xx answer (the request is wrong) is never retried. A timed-out POST may in
fact have arrived, so a retry can repeat it: the same `ref` is sent each
time, so the dashboard can treat it as one request (the mock does).

With her second consent, the evidence PDF is uploaded afterwards:
POST {DASHBOARD_URL}/api/requests/<ref>/evidence, multipart, field "file"
(same timeouts and retries). Gasha's flow: gasha/support.py.
"""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import string
from datetime import datetime, timedelta, timezone

import httpx

from engine.labels import GBV_TYPES, SEVERITIES, model_only
from shared.botutil import BACKOFF, CONNECT_TIMEOUT, ENV_PATH, READ_TIMEOUT, SEND_ATTEMPTS
from shared.referral_schema import validate

log = logging.getLogger("gasha.referral")

DEFAULT_DASHBOARD_URL = "http://localhost:8001"
PATH = "/api/requests"
EVIDENCE_PATH = PATH + "/{ref}/evidence"
EVIDENCE_FILENAME = "evidence.pdf"
REF_ALPHABET = string.ascii_uppercase + string.digits
REF_LENGTH = 8
EAT = timezone(timedelta(hours=3), "EAT")  # Ethiopia, UTC+3 (no daylight saving)
TIMEOUT = httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT)


class ReferralError(Exception):
    """The referral could not be delivered. `errors`: the dashboard's
    validation messages when it rejected the request (HTTP 4xx)."""

    def __init__(self, message: str, status: int | None = None, errors: list[str] | None = None):
        super().__init__(message)
        self.status = status
        self.errors = errors or []


def dashboard_url() -> str:
    """DASHBOARD_URL from the environment / .env; else, when PORT is set (Render:
    the dashboard runs in the same process), http://127.0.0.1:$PORT; else
    localhost:8001."""
    from dotenv import load_dotenv

    load_dotenv(ENV_PATH)
    url = (os.getenv("DASHBOARD_URL") or "").strip()
    port = (os.getenv("PORT") or "").strip()
    if not url and port.isdigit():
        url = f"http://127.0.0.1:{port}"
    return (url or DEFAULT_DASHBOARD_URL).rstrip("/")


def api_token() -> str | None:
    """DASHBOARD_API_TOKEN from the environment / .env (None if unset)."""
    from dotenv import load_dotenv

    load_dotenv(ENV_PATH)
    token = (os.getenv("DASHBOARD_API_TOKEN") or "").strip()
    return token if token and not token.startswith("replace-with") else None


def _headers(token: str | None) -> dict:
    token = token if token is not None else api_token()
    return {"Authorization": f"Bearer {token}"} if token else {}


def new_ref() -> str:
    """A random reference like GSH-7K2M9QXA: GSH- plus 8 uppercase letters
    or digits (36^8 ≈ 2.8e12, so collisions are practically impossible).
    Shown to her so she can follow up."""
    return "GSH-" + "".join(secrets.choice(REF_ALPHABET) for _ in range(REF_LENGTH))


def abuse_summary(results: list[dict]) -> dict:
    """Counts by GBV type and the highest severity over classify() results.
    Model-only flags ("possible concern") are not counted as abuse."""
    counts = dict.fromkeys(GBV_TYPES, 0)
    severity = "none"
    for r in results:
        if not r.get("is_abusive") or model_only(r):
            continue
        for t in r.get("gbv_types") or []:
            if t in counts:
                counts[t] += 1
        if SEVERITIES.index(r.get("severity", "none")) > SEVERITIES.index(severity):
            severity = r["severity"]
    return {**{t: n for t, n in counts.items() if n}, "severity": severity}


def build_request(results: list[dict], need: str, urgency: str, window: str, *,
                  referral_consent: bool, evidence_consent: bool = False,
                  evidence_shared: bool = False, method: str = "telegram_message",
                  contact: dict | None = None, ref: str | None = None,
                  now: datetime | None = None) -> dict:
    """The referral JSON. Raises ValueError if it breaks the contract (also
    when she has not consented to the referral). `contact`: {"method":
    "gasha"} or {"method": "username"|"phone", "value": ...}; it sets
    safe_contact.method ("callback" for a phone, else "telegram_message")."""
    if contact is not None:
        method = "callback" if contact.get("method") == "phone" else "telegram_message"
    created = (now or datetime.now(EAT)).astimezone(EAT).replace(microsecond=0)
    req = {
        "ref": ref or new_ref(),
        "need": need,
        "urgency": urgency,
        "safe_contact": {"method": method, "window": window},
        "abuse_summary": abuse_summary(results),
        "evidence_shared": bool(evidence_shared),
        "consent": {"referral": bool(referral_consent), "evidence": bool(evidence_consent)},
        "created_at": created.isoformat(),
    }
    if contact is not None:
        req["contact"] = dict(contact)
    errors = validate(req)
    if errors:
        raise ValueError("; ".join(errors))
    return req


def _retryable(status: int) -> bool:
    return status == 429 or status >= 500


async def _post(url: str, what: str, *, attempts: int, backoff: float,
                transport: httpx.AsyncBaseTransport | None, timeout: httpx.Timeout,
                **request) -> dict:
    """POST with retries (network errors, timeouts, 429, 5xx); 4xx never
    retried. Returns the JSON answer ({} if none). Never logs the body."""
    async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
        for attempt in range(1, attempts + 1):
            last = attempt == attempts
            try:
                resp = await client.post(url, **request)
            except httpx.TransportError as e:  # connect error, timeout, dropped connection
                if last:
                    raise ReferralError(f"dashboard not reachable ({type(e).__name__})") from e
                problem = type(e).__name__
            else:
                if resp.is_success:
                    try:
                        return resp.json()
                    except ValueError:
                        return {}
                if not _retryable(resp.status_code):
                    try:
                        detail = resp.json().get("errors") or []
                    except (ValueError, AttributeError):
                        detail = []
                    raise ReferralError(f"dashboard rejected the {what} (HTTP {resp.status_code})",
                                        resp.status_code, detail)
                if last:
                    raise ReferralError(f"dashboard error (HTTP {resp.status_code})", resp.status_code)
                problem = f"HTTP {resp.status_code}"
            wait = backoff * 2 ** (attempt - 1)
            log.warning("%s: %s on attempt %d/%d, retrying in %.0fs",
                        what, problem, attempt, attempts, wait)
            await asyncio.sleep(wait)
    raise ReferralError("no attempts made")  # attempts < 1


async def send_request(req: dict, base_url: str | None = None, *, attempts: int = SEND_ATTEMPTS,
                       backoff: float = BACKOFF, transport: httpx.AsyncBaseTransport | None = None,
                       timeout: httpx.Timeout = TIMEOUT, api_token: str | None = None) -> dict:
    """POST the referral; return the dashboard's JSON answer.
    Raises ValueError before sending if `req` breaks the contract, and
    ReferralError if it cannot be delivered. Never logs the request."""
    errors = validate(req)
    if errors:
        raise ValueError("; ".join(errors))
    url = (base_url or dashboard_url()).rstrip("/") + PATH
    return await _post(url, "referral", attempts=attempts, backoff=backoff,
                       transport=transport, timeout=timeout, json=req,
                       headers=_headers(api_token))


async def upload_evidence(ref: str, pdf: bytes, base_url: str | None = None, *,
                          attempts: int = SEND_ATTEMPTS, backoff: float = BACKOFF,
                          transport: httpx.AsyncBaseTransport | None = None,
                          timeout: httpx.Timeout = TIMEOUT, api_token: str | None = None) -> dict:
    """Upload the evidence PDF for referral `ref` (only with her evidence
    consent): multipart/form-data, field "file". Raises ReferralError if it
    cannot be delivered. The PDF lives only in memory."""
    url = (base_url or dashboard_url()).rstrip("/") + EVIDENCE_PATH.format(ref=ref)
    files = {"file": (EVIDENCE_FILENAME, pdf, "application/pdf")}
    return await _post(url, "evidence upload", attempts=attempts, backoff=backoff,
                       transport=transport, timeout=timeout, files=files,
                       headers=_headers(api_token))
