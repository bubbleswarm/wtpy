"""P1 回归：原生调用入口不得向 ctypes 抛异常（Docker 实测 SIGSEGV 场景）。

T08 实测：enabled=true 后 WtDtWrapper.on_parser_sub 会把引擎广播的全部 stdCode
（如 DCE.pp2402）转给 EltdxParser.subscribe；split_full_code 抛出的 EltdxCodeError
一旦穿过 ctypes 回调就会让进程 10-12 秒后 SIGSEGV(139)。本模块锁定修复：
所有原生入口都吞掉异常（去重告警 + ignored 计数），合法 SSE/SZSE 订阅继续工作。
"""
from __future__ import annotations

import pytest

from wtpy.apps.EltdxCommon import EltdxCodeError, split_full_code

from mock_eltdx import wait_until


def test_engine_broadcast_code_really_is_bad_format():
    # 修复前的崩溃输入：带市场但市场未开放，split_full_code 自身会抛 EltdxCodeError
    with pytest.raises(EltdxCodeError):
        split_full_code("DCE.pp2402")


def test_mixed_engine_broadcast_keeps_valid_subscription(
    make_parser, engine, factory, quote_records
):
    parser = make_parser(codes=["SSE.600000"], debounce_seconds=0.0)
    parser.connect()
    wait_until(lambda: parser.active_subscription() is not None)

    # 引擎广播顺序：无关 DCE -> 合法 SSE -> 另一个 DCE
    parser.subscribe("DCE.pp2402")
    parser.subscribe("SSE.600001")
    parser.subscribe("DCE.pp2401")

    wait_until(
        lambda: parser.active_subscription() is not None
        and set(parser.active_subscription().codes) == {"sh600000", "sh600001"},
        message="合法 SSE 订阅未继续生效",
    )
    assert parser.ignored_codes() == {"DCE.pp2402": 1, "DCE.pp2401": 1}
    assert parser.ignored_total() == 2
    counters = parser.health()["counters"]
    assert counters["callback_errors"] == 0
    assert counters["record_errors"] == 0
    assert counters["ticks_received"] == 0

    parser.active_subscription().push(quote_records[0])
    wait_until(lambda: len(engine.pushes) == 1)
    assert engine.pushes[0]["proc_flag"] == 1
    assert parser.status() == "ok"


def test_tick_is_pushed_as_pointer_not_by_value(make_parser, engine, quote_records):
    """D-2 根因回归：原生签名是 WTSTickStruct*，按值传结构体会让 C 端解引用垃圾指针。"""
    parser = make_parser(codes=["SSE.600000"], debounce_seconds=0.0)
    parser.connect()
    wait_until(lambda: parser.active_subscription() is not None)
    parser.active_subscription().push(quote_records[0])
    wait_until(lambda: len(engine.pushes) == 1)
    push = engine.pushes[0]
    assert push["is_pointer"] is True, "必须传 byref(tick)/指针，不能按值传 WTSTickStruct"
    assert getattr(push["tick"], "_obj", None) is not None
    assert push["proc_flag"] == 1


def test_unknown_market_and_malformed_codes_are_ignored(make_parser):
    parser = make_parser()
    for bad in ("XX.000001", "600000", "", "sh60000X", "sh", None, 600000, "DCE.pp2402"):
        parser.subscribe(bad)
        parser.unsubscribe(bad)
    assert parser.ignored_total() == 16
    assert parser.health()["gauges"]["subscribed_codes"] == 0.0
    assert parser.health()["counters"]["callback_errors"] == 0
    assert parser.health()["counters"]["record_errors"] == 0


def test_unsubscribe_invalid_code_does_not_raise_and_valid_removal_works(make_parser, factory):
    parser = make_parser(codes=["SSE.600000", "SSE.600001"], debounce_seconds=0.0)
    parser.connect()
    wait_until(lambda: factory.last_client is not None)
    parser.unsubscribe("DCE.pp2402")
    assert parser.ignored_codes() == {"DCE.pp2402": 1}
    parser.unsubscribe("SSE.600000")
    wait_until(lambda: parser.health()["gauges"]["subscribed_codes"] == 1.0)
    wait_until(
        lambda: parser.active_subscription() is not None
        and parser.active_subscription().codes == ["sh600001"],
        message="合法退订未重建订阅",
    )


def test_all_native_entrypoints_swallow_internal_failures(make_parser, monkeypatch):
    parser = make_parser()

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    for name in (
        "_apply_engine",
        "_start_worker",
        "_stop_worker",
        "_release_resources",
        "_add_target",
        "_remove_target",
    ):
        monkeypatch.setattr(parser, name, boom)

    parser.init(object())
    parser.connect()
    parser.disconnect()
    parser.release()
    parser.subscribe("SSE.600000")
    parser.unsubscribe("SSE.600000")

    assert parser.ignored_total() == 6
    assert set(parser.ignored_codes()) == {
        "<init>",
        "<connect>",
        "<disconnect>",
        "<release>",
        "SSE.600000",
    }
    assert parser.ignored_codes()["SSE.600000"] == 2


def test_push_callback_never_raises_on_garbage_records(make_parser, engine, quote_records):
    parser = make_parser(codes=["SSE.600000"], debounce_seconds=0.0)
    parser.connect()
    wait_until(lambda: parser.active_subscription() is not None)
    subscription = parser.active_subscription()
    for record in (None, {"no_full_code": True}, "garbage", 42, object()):
        subscription.push(record)
    wait_until(lambda: parser.health()["counters"]["ticks_received"] == 5)
    counters = parser.health()["counters"]
    assert counters["ticks_dropped_invalid"] == 5
    assert counters["record_errors"] == 5
    assert counters["callback_errors"] == 0
    assert engine.pushes == []


def test_guard_survives_its_own_recorder_failure(make_parser, monkeypatch):
    parser = make_parser()

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(parser, "_add_target", boom)
    monkeypatch.setattr(parser, "_record_ignored", boom)
    parser.subscribe("DCE.pp2402")  # 记录器也失败时仍不得外抛
    parser.unsubscribe("DCE.pp2402")


def test_on_error_callback_swallows_its_own_failures(make_parser, monkeypatch):
    parser = make_parser(codes=["SSE.600000"], debounce_seconds=0.0)
    parser.connect()
    wait_until(lambda: parser.active_subscription() is not None)

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(parser, "_handle_round_error", boom)
    parser.active_subscription().emit_error(ValueError("upstream failed"))
    assert parser.health()["counters"]["callback_errors"] == 0
