"""Helpers for the wtpy.monitor.PushSvr regression suite.

The suite runs a real uvicorn server in a background thread and talks to it
with real ``websockets`` clients, so every broadcast is exercised against the
event loop that actually owns the WebSocket connections.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import sys
import threading
import time
from urllib.parse import parse_qs, urlencode

import uvicorn
import websockets
from fastapi import FastAPI

from wtpy.monitor.PushSvr import PushServer


PUSHSVR_SOURCE = os.path.abspath(inspect.getsourcefile(PushServer))


class RecordingLogger:
    """WtLogger-compatible logger that records calls so tests can assert on them."""

    def __init__(self, sink=None):
        self.sink = sink
        self.records = []
        self._lock = threading.Lock()

    def _record(self, level, message):
        message = str(message)
        with self._lock:
            self.records.append((level, message))
        if self.sink is not None:
            getattr(self.sink, level)(message)

    def info(self, message):
        self._record("info", message)

    def warn(self, message):
        self._record("warn", message)

    def error(self, message):
        self._record("error", message)

    def fatal(self, message):
        self._record("fatal", message)

    def messages(self, level=None):
        with self._lock:
            if level is None:
                return [message for _, message in self.records]
            return [message for lvl, message in self.records if lvl == level]

    def errors(self):
        with self._lock:
            return [message for level, message in self.records if level in ("error", "fatal")]


def close_logger(logger):
    """Close and drop the file handlers of a WtLogger so tmp dirs stay removable."""

    logging_logger = getattr(logger, "logger", logger)
    for handler in list(getattr(logging_logger, "handlers", ())):
        try:
            logging_logger.removeHandler(handler)
        except Exception:
            pass
        try:
            handler.close()
        except Exception:
            pass


class SessionInjectorMiddleware:
    """Test stand-in for WtMonSvr's SessionMiddleware.

    The production app authenticates the websocket through a session cookie;
    the tests only need ``scope["session"]`` to carry the same shape, driven by
    the query string instead of a login round-trip.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "websocket":
            query = parse_qs(scope.get("query_string", b"").decode("utf-8"))
            loginid = (query.get("loginid") or ["anonymous"])[0]
            groupid = (query.get("groupid") or [""])[0]
            session = {"tokeninfo": {"loginid": loginid, "loginip": "127.0.0.1"}}
            if groupid:
                session["groupid"] = groupid
            scope = dict(scope)
            scope["session"] = session
        await self.app(scope, receive, send)


class PushHarness:
    """A real uvicorn server (dynamic free port) hosting a PushServer."""

    def __init__(self, logger):
        self.app = FastAPI()
        self.logger = logger
        self.svr = PushServer(self.app, None, logger)
        self.svr.run()
        self.app.add_middleware(SessionInjectorMiddleware)
        self.config = uvicorn.Config(
            self.app,
            host="127.0.0.1",
            port=0,  # let the OS pick a free port: no fixed/racy port allocation
            log_level="warning",
            lifespan="off",
        )
        self.server = uvicorn.Server(self.config)
        self.port = None
        self._thread = None
        self._stopped = False

    def start(self, timeout=30.0):
        self._thread = threading.Thread(target=self.server.run, name="uvicorn-pushsvr-test", daemon=True)
        self._thread.start()
        deadline = time.monotonic() + timeout
        while not self.server.started:
            if not self._thread.is_alive():
                raise RuntimeError("uvicorn thread exited before reporting startup")
            if time.monotonic() > deadline:
                raise TimeoutError("uvicorn did not start in time")
            time.sleep(0.01)
        self.port = self.server.servers[0].sockets[0].getsockname()[1]
        return self

    @property
    def url(self):
        if self.port is None:
            raise RuntimeError("harness has not been started")
        return "ws://127.0.0.1:{}/".format(self.port)

    async def connect(self, loginid="alice", groupid=None, **options):
        params = {"loginid": loginid}
        if groupid is not None:
            params["groupid"] = groupid
        connect_options = {
            "proxy": None,  # never route loopback traffic through an env proxy
            "max_size": None,
            "ping_interval": None,
            "open_timeout": 15,
        }
        connect_options.update(options)
        return await websockets.connect(self.url + "?" + urlencode(params), **connect_options)

    def connection_count(self):
        return len(self.svr.active_connections)

    def stop(self, timeout=30.0):
        """Stop the push worker and the uvicorn server (idempotent)."""

        if self._stopped:
            return
        self._stopped = True
        self.svr.stopped = True
        worker = self.svr.worker
        if worker is not None and worker.is_alive():
            worker.join(15)
        self.server.should_exit = True
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout)


def wait_until(predicate, timeout=20.0, interval=0.02, message="condition not met"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("{} (waited {}s)".format(message, timeout))


async def await_until(predicate, timeout=20.0, interval=0.02, message="condition not met"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        await asyncio.sleep(interval)
    raise AssertionError("{} (waited {}s)".format(message, timeout))


async def recv_json(ws, timeout=25.0):
    return json.loads(await asyncio.wait_for(ws.recv(), timeout))


async def assert_silent(ws, timeout=0.5):
    try:
        message = await asyncio.wait_for(ws.recv(), timeout)
    except (asyncio.TimeoutError, TimeoutError):
        return
    raise AssertionError("unexpected message: {!r}".format(message))


def has_connection(connections, target):
    return any(conn is target for conn in connections)


class StalledConnection:
    """An unresponsive client: send_json never completes."""

    def __init__(self):
        self.session = {}
        self.closed = False

    async def send_json(self, data):
        await asyncio.sleep(3600)

    async def close(self, code=1000):
        self.closed = True


def forbid_private_loop_use(monkeypatch):
    """Make any asyncio private-loop API called *from PushSvr.py* raise.

    The regression we guard against is PushSvr creating/using its own event
    loop from the broadcast worker thread. Calls from uvicorn/websockets are
    untouched, so the guard cannot produce false positives.
    """

    violations = []

    def called_from_pushsvr():
        frame = sys._getframe(1)
        while frame is not None:
            if os.path.abspath(frame.f_code.co_filename) == PUSHSVR_SOURCE:
                return True
            frame = frame.f_back
        return False

    def guard(name, original):
        def wrapper(*args, **kwargs):
            if called_from_pushsvr():
                violations.append(name)
                raise AssertionError(
                    "PushSvr must not call asyncio.{}(); broadcasts have to target the captured server loop".format(name)
                )
            return original(*args, **kwargs)

        wrapper.__name__ = "guarded_{}".format(name)
        return wrapper

    for name in ("new_event_loop", "get_event_loop", "set_event_loop", "run"):
        original = getattr(asyncio, name, None)
        if original is not None:
            monkeypatch.setattr(asyncio, name, guard(name, original))
    return violations
