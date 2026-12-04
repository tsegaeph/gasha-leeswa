"""Run Gasha and Zebegna in one process: .venv/bin/python -m run_all

Both bots are python-telegram-bot Applications (built with the shared builder
in shared/botutil.py) polling in the same asyncio event loop, so they share
the in-memory handoff store (shared/handoff.py). `python -m gasha.main` and
`python -m zebegna.main` still run each bot on its own.
"""

from __future__ import annotations

import asyncio
import logging
import signal

from gasha import main as gasha_main
from shared.botutil import require_secret, require_token
from shared.handoff import HandoffStore, default_store
from zebegna import main as zebegna_main

log = logging.getLogger("run_all")


def build_apps(gasha_token: str, zebegna_token: str, secret: str, fernet_key: bytes | None,
               handoff: HandoffStore | None = None) -> list[tuple[object, list[str]]]:
    """[(application, allowed_updates)] for Gasha and Zebegna, sharing `handoff`."""
    handoff = handoff if handoff is not None else default_store()
    return [
        (gasha_main.build_app(gasha_token, secret, handoff=handoff), gasha_main.ALLOWED_UPDATES),
        (zebegna_main.build_app(zebegna_token, fernet_key, handoff=handoff), zebegna_main.ALLOWED_UPDATES),
    ]


async def run(apps, stop: asyncio.Event) -> None:
    """Start every app, poll until `stop` is set, then stop them all.
    (run_polling() would own the loop, so each app is driven by hand, calling
    its post_init / post_shutdown hooks the way run_polling does.)"""
    started = []
    try:
        for app, allowed in apps:
            await app.initialize()
            if app.post_init:
                await app.post_init(app)
            await app.updater.start_polling(allowed_updates=allowed)
            await app.start()
            started.append(app)
        await stop.wait()
    finally:
        for app in reversed(started):
            if app.updater.running:
                await app.updater.stop()
            if app.running:
                await app.stop()
            if app.post_stop:
                await app.post_stop(app)
        for app, _ in apps:
            await app.shutdown()
            if app.post_shutdown:
                await app.post_shutdown(app)


async def _main(apps) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows
            pass
    await run(apps, stop)


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    gasha_token = require_token("GASHA_TOKEN", "Gasha")
    zebegna_token = require_token("ZEBEGNA_TOKEN", "Zebegna")
    secret = require_secret()
    apps = build_apps(gasha_token, zebegna_token, secret, zebegna_main.fernet_key_from_env())
    print("Gasha + Zebegna running in one process (long polling). Press Ctrl+C to stop.")
    asyncio.run(_main(apps))


if __name__ == "__main__":
    main()
