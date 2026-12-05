"""Run the dashboard alone: .venv/bin/python -m dashboard [--port 8001]

Alone it cannot deliver "Message her through Gasha" (that needs the Gasha bot
in the same process: .venv/bin/python -m run_all)."""

from __future__ import annotations

import argparse
import logging
import sys

import uvicorn

from dashboard.app import create_app, port_from_url, settings_from_env, startup_warnings
from gasha.referral import dashboard_url


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description="Gasha caseworker dashboard")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=None)
    args = ap.parse_args(argv)
    port = args.port or port_from_url(dashboard_url())
    settings = settings_from_env()
    for w in startup_warnings(settings):
        print("⚠️ ", w)
    print(f"Dashboard on http://{args.host}:{port}  (alone: messages to her cannot be delivered; "
          "Ctrl+C to stop)", flush=True)
    uvicorn.run(create_app(settings), host=args.host, port=port, log_level="warning", access_log=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
