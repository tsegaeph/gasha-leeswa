"""Run Gasha, Zebegna and the caseworker dashboard in one process:
.venv/bin/python -m run_all

Both bots are python-telegram-bot Applications (built with the shared builder
in shared/botutil.py) polling in the same asyncio event loop, so they share
the in-memory handoff store (shared/handoff.py). The dashboard (FastAPI,
uvicorn) runs in the same loop on DASHBOARD_URL's port (8001), so "Message
her through Gasha" calls gasha.main.deliver_caseworker_message directly.

No connection to Telegram at startup (NetworkError): "No connection to
Telegram, retrying in 10 s..." until it connects; the dashboard keeps
running meanwhile. Ctrl+C stops everything.

Hosting (Render): RUN_BOTS=0 runs the dashboard only (default 1). With PORT
set the dashboard listens on 0.0.0.0:$PORT and Gasha reaches it at
http://127.0.0.1:$PORT unless DASHBOARD_URL says otherwise. The models are
loaded once at startup, so the first message is not slow.

`python -m gasha.main`, `python -m zebegna.main` and `python -m dashboard`
still run each part on its own.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import os
import signal

from gasha import main as gasha_main
from shared.botutil import (is_network_error, make_polling_error_callback, require_secret,
                            require_token)
from shared.handoff import HandoffStore, default_store
from zebegna import main as zebegna_main

log = logging.getLogger("run_all")

RETRY_DELAY = 10.0  # seconds between attempts to reach Telegram at startup


def build_apps(gasha_token: str, zebegna_token: str, secret: str, fernet_key: bytes | None,
               handoff: HandoffStore | None = None) -> list[tuple[object, list[str]]]:
    """[(application, allowed_updates)] for Gasha and Zebegna, sharing `handoff`."""
    handoff = handoff if handoff is not None else default_store()
    return [
        (gasha_main.build_app(gasha_token, secret, handoff=handoff), gasha_main.ALLOWED_UPDATES),
        (zebegna_main.build_app(zebegna_token, fernet_key, handoff=handoff), zebegna_main.ALLOWED_UPDATES),
    ]


def run_bots() -> bool:
    """RUN_BOTS (default 1); 0 = dashboard only."""
    return (os.getenv("RUN_BOTS") or "1").strip() != "0"


def build_dashboard_server(gasha_app, host: str | None = None, port: int | None = None):
    """A uvicorn server for the dashboard that delivers caseworker messages
    through `gasha_app` (None: dashboard only, messages cannot be delivered).
    Signals are left to run_all (Ctrl+C stops all)."""
    import uvicorn

    from dashboard.app import (create_app, listen_address, settings_from_env, startup_warnings,
                               uvicorn_options)
    from gasha.referral import dashboard_url

    settings = settings_from_env()
    for w in startup_warnings(settings):
        print("⚠️ ", w)
    deliver = (functools.partial(gasha_main.deliver_caseworker_message, gasha_app)
               if gasha_app is not None else None)
    default_host, default_port = listen_address(dashboard_url())
    config = uvicorn.Config(create_app(settings, deliver=deliver), host=host or default_host,
                            port=port or default_port, log_level="warning", access_log=False,
                            lifespan="on", **uvicorn_options())

    class Server(uvicorn.Server):
        @contextlib.contextmanager
        def capture_signals(self):  # run_all owns SIGINT / SIGTERM
            yield

    return Server(config)


async def serve_dashboard(server) -> None:
    """server.serve(), but a failed start (port in use) is logged, not fatal:
    the bots keep running."""
    try:
        await server.serve()
    except SystemExit:  # uvicorn exits when it cannot bind
        log.error("dashboard could not start (is port %s in use?)", server.config.port)


async def _wait(stop: asyncio.Event, seconds: float) -> bool:
    """Sleep up to `seconds`; True if `stop` was set meanwhile."""
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
        return True
    except asyncio.TimeoutError:
        return False


async def start_app(app, allowed, stop: asyncio.Event, retry_delay: float | None = None) -> bool:
    """initialize + post_init + start polling, retrying every `retry_delay`
    seconds while Telegram is unreachable. False if stopped first."""
    delay = RETRY_DELAY if retry_delay is None else retry_delay
    while not stop.is_set():
        hooked = False
        try:
            await app.initialize()
            if app.post_init:
                await app.post_init(app)
                hooked = True
            await app.updater.start_polling(allowed_updates=allowed,
                                            error_callback=make_polling_error_callback(log))
            await app.start()
            return True
        except Exception as e:  # noqa: BLE001 - re-raised unless it is a network error
            if not is_network_error(e):
                raise
            log.warning("No connection to Telegram, retrying in %.0f s...", delay)
            with contextlib.suppress(Exception):
                if hooked and app.post_shutdown:  # e.g. cancel the sweeper post_init started
                    await app.post_shutdown(app)
                await app.shutdown()  # close half-open HTTP clients before the next try
        if await _wait(stop, delay):
            break
    return False


async def run(apps, stop: asyncio.Event, dashboard=None, retry_delay: float | None = None) -> None:
    """Start the dashboard (if any) and every app, poll until `stop` is set,
    then stop them all. (run_polling() would own the loop, so each app is
    driven by hand, calling its post_init / post_shutdown hooks the way
    run_polling does.)"""
    dash_task = asyncio.create_task(serve_dashboard(dashboard)) if dashboard is not None else None
    started = []
    try:
        for app, allowed in apps:
            if await start_app(app, allowed, stop, retry_delay):
                started.append(app)
            else:
                break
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
        if dash_task is not None:
            dashboard.should_exit = True
            with contextlib.suppress(asyncio.CancelledError):
                await dash_task


async def _main(apps, dashboard=None) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows
            pass
    await run(apps, stop, dashboard)


def warm_up() -> None:
    """Load the models once, before the first message."""
    from engine.classify import classify

    classify("hello")


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    from dotenv import load_dotenv

    from shared.botutil import ENV_PATH

    load_dotenv(ENV_PATH)
    if not run_bots():
        dashboard = build_dashboard_server(None)
        print("RUN_BOTS=0: caseworker dashboard only on "
              f"http://{dashboard.config.host}:{dashboard.config.port}. Press Ctrl+C to stop.", flush=True)
        asyncio.run(_main([], dashboard))
        return
    gasha_token = require_token("GASHA_TOKEN", "Gasha")
    zebegna_token = require_token("ZEBEGNA_TOKEN", "Zebegna")
    secret = require_secret()
    apps = build_apps(gasha_token, zebegna_token, secret, zebegna_main.fernet_key_from_env())
    warm_up()
    dashboard = build_dashboard_server(apps[0][0])
    print("Gasha + Zebegna running in one process (long polling); caseworker dashboard on "
          f"http://{dashboard.config.host}:{dashboard.config.port}. Press Ctrl+C to stop.", flush=True)
    asyncio.run(_main(apps, dashboard))


if __name__ == "__main__":
    main()
