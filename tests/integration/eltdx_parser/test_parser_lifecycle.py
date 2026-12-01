"""生命周期契约：init / connect / disconnect / release / from_config。"""
from __future__ import annotations

import threading
import time

import pytest

from wtpy import ExtModuleDefs
from wtpy.apps.EltdxCommon import EltdxConfigError
from wtpy.apps.EltdxParser import WORKER_THREAD_NAME, EltdxParser

from mock_eltdx import wait_until

CONFIG_TEMPLATE = """
eltdx:
  enabled: {enabled}
  codes: ["sh600000", "sz000001"]
  timeout: 3.0
  pool_size: 2
  subscribe_debounce_ms: 0
"""


def _live_workers():
    return [
        item
        for item in threading.enumerate()
        if item.name == WORKER_THREAD_NAME and item.is_alive()
    ]


def test_parser_is_a_base_ext_parser(make_parser):
    parser = make_parser()
    assert isinstance(parser, ExtModuleDefs.BaseExtParser)
    assert parser.id() == "eltdx"
    assert "EltdxParser" in repr(parser)


def test_init_does_not_connect_and_health_is_failed(make_parser, factory):
    parser = make_parser(codes=["sh600000"])
    assert factory.calls == []
    assert parser.health()["status"] == "failed"
    assert parser.health()["gauges"]["worker_running"] == 0.0


def test_connect_is_idempotent(make_parser, factory):
    parser = make_parser(codes=["sh600000"], debounce_seconds=0.0)
    parser.connect()
    parser.connect()
    wait_until(lambda: factory.last_client is not None)
    time.sleep(0.1)
    assert len(factory.calls) == 1
    assert len(_live_workers()) == 1
    assert parser.health()["gauges"]["worker_running"] == 1.0


def test_disconnect_and_release_are_idempotent(make_parser, factory):
    parser = make_parser(codes=["sh600000"], debounce_seconds=0.0)
    parser.connect()
    wait_until(lambda: parser.active_subscription() is not None)
    client = factory.last_client
    started = time.monotonic()
    parser.disconnect()
    assert time.monotonic() - started < 3.0
    assert parser.active_subscription() is None
    assert parser.health()["gauges"]["worker_running"] == 0.0
    assert parser.health()["gauges"]["connections"] == 0.0
    assert client.closed is True
    parser.disconnect()
    parser.release()
    parser.release()
    assert parser.health()["gauges"]["subscribed_codes"] == 0.0
    assert parser.health()["status"] == "failed"


def test_from_config_builds_parser_with_config_codes(tmp_path):
    path = tmp_path / "eltdx.yaml"
    path.write_text(CONFIG_TEMPLATE.format(enabled="true"), encoding="utf-8")
    parser = EltdxParser.from_config(str(path))
    try:
        assert parser.id() == "eltdx"
        assert parser.health()["gauges"]["subscribed_codes"] == 2.0
        assert parser.health()["status"] == "failed"
    finally:
        parser.release()


def test_from_config_rejects_disabled_document(tmp_path):
    path = tmp_path / "eltdx.yaml"
    path.write_text(CONFIG_TEMPLATE.format(enabled="false"), encoding="utf-8")
    with pytest.raises(EltdxConfigError):
        EltdxParser.from_config(str(path))


def test_from_config_rejects_missing_file(tmp_path):
    with pytest.raises(EltdxConfigError):
        EltdxParser.from_config(str(tmp_path / "missing.yaml"))


def test_subscribe_ignores_disabled_market_without_raising(make_parser):
    parser = make_parser()
    parser.subscribe("bj430047")
    parser.subscribe("bj430047")
    assert parser.health()["gauges"]["subscribed_codes"] == 0.0
    assert parser.ignored_codes()["bj430047"] == 2
    assert parser.ignored_total() == 2
    assert parser.health()["counters"]["callback_errors"] == 0
