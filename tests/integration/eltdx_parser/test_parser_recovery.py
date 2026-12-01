"""断线退避恢复与 on_error 回调契约。"""
from __future__ import annotations

from mock_eltdx import ConnectionClosedError, wait_until


def test_connect_failures_retry_with_backoff_then_recover(make_parser, factory):
    factory.fail_remaining = 2
    parser = make_parser(codes=["sh600000"], debounce_seconds=0.0, backoff_initial=0.01, backoff_max=0.02)
    parser.connect()
    wait_until(lambda: parser.active_subscription() is not None, message="退避后未恢复订阅")
    assert len(factory.calls) == 3, "两次失败加一次成功"
    assert parser.health()["counters"]["reconnects"] == 1
    assert parser.health()["gauges"]["connections"] == 1.0


def test_reconnect_max_attempts_stops_worker_with_failed_status(make_parser, factory):
    factory.fail_remaining = 5
    parser = make_parser(
        codes=["sh600000"],
        debounce_seconds=0.0,
        backoff_initial=0.005,
        backoff_max=0.01,
        max_attempts=2,
    )
    parser.connect()
    wait_until(lambda: parser.health()["gauges"]["worker_running"] == 0.0, message="worker 未按上限退出")
    assert len(factory.calls) == 2
    assert parser.status() == "failed"


def test_on_error_callback_counts_and_reconnects(make_parser, factory):
    parser = make_parser(codes=["sh600000"], debounce_seconds=0.0)
    parser.connect()
    wait_until(lambda: parser.active_subscription() is not None)
    first = parser.active_subscription()
    first.emit_error(ValueError("callback exploded"))
    wait_until(lambda: parser.health()["counters"]["callback_errors"] == 1)
    wait_until(lambda: parser.health()["counters"]["reconnects"] >= 1)
    wait_until(
        lambda: parser.active_subscription() is not None and parser.active_subscription() is not first,
        message="on_error 后未重建订阅",
    )


def test_stop_is_prompt_with_pending_reconnect(make_parser, factory):
    factory.fail_remaining = 100
    parser = make_parser(codes=["sh600000"], debounce_seconds=0.0, backoff_initial=0.2, backoff_max=0.2)
    parser.connect()
    wait_until(lambda: len(factory.calls) >= 1)
    parser.disconnect()
    assert parser.health()["gauges"]["worker_running"] == 0.0
    assert parser.active_subscription() is None
