"""引擎驱动订阅策略（P1）：默认只订阅显式 codes，extras 显式 opt-in。

背景：datakit 会把 stocks.json 的全市场代码通过 on_parser_sub 广播给 Parser；首期默认
不能因此形成全市场上游连接。本模块锁定：
1. 默认 accept_engine_subscriptions=False，引擎广播的沪深代码也被安全忽略；
2. 只订阅配置里显式给出的 codes；
3. extras.accept_engine_subscriptions=true 时才接受引擎广播；
4. codes 为空且未 opt-in 时目标集合保持 0，不创建 TdxClient；
5. 仓库现有配置文档（deploy/docker/config/datakit/eltdx.yaml）仍可加载。
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from wtpy.apps.EltdxCommon import EltdxConfigError
from wtpy.apps.EltdxConfig import load_parser_config
from wtpy.apps.EltdxParser import EltdxParser

from mock_eltdx import wait_until

REPO_ROOT = Path(__file__).resolve().parents[3]
REPO_CONFIG = REPO_ROOT / "deploy" / "docker" / "config" / "datakit" / "eltdx.yaml"


def _engine_codes(prefix: str, start: int, count: int) -> list[str]:
    return ["%s%06d" % (prefix, index) for index in range(start, start + count)]


def test_default_policy_is_disabled_without_config(factory, clock, engine):
    parser = EltdxParser(
        "eltdx",
        codes=["SSE.600000"],
        client_factory=factory,
        clock=clock,
        poll_timeout=0.01,
        debounce_seconds=0.0,
    )
    parser.init(engine)
    try:
        assert parser.accept_engine_subscriptions is False
        parser.subscribe("SSE.600001")
        assert parser.ignored_codes()["SSE.600001"] == 1
        parser.connect()
        wait_until(lambda: parser.active_subscription() is not None)
        assert parser.active_subscription().codes == ["sh600000"]
        assert factory.calls[-1]["codes"] == ["sh600000"]
        parser.unsubscribe("SSE.600001")  # 未加入目标集合：安全忽略
        assert parser.active_subscription().codes == ["sh600000"]
    finally:
        parser.release()


def test_full_market_broadcast_is_ignored_by_default(factory, clock, engine):
    parser = EltdxParser(
        "eltdx",
        codes=["SSE.600000"],
        client_factory=factory,
        clock=clock,
        poll_timeout=0.01,
        debounce_seconds=0.0,
    )
    parser.init(engine)
    try:
        parser.connect()
        wait_until(lambda: parser.active_subscription() is not None)
        broadcast = _engine_codes("SSE.", 1000, 1500) + _engine_codes("SZSE.", 1, 1500)
        for code in broadcast:
            parser.subscribe(code)
        assert parser.ignored_total() == 3000
        assert len(parser.ignored_codes()) == 3000
        assert parser.health()["gauges"]["subscribed_codes"] == 1.0
        assert parser.active_subscription().codes == ["sh600000"]
        assert len(factory.calls) == 1
        assert factory.calls[0]["codes"] == ["sh600000"]
        assert parser.health()["counters"]["subscribe_rebuilds"] == 0
        assert parser.health()["counters"]["callback_errors"] == 0
    finally:
        parser.release()


def test_empty_codes_default_keeps_zero_targets_and_no_connection(factory, clock, engine):
    parser = EltdxParser(
        "eltdx",
        client_factory=factory,
        clock=clock,
        poll_timeout=0.01,
        debounce_seconds=0.0,
    )
    parser.init(engine)
    try:
        parser.connect()
        time.sleep(0.15)
        assert parser.health()["gauges"]["subscribed_codes"] == 0.0
        assert parser.active_subscription() is None
        assert factory.calls == []
        for code in _engine_codes("SSE.", 1, 200):
            parser.subscribe(code)
        time.sleep(0.15)
        assert factory.calls == []
        assert parser.active_subscription() is None
        assert parser.health()["gauges"]["subscribed_codes"] == 0.0
    finally:
        parser.release()


def test_extras_opt_in_accepts_engine_broadcast(tmp_path, factory, clock, engine):
    path = tmp_path / "eltdx.yaml"
    path.write_text(
        "eltdx:\n"
        "  enabled: true\n"
        "  codes: [\"SSE.600000\"]\n"
        "  accept_engine_subscriptions: true\n",
        encoding="utf-8",
    )
    config = load_parser_config(str(path))
    parser = EltdxParser(
        config.parser_id,
        codes=list(config.codes),
        config=config,
        client_factory=factory,
        clock=clock,
        poll_timeout=0.01,
        debounce_seconds=0.0,
    )
    parser.init(engine)
    try:
        assert parser.accept_engine_subscriptions is True
        parser.connect()
        wait_until(lambda: parser.active_subscription() is not None)
        parser.subscribe("SSE.600001")
        wait_until(
            lambda: parser.active_subscription() is not None
            and set(parser.active_subscription().codes) == {"sh600000", "sh600001"},
            message="opt-in 后引擎广播未生效",
        )
        assert parser.ignored_codes() == {}
    finally:
        parser.release()


def test_extras_string_switch_is_accepted(tmp_path):
    path = tmp_path / "eltdx.yaml"
    path.write_text(
        "eltdx:\n"
        "  enabled: true\n"
        "  accept_engine_subscriptions: \"yes\"\n",
        encoding="utf-8",
    )
    config = load_parser_config(str(path))
    parser = EltdxParser(config.parser_id, config=config)
    try:
        assert parser.accept_engine_subscriptions is True
    finally:
        parser.release()


def test_nested_extras_mapping_is_supported(tmp_path):
    path = tmp_path / "eltdx.yaml"
    path.write_text(
        "eltdx:\n"
        "  enabled: true\n"
        "  extras:\n"
        "    accept_engine_subscriptions: true\n",
        encoding="utf-8",
    )
    config = load_parser_config(str(path))
    assert config.extras["extras"]["accept_engine_subscriptions"] is True
    parser = EltdxParser(config.parser_id, config=config)
    try:
        assert parser.accept_engine_subscriptions is True
    finally:
        parser.release()


def test_invalid_extras_switch_is_rejected(tmp_path):
    path = tmp_path / "eltdx.yaml"
    path.write_text(
        "eltdx:\n"
        "  enabled: true\n"
        "  accept_engine_subscriptions: \"maybe\"\n",
        encoding="utf-8",
    )
    config = load_parser_config(str(path))
    with pytest.raises(EltdxConfigError):
        EltdxParser(config.parser_id, config=config)


def test_repo_config_document_still_loads_and_stays_opt_out():
    if not REPO_CONFIG.is_file():
        pytest.skip("repository eltdx config not present")
    config = load_parser_config(str(REPO_CONFIG))
    assert config.enabled is False
    parser = EltdxParser(config.parser_id, codes=list(config.codes), config=config)
    try:
        assert parser.accept_engine_subscriptions is False
        assert parser.health()["gauges"]["subscribed_codes"] == 0.0
        assert parser.status() == "failed"
    finally:
        parser.release()
