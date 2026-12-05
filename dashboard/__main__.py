"""Run the dashboard alone: .venv/bin/python -m dashboard [--port 8001]

Alone it cannot deliver "Message her through Gasha" (that needs the Gasha bot
in the same process: .venv/bin/python -m run_all)."""

from __future__ import annotations

import argparse
import logging
import sys

import uvicorn

from dashboard.app import create_app, listen_address, settings_from_env, startup_warnings, uvicorn_options
from gasha.referral import dashboard_url


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description="Gasha caseworker dashboard")
    ap.add_argument("--host", default=None, help="default 127.0.0.1, or 0.0.0.0 when PORT is set")
    ap.add_argument("--port", type=int, default=None)
    args = ap.parse_args(argv)
    host, port = listen_address(dashboard_url())
    host, port = args.host or host, args.port or port
    settings = settings_from_env()
    for w in startup_warnings(settings):
        print("⚠️ ", w)
    print(f"Dashboard on http://{host}:{port}  (alone: messages to her cannot be delivered; "
          "Ctrl+C to stop)", flush=True)
    uvicorn.run(create_app(settings), host=host, port=port, log_level="warning", access_log=False,
                **uvicorn_options())
    return 0


if __name__ == "__main__":
    sys.exit(main())
