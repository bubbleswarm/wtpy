"""五档映射、去重、跨日/重连基线与健康指标契约。"""
from __future__ import annotations

import copy

import pytest

from mock_eltdx import ConnectionClosedError, PushOverflowError, wait_until


def _connect_with(parser):
    parser.connect()
    wait_until(lambda: parser.active_subscription() is not None)
    return parser.active_subscription()


def test_five_level_mapping_units_and_proc_flag(make_parser, engine, quote_records):
    parser = make_parser(codes=["sh600000"], debounce_seconds=0.0)
    subscription = _connect_with(parser)
    subscription.push(quote_records[0])
    wait_until(lambda: len(engine.pushes) == 1)
    push = engine.pushes[0]
    assert push["parser_id"] == "eltdx"
    assert push["proc_flag"] == 1, "uProcFlag 必须固定为 1（完整快照）"
    assert push["is_pointer"] is True, "必须传 WTSTickStruct 指针（byref），不能按值传结构体"
    tick = engine.tick(0)
    assert tick.exchg == b"SSE"
    assert tick.code == b"600000"
    assert tick.price == pytest.approx(11.10)
    assert tick.pre_close == pytest.approx(11.11)
    assert tick.open == pytest.approx(11.20)
    assert tick.bid_price_0 == pytest.approx(11.10)
    assert tick.bid_price_4 == pytest.approx(11.06)
    assert tick.ask_price_0 == pytest.approx(11.11)
    assert tick.ask_price_4 == pytest.approx(11.15)
    for slot in range(5, 10):
        assert getattr(tick, "bid_price_%d" % slot) == 0.0
        assert getattr(tick, "ask_qty_%d" % slot) == 0.0
    assert tick.bid_qty_0 == pytest.approx(362 * 100)
    assert tick.ask_qty_0 == pytest.approx(7836 * 100)
    assert tick.total_volume == pytest.approx(929043 * 100)
    assert tick.volume == pytest.approx(1200 * 100)
    assert tick.total_turnover == pytest.approx(1031951488.0)
    assert tick.action_date == 20261130
    assert tick.trading_date == 20261130
    assert tick.action_time == 93001000
    assert tick.open_interest == 0.0
    assert parser.health()["counters"]["ticks_pushed"] == 1


def test_duplicate_content_is_dropped(make_parser, engine, quote_records):
    parser = make_parser(codes=["sh600000"], debounce_seconds=0.0)
    subscription = _connect_with(parser)
    subscription.push(quote_records[0])
    subscription.push(quote_records[0])
    wait_until(lambda: parser.health()["counters"]["ticks_dropped_duplicate"] == 1)
    assert len(engine.pushes) == 1
    assert parser.health()["counters"]["ticks_pushed"] == 1


def test_same_second_price_change_is_pushed(make_parser, engine, quote_records):
    parser = make_parser(codes=["sh600000"], debounce_seconds=0.0)
    subscription = _connect_with(parser)
    changed = copy.deepcopy(quote_records[0])
    changed["last_price"] = 11.12
    subscription.push(quote_records[0])
    subscription.push(changed)
    wait_until(lambda: len(engine.pushes) == 2)
    assert engine.tick(1).price == pytest.approx(11.12)


def test_sixth_level_record_is_rejected(make_parser, engine, quote_records):
    parser = make_parser(codes=["sh600000"], debounce_seconds=0.0)
    subscription = _connect_with(parser)
    bad = copy.deepcopy(quote_records[0])
    bad["buy_levels"].append({"price": 11.05, "volume": 10, "price_delta_raw": -5})
    subscription.push(bad)
    wait_until(lambda: parser.health()["counters"]["ticks_dropped_invalid"] == 1)
    counters = parser.health()["counters"]
    assert counters["record_errors"] == 1
    assert counters["ticks_pushed"] == 0
    assert engine.pushes == []


