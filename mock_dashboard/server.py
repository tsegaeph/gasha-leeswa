"""Mock caseworker dashboard (standard library only), for testing referrals.

Run:  .venv/bin/python -m mock_dashboard.server            (port 8001)
      .venv/bin/python -m mock_dashboard.server --port 9000

POST /api/requests  validate against the contract (shared/referral_schema.py),
                    print the fields, keep the request in memory.
                    201 {"ok": true, "ref": ...}      new request
                    200 {"ok": true, "duplicate": true} same ref again (a retry)
                    400 {"ok": false, "errors": [...]} contract broken
GET  /api/requests  {"requests": [...]} every request received since start.

Nothing is written to disk; stopping the server forgets everything.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from shared.referral_schema import FIELDS, GBV_TYPES, validate

PATH = "/api/requests"
MAX_BODY = 64 * 1024


class Store:
    def __init__(self):
        self.lock = threading.Lock()
        self.requests: list[dict] = []

    def add(self, req: dict) -> bool:
        """Keep `req`; False if its ref was already received (a client retry)."""
        with self.lock:
            if any(r["ref"] == req["ref"] for r in self.requests):
                return False
            self.requests.append(req)
            return True

    def all(self) -> list[dict]:
        with self.lock:
            return list(self.requests)


def describe(req: dict) -> str:
    """Human-readable lines for the console."""
    s = req["abuse_summary"]
    counts = ", ".join(f"{t} {s[t]}" for t in GBV_TYPES if s.get(t)) or "no counts"
    c = req["safe_contact"]
    return "\n".join([
        f"── referral {req['ref']} ──",
        f"  need:      {req['need']}   urgency: {req['urgency']}",
        f"  contact:   {c['method']}, {c['window']}",
        f"  abuse:     {counts}; severity {s['severity']}",
        f"  evidence:  shared={req['evidence_shared']}   "
        f"consent: referral={req['consent']['referral']}, evidence={req['consent']['evidence']}",
        f"  created:   {req['created_at']}",
    ])


def make_handler(store: Store, out=sys.stdout):
    class Handler(BaseHTTPRequestHandler):
        server_version = "MockDashboard/1"

        def _json(self, status: int, body: dict) -> None:
            data = json.dumps(body, ensure_ascii=False, indent=2).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802 - http.server naming
            if self.path.rstrip("/") != PATH:
                return self._json(404, {"ok": False, "errors": ["not found"]})
            self._json(200, {"requests": store.all()})

        def do_POST(self):  # noqa: N802
            if self.path.rstrip("/") != PATH:
                return self._json(404, {"ok": False, "errors": ["not found"]})
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 < length <= MAX_BODY:
                return self._json(400, {"ok": False, "errors": ["body: JSON object required (max 64 KB)"]})
            try:
                req = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return self._json(400, {"ok": False, "errors": ["body: not valid JSON"]})
            errors = validate(req)
            if errors:
                print(f"✗ rejected: {'; '.join(errors)}", file=out, flush=True)
                return self._json(400, {"ok": False, "errors": errors})
            req = {k: req[k] for k in FIELDS}
            if not store.add(req):
                print(f"↺ duplicate {req['ref']} (client retry), not stored again", file=out, flush=True)
                return self._json(200, {"ok": True, "ref": req["ref"], "duplicate": True})
            print(describe(req), file=out, flush=True)
            self._json(201, {"ok": True, "ref": req["ref"]})

        def log_message(self, fmt, *args):  # quiet: describe() prints what matters
            pass

    return Handler


def make_server(host: str = "127.0.0.1", port: int = 8001, out=sys.stdout):
    """A ready (not yet serving) server; port 0 picks a free port.
    The store is at server.store."""
    store = Store()
    server = ThreadingHTTPServer((host, port), make_handler(store, out))
    server.store = store
    return server


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Mock caseworker dashboard")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8001)
    args = ap.parse_args(argv)
    server = make_server(args.host, args.port)
    print(f"Mock dashboard on http://{args.host}:{args.port}{PATH}  (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
