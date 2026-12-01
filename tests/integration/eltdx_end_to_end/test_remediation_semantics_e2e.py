"""T11 修复轮语义回归：订阅策略、v1 老库错误分类、复权锚点 provenance。

这些是 T07–T10 与修复轮定下的口径，产品代码在 `wtpy/apps` 里；本文件只做**集成钉桩**：

* 实时订阅：`extras.accept_engine_subscriptions` 默认 false，引擎广播被安全忽略并计数；
  codes 为空且未开启时目标集合为空、不建立上游连接（显式 opt-in 才由引擎驱动）；
* v1 老库（只有 legacy `adj_factor` 表）：WT 乘法通道必须报
  `eltdx.adj / legacy_single_factor`，不能把「缺表」当存储错误；
* 复权锚点：explicit CLI > 上游响应自带 > null，且 anchor/start 的值与来源随 raw JSON 落库
  （锚点会改变 qfq 数值，必须可审计）。
"""

from __future__ import annotations

import sqlite3
import time

import pytest

from e2e_support import MockClock, MockFactory, RecordingEngine, wait_until

from wtpy.apps import EltdxDataLoader, EltdxParser
from wtpy.apps.EltdxCommon import EltdxAdjustmentError
from wtpy.apps.EltdxConfig import EltdxStorage
from wtpy.apps.eltdx_f10 import F10Store
from wtpy.apps.eltdx_f10.models import ADJUSTMENT_ANCHOR_RULE, build_adj_factor_event


def _make_parser(**kwargs):
    factory = MockFactory()
    kwargs.setdefault("client_factory", factory)
    kwargs.setdefault("clock", MockClock())
    kwargs.setdefault("poll_timeout", 0.01)
    kwargs.setdefault("debounce_seconds", 0.02)
    return EltdxParser("eltdx", **kwargs), factory


def test_engine_subscriptions_are_opt_in():
    """默认只订阅显式 codes；引擎广播安全忽略并计入 ignored_* 指标。"""
    parser, _ = _make_parser(codes=["SSE.600000"])
    try:
        assert parser.accept_engine_subscriptions is False
        assert parser.health()["gauges"]["subscribed_codes"] == 1
        parser.subscribe("SZSE.000001")  # 引擎广播
        assert parser.health()["gauges"]["subscribed_codes"] == 1, "引擎广播不得新增订阅目标"
        # 诊断接口是方法（不在冻结健康 schema 内），不是 property。
        assert parser.ignored_total() == 1
        assert parser.ignored_codes() == {"SZSE.000001": 1}
    finally:
        parser.release()

    opened, _ = _make_parser(codes=[], accept_engine_subscriptions=True)
    try:
        assert opened.accept_engine_subscriptions is True
        opened.subscribe("SZSE.000001")
        assert opened.health()["gauges"]["subscribed_codes"] == 1
        assert opened.ignored_total() == 0
    finally:
        opened.release()


def test_empty_codes_with_opt_in_off_open_no_connection():
    """codes 为空且未开 opt-in：目标集合为空，worker 起来也不建上游连接。"""
    parser, factory = _make_parser(codes=[])
    try:
        parser.init(RecordingEngine())
        assert parser.health()["gauges"]["subscribed_codes"] == 0
        parser.connect()
        time.sleep(0.15)
        assert factory.calls == [], "没有订阅目标时不得建立上游连接"
        assert parser.active_subscription() is None
    finally:
        parser.release()


def test_v1_legacy_database_maps_to_legacy_single_factor(tmp_path):
    """v1 老库没有 adj_factor_event：必须是 eltdx.adj/legacy_single_factor。"""
    root = tmp_path / "v1"
    root.mkdir()
    db_path = root / "eltdx_f10.sqlite3"
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("CREATE TABLE adj_factor (security TEXT, trade_date INTEGER, factor REAL)")
        conn.execute("INSERT INTO adj_factor VALUES ('SSE.600000', 20260101, 1.5)")
        conn.commit()
    finally:
        conn.close()

    loader = EltdxDataLoader(root=str(root))
    with pytest.raises(EltdxAdjustmentError) as info:
        loader.load_adj_factors("SSE.600000", lambda *args: None)
    detail = info.value.as_dict()["detail"]
    assert info.value.code == "eltdx.adj"
    assert detail["reason"] == "legacy_single_factor"
    assert detail["legacy_rows"] == 1
    assert detail["schema"] == "v1"


def _event(event_date: int, **overrides) -> dict:
    record = {
        "security": "SSE.600000",
        "event_date": int(event_date),
        "event_time": 150000,
        "qfq_scale": 1.0,
        "qfq_offset": 0.0,
        "hfq_scale": 1.0,
        "hfq_offset": 0.0,
    }
    record.update(overrides)
    return record


def test_anchor_priority_explicit_then_upstream_then_null():
    # 采集映射层（collector/mapping.affine_factor_records）是显式参数 > 上游响应 > null；
    # 离线 --input 的记录里自带 anchor_* 时视为「已解析值」，record 优先（幂等重导不覆盖 provenance），
    # 显式参数只在该记录没有锚点时补位。
    explicit = build_adj_factor_event(_event(20260101), anchor_date=20261127)
    assert explicit.payload["anchor_date"] == 20261127
    assert explicit.payload["anchor_source"] == "explicit"

    upstream = build_adj_factor_event(
        _event(20260101, anchor_date=20251201, anchor_source="upstream")
    )
    assert upstream.payload["anchor_date"] == 20251201
    assert upstream.payload["anchor_source"] == "upstream"

    missing = build_adj_factor_event(_event(20260101))
    assert missing.payload["anchor_date"] is None
    assert missing.payload["anchor_source"] == "none"
    assert missing.payload["start_date"] is None
    assert missing.payload["start_source"] == "none"

    for record in (explicit, upstream, missing):
        assert record.payload["anchor_rule"] == ADJUSTMENT_ANCHOR_RULE


def test_anchor_fields_are_persisted_in_raw_json(tmp_path):
    """锚点值/来源随 raw JSON 落库：重复采集可审计，改变显式锚点会换 content_hash。"""
    root = tmp_path / "root"
    store = F10Store.open(root)
    try:
        store.ingest_adj_factor_events(
            [
                _event(
                    20260101,
                    anchor_date=20251201,
                    anchor_source="upstream",
                    start_date=20000706,
                    start_source="upstream",
                )
            ],
            source_version="3.3.7",
        )
    finally:
        store.close()

    storage = EltdxStorage.from_root(str(root))
    reader = F10Store.open(root, readonly=True)
    try:
        rows = reader.adj_factor_events("SSE.600000")
    finally:
        reader.close()
    assert len(rows) == 1
    raw_path = storage.raw_json_path("adj_factor_event", "SSE.600000", rows[0]["content_hash"])
    import json

    payload = json.loads(open(raw_path, "r", encoding="utf-8").read())
    assert payload["anchor_date"] == 20251201
    assert payload["anchor_source"] == "upstream"
    assert payload["start_date"] == 20000706
    assert payload["start_source"] == "upstream"
    assert payload["anchor_rule"] == ADJUSTMENT_ANCHOR_RULE