def test_out_of_session_time_record_is_rejected(make_parser, engine, quote_records):
    parser = make_parser(codes=["sh600000"], debounce_seconds=0.0)
    subscription = _connect_with(parser)
    late = copy.deepcopy(quote_records[0])
    late["update_time_raw"] = 200000
    subscription.push(late)
    wait_until(lambda: parser.health()["counters"]["ticks_dropped_invalid"] == 1)
    assert parser.health()["counters"]["record_errors"] == 1
    assert engine.pushes == []


def test_records_outside_target_set_are_ignored(make_parser, engine, quote_records):
    parser = make_parser(codes=["sh600000"], debounce_seconds=0.0)
    subscription = _connect_with(parser)
    subscription.push(quote_records[1])
    wait_until(lambda: parser.health()["counters"]["ticks_received"] == 1)
    counters = parser.health()["counters"]
    assert counters["ticks_pushed"] == 0
    assert counters["ticks_dropped_invalid"] == 0
    assert counters["callback_errors"] == 0
    assert engine.pushes == []


def test_push_overflow_sets_gap_counter_and_reconnects(make_parser, engine, quote_records):
    parser = make_parser(codes=["sh600000"], debounce_seconds=0.0)
    subscription = _connect_with(parser)
    subscription.push(quote_records[0])
    wait_until(lambda: len(engine.pushes) == 1)
    subscription.fail(PushOverflowError("queue overflow"))
    wait_until(lambda: parser.health()["counters"]["push_gaps"] == 1)
    wait_until(lambda: parser.health()["counters"]["reconnects"] >= 1)
    assert parser.status() == "degraded"


def test_transport_error_reconnects_and_resets_baseline(make_parser, engine, quote_records):
    parser = make_parser(codes=["sh600000"], debounce_seconds=0.0)
    subscription = _connect_with(parser)
    subscription.push(quote_records[0])
    wait_until(lambda: len(engine.pushes) == 1)
    subscription.fail(ConnectionClosedError("closed by peer"))
    wait_until(lambda: parser.health()["counters"]["reconnects"] >= 1)
    wait_until(
        lambda: parser.active_subscription() is not None
        and parser.active_subscription() is not subscription,
        message="重连后未建立新的订阅",
    )
    assert parser.health()["counters"]["snapshots_resynced"] >= 1
    parser.active_subscription().push(quote_records[0])
    wait_until(lambda: len(engine.pushes) == 2, message="重连后同一内容必须重新推送")


def test_cross_day_rolls_session_and_resets_baseline(make_parser, engine, clock, quote_records):
    parser = make_parser(codes=["sh600000"], debounce_seconds=0.0)
    subscription = _connect_with(parser)
    subscription.push(quote_records[0])
    subscription.push(quote_records[0])
    wait_until(lambda: parser.health()["counters"]["ticks_dropped_duplicate"] == 1)
    assert len(engine.pushes) == 1
    clock.set_moment(2026, 12, 1)
    subscription.push(quote_records[0])
    wait_until(lambda: len(engine.pushes) == 2, message="跨日后同一内容必须重新推送")
    assert parser.health()["gauges"]["last_quote_action_date"] == 20261201.0
    assert engine.tick(1).action_date == 20261201


def test_health_status_transitions(make_parser, quote_records):
    parser = make_parser()
    assert parser.status() == "failed"
    parser.connect()
    wait_until(lambda: parser.status() == "stale")
    parser.subscribe("sh600000")
    wait_until(lambda: parser.active_subscription() is not None)
    parser.active_subscription().push(quote_records[0])
    wait_until(lambda: parser.status() == "ok", message="收到 tick 后状态应为 ok")
    parser.active_subscription().fail(PushOverflowError("boom"))
    wait_until(lambda: parser.status() == "degraded")


def test_records_before_init_are_counted_as_callback_errors(make_parser, quote_records):
    parser = make_parser(init=False, codes=["sh600000"], debounce_seconds=0.0)
    parser.connect()
    wait_until(lambda: parser.active_subscription() is not None)
    parser.active_subscription().push(quote_records[0])
    wait_until(lambda: parser.health()["counters"]["callback_errors"] == 1)
    assert parser.health()["counters"]["ticks_pushed"] == 0
