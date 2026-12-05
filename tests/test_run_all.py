"""run_all (Task D, part 3): Telegram unreachable at startup -> "No
connection to Telegram, retrying in 10 s..." until it connects; the
dashboard keeps running meanwhile; stopping still stops everything."""

import asyncio
import logging

import pytest
from telegram.error import BadRequest, InvalidToken, NetworkError, TimedOut

import run_all
from tests.test_zebegna import run


class FakeUpdater:
    def __init__(self):
        self.running = False

    async def start_polling(self, allowed_updates=None, error_callback=None):
        self.running = True

    async def stop(self):
        self.running = False


class FakeApp:
    """Fails initialize() with `errors` (one per attempt), then works."""

    def __init__(self, errors=()):
        self.errors = list(errors)
        self.attempts = self.shutdowns = self.post_inits = self.post_shutdowns = 0
        self.updater = FakeUpdater()
        self.running = False
        self.post_stop = None

    async def initialize(self):
        self.attempts += 1
        if self.errors:
            raise self.errors.pop(0)

    async def post_init(self, app):
        self.post_inits += 1

    async def post_shutdown(self, app):
        self.post_shutdowns += 1

    async def start(self):
        self.running = True

    async def stop(self):
        self.running = False

    async def shutdown(self):
        self.shutdowns += 1


class FakeDashboard:
    """Stands in for the uvicorn server: serve() runs until should_exit."""

    def __init__(self):
        self.should_exit = False
        self.serving = False
        self.ticks = 0

    async def serve(self):
        self.serving = True
        while not self.should_exit:
            self.ticks += 1
            await asyncio.sleep(0.005)
        self.serving = False


def test_retries_until_telegram_answers(caplog):
    caplog.set_level(logging.WARNING)
    app = FakeApp([NetworkError("down"), TimedOut()])
    stop = asyncio.Event()
    assert run(run_all.start_app(app, [], stop, retry_delay=0.01)) is True
    assert app.attempts == 3 and app.running and app.updater.running
    assert app.post_inits == 1
    assert caplog.text.count("No connection to Telegram, retrying in") == 2


def test_message_says_10_seconds(caplog):
    caplog.set_level(logging.WARNING)
    app = FakeApp([NetworkError("down")])
    stop = asyncio.Event()

    async def go():
        task = asyncio.create_task(run_all.start_app(app, [], stop))
        await asyncio.sleep(0.05)
        stop.set()  # Ctrl+C during the 10 s wait
        return await asyncio.wait_for(task, 1)
    assert run(go()) is False
    assert "No connection to Telegram, retrying in 10 s..." in caplog.text
    assert run_all.RETRY_DELAY == 10


@pytest.mark.parametrize("err", [InvalidToken("bad"), BadRequest("bad"), RuntimeError("bug")])
def test_other_errors_are_not_retried(err):
    app = FakeApp([err])
    with pytest.raises(type(err)):
        run(run_all.start_app(app, [], asyncio.Event(), retry_delay=0.01))
    assert app.attempts == 1


def test_post_init_undone_when_polling_fails():
    app = FakeApp()
    calls = []

    async def flaky_polling(allowed_updates=None, error_callback=None):
        calls.append(1)
        if len(calls) == 1:
            raise NetworkError("down")
        app.updater.running = True
    app.updater.start_polling = flaky_polling
    assert run(run_all.start_app(app, [], asyncio.Event(), retry_delay=0.01))
    assert app.post_inits == 2 and app.post_shutdowns == 1  # no duplicate sweeper


def test_dashboard_runs_while_telegram_is_down_and_stop_stops_all():
    apps = [(FakeApp([NetworkError("down")] * 1000), []), (FakeApp(), [])]
    dash = FakeDashboard()
    stop = asyncio.Event()

    async def go():
        task = asyncio.create_task(run_all.run(apps, stop, dash, retry_delay=0.01))
        await asyncio.sleep(0.1)
        assert dash.serving and dash.ticks > 3  # dashboard alive meanwhile
        assert apps[0][0].attempts > 2 and apps[1][0].attempts == 0
        stop.set()
        await asyncio.wait_for(task, 2)
    run(go())
    assert dash.should_exit and not dash.serving
    assert all(a.shutdowns >= 1 for a, _ in apps)


def test_run_starts_everything_then_stops():
    apps = [(FakeApp([TimedOut()]), []), (FakeApp(), [])]
    dash = FakeDashboard()
    stop = asyncio.Event()

    async def go():
        task = asyncio.create_task(run_all.run(apps, stop, dash, retry_delay=0.01))
        await asyncio.sleep(0.1)
        assert all(a.running and a.updater.running for a, _ in apps)
        stop.set()
        await asyncio.wait_for(task, 2)
    run(go())
    assert not any(a.running or a.updater.running for a, _ in apps)
    assert all(a.post_shutdowns == 1 for a, _ in apps) and not dash.serving


def test_dashboard_bind_failure_is_not_fatal(caplog):
    class Broken:
        config = type("C", (), {"port": 8001})()

        async def serve(self):
            raise SystemExit(1)
    run(run_all.serve_dashboard(Broken()))
    assert "dashboard could not start" in caplog.text


def test_dashboard_server_built_without_signal_capture(monkeypatch):
    monkeypatch.setenv("DASHBOARD_USERS", "demo:demo-pass")
    server = run_all.build_dashboard_server(object(), port=0)
    with server.capture_signals():
        pass  # does not install handlers (run_all owns Ctrl+C)
    assert server.config.host == "127.0.0.1"
