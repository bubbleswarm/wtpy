"""Fixtures for the PushSvr regression tests."""

from __future__ import annotations

import os
import sys
import threading
from uuid import uuid4

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pushsvr_testlib import PushHarness, RecordingLogger, close_logger

from wtpy.monitor.WtLogger import WtLogger


@pytest.fixture()
def thread_errors(monkeypatch):
    """Collect unhandled exceptions from background threads and fail the test."""

    errors = []
    previous = threading.excepthook

    def hook(args):
        errors.append(args)
        previous(args)

    monkeypatch.setattr(threading, "excepthook", hook)
    yield errors
    assert not errors, "unhandled background-thread exception(s): {}".format(
        "; ".join(repr(error.exc_value) for error in errors)
    )


@pytest.fixture()
def logger(tmp_path, monkeypatch, thread_errors):
    """A real WtLogger writing into an isolated temporary working directory."""

    monkeypatch.chdir(tmp_path)
    sink = WtLogger(catName="pushsvr-test-{}".format(uuid4().hex), filename="pushsvr.log")
    recorder = RecordingLogger(sink)
    try:
        yield recorder
    finally:
        close_logger(sink)


@pytest.fixture()
def harness(logger):
    """A started uvicorn server hosting a PushServer on a dynamic port."""

    harness = PushHarness(logger)
    harness.start()
    try:
        yield harness
    finally:
        harness.stop()
        worker = harness.svr.worker
        assert worker is not None
        assert not worker.is_alive(), "push worker thread outlived the harness"
        assert not harness._thread.is_alive(), "uvicorn thread outlived the harness"
