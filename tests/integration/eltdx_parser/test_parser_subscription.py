"""动态订阅与去抖重建契约。"""
from __future__ import annotations

from mock_eltdx import wait_until


def test_debounce_coalesces_subscription_adds(make_parser, factory):
    parser = make_parser(debounce_seconds=0.2)
    parser.connect()
    parser.subscribe("sh600000")
    wait_until(lambda: len(factory.calls) == 1 and parser.active_subscription() is not None)
    first_client = factory.last_client
    parser.subscribe("sz000001")
    parser.subscribe("sz000002")
    wait_until(
        lambda: parser.active_subscription() is not None
        and set(parser.active_subscription().codes) == {"sh600000", "sz000001", "sz000002"}
        and len(factory.calls) == 2,
        message="去抖后未按最新集合重建订阅",
    )
    assert len(factory.calls) == 2, "两次新增必须合并成一次重建"
    assert first_client.closed is True
    assert parser.health()["counters"]["subscribe_rebuilds"] >= 1
    assert parser.health()["gauges"]["subscribed_codes"] == 3.0


def test_pool_size_follows_upstream_codes_per_connection(make_parser, factory):
    codes = ["sz%06d" % index for index in range(1, 151)]
    parser = make_parser(codes=codes, debounce_seconds=0.0)
    parser.connect()
    wait_until(lambda: len(factory.calls) == 1)
    call = factory.calls[0]
    assert len(call["codes"]) == 150
    assert call["pool_size"] == 2, "150 只代码需要 ceil(150/100)=2 个连接"
    assert call["timeout"] == 3.0


def test_unsubscribe_all_closes_connection_without_new_client(make_parser, factory):
    parser = make_parser(codes=["sh600000"], debounce_seconds=0.0)
    parser.connect()
    wait_until(lambda: factory.last_client is not None)
    client = factory.last_client
    parser.unsubscribe("sh600000")
    wait_until(lambda: parser.health()["gauges"]["connections"] == 0.0)
    assert client.closed is True
    assert parser.health()["gauges"]["subscribed_codes"] == 0.0
    assert len(factory.calls) == 1
    assert parser.active_subscription() is None


def test_reconnect_uses_latest_target_set(make_parser, factory):
    parser = make_parser(codes=["sh600000"], debounce_seconds=0.0)
    parser.connect()
    wait_until(lambda: factory.last_client is not None)
    parser.unsubscribe("sh600000")
    parser.subscribe("sz000001")
    wait_until(
        lambda: parser.active_subscription() is not None
        and parser.active_subscription().codes == ["sz000001"],
        message="重建后订阅集合未更新",
    )
    assert parser.health()["gauges"]["subscribed_codes"] == 1.0
