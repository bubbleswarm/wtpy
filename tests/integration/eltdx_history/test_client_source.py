"""真实 eltdx 3.3.7 KlineBar/KlineSeries 形状的适配层测试（离线）。

真实证据：outputs/eltdx/data/probe_bars_api.json（T10 实测 eltdx 3.3.7）。
"""

from __future__ import annotations

import json
import os
import types
from datetime import datetime, timedelta

import pytest

import wtpy.apps.EltdxHistory as history
from wtpy.apps.EltdxCommon import EltdxDependencyError, EltdxRecordError, bar_to_wt_fields
from wtpy.apps.EltdxConfig import EltdxConfigError
from wtpy.apps.EltdxHistory import (
    BARS_ADJUST_MODE,
    MAX_BARS_PAGE_SIZE,
    MAX_BARS_START,
    EltdxClientBarSource,
    EltdxHistoryError,
    build_eltdx_client,
    close_eltdx_client,
)

from _real_shapes import CST, FakeClient, KlineBar, day_bar, minute_bar

pytestmark = pytest.mark.eltdx_history


def test_minute_bar_is_normalized_for_public_mapping():
    client = FakeClient([minute_bar(9, 31)])
    page = EltdxClientBarSource(client).fetch("sh600000", "1m", 20261130, 20261130, 0, 200)
    assert page.bars == [
        {
            "trade_date": 20261130,
            "bar_time": 93100,
            "open": 10.0,
            "high": 10.1,
            "low": 9.9,
            "close": 10.05,
            "amount": 12000.0,
            "volume_hand": 12.0,
        }
    ]
    fields = bar_to_wt_fields("1m", page.bars[0])
    assert fields["date"] == 19900101
    assert fields["time"] == 931
    assert fields["vol"] == 1200.0
    assert fields["money"] == 12000.0


def test_day_bar_keeps_upstream_time_but_public_mapping_uses_date():
    page = EltdxClientBarSource(FakeClient([day_bar(0)])).fetch(
        "sh600000", "day", 20261102, 20261102, 0, 200
    )
    assert page.bars[0]["bar_time"] == 150000  # 上游日线时间戳 15:00:00
    fields = bar_to_wt_fields("day", page.bars[0])
    assert (fields["date"], fields["time"]) == (20261102, 0)
    assert fields["vol"] == 10000.0


def test_request_uses_real_eltdx_signature():
    client = FakeClient([day_bar(0)])
    EltdxClientBarSource(client).fetch("sh600000", "day", 20261102, 20261102, 0, 200)
    assert client.bars.calls == [
        {
            "code": "sh600000",
            "period": "day",
            "start": 0,
            "count": 200,
            "adjust": BARS_ADJUST_MODE,
            "all_pages": False,
        }
    ]


def test_page_geometry_maps_to_start_offset_and_clamps_count():
    source = EltdxClientBarSource(FakeClient())
    assert source.page_geometry(0, 500) == (0, 500)
    assert source.page_geometry(2, 500) == (1000, 500)
    assert source.page_geometry(1, 2000) == (MAX_BARS_PAGE_SIZE, MAX_BARS_PAGE_SIZE)
    with pytest.raises(EltdxConfigError):
        source.page_geometry(-1, 100)
    with pytest.raises(EltdxConfigError):
        source.page_geometry(0, 0)


def test_pagination_offsets_and_empty_page_termination():
    bars = [day_bar(index) for index in range(5)]  # 2026-11-02 .. 11-06
    client = FakeClient(bars)
    source = EltdxClientBarSource(client)
    first = source.fetch("sh600000", "day", 20261101, 20261106, 0, 2)
    second = source.fetch("sh600000", "day", 20261101, 20261106, 1, 2)
    third = source.fetch("sh600000", "day", 20261101, 20261106, 2, 2)
    empty = source.fetch("sh600000", "day", 20261101, 20261106, 3, 2)
    assert [row["trade_date"] for row in first.bars] == [20261105, 20261106]
    assert [row["trade_date"] for row in second.bars] == [20261103, 20261104]
    assert [row["trade_date"] for row in third.bars] == [20261102]
    assert empty.bars == []
    assert empty.has_more is False
    assert [call["start"] for call in client.bars.calls] == [0, 2, 4, 6]


def test_has_more_stops_once_page_reaches_start_date():
    bars = [day_bar(index) for index in range(5)]
    source = EltdxClientBarSource(FakeClient(bars))
    page = source.fetch("sh600000", "day", 20261105, 20261106, 0, 5)
    assert [row["trade_date"] for row in page.bars] == [20261105, 20261106]
    assert page.has_more is False  # 本页最老 11-02 已越过 start_date


def test_has_more_true_while_page_still_newer_than_window():
    bars = [day_bar(index) for index in range(10)]  # 11-02 .. 11-11
    source = EltdxClientBarSource(FakeClient(bars))
    page = source.fetch("sh600000", "day", 20261104, 20261105, 0, 3)
    assert page.bars == []  # 最近 3 根 11-09..11-11 都在窗口右侧
    assert page.has_more is True  # 还有更老的历史页可翻


def test_window_filter_drops_rows_outside_range():
    bars = [day_bar(index) for index in range(10)]
    page = EltdxClientBarSource(FakeClient(bars)).fetch(
        "sh600000", "day", 20261104, 20261106, 0, 20
    )
    assert [row["trade_date"] for row in page.bars] == [20261104, 20261105, 20261106]


def test_missing_bars_attribute_is_history_error():
    client = types.SimpleNamespace(bars=types.SimpleNamespace(get=lambda *a, **k: object()))
    with pytest.raises(EltdxHistoryError):
        EltdxClientBarSource(client).fetch("sh600000", "day", 20261101, 20261102, 0, 10)


def test_non_datetime_time_is_record_error():
    bad = KlineBar("2026-11-30", 10.0, 10.0, 10.0, 10.0, 1.0, 100.0)
    with pytest.raises(EltdxRecordError):
        EltdxClientBarSource(FakeClient([bad])).fetch("sh600000", "day", 20261130, 20261130, 0, 10)


def test_non_none_adjust_mode_is_rejected():
    with pytest.raises(EltdxConfigError):
        EltdxClientBarSource(FakeClient(), adjust="qfq")


def test_series_adjust_mode_mismatch_is_rejected():
    source = EltdxClientBarSource(FakeClient([day_bar(0)], adjust_mode="forward"))
    with pytest.raises(EltdxHistoryError) as info:
        source.fetch("sh600000", "day", 20261102, 20261102, 0, 10)
    assert "adjust" in str(info.value)


def test_source_version_comes_from_package_not_client():
    client = FakeClient()
    assert EltdxClientBarSource(client).source_version == "eltdx:unknown"
    assert EltdxClientBarSource(client, source_version="eltdx:3.3.7-test").source_version == "eltdx:3.3.7-test"
    original = history.require_eltdx
    try:
        history.require_eltdx = lambda module=None: "3.3.7"
        assert EltdxClientBarSource(client).source_version == "eltdx:3.3.7"
    finally:
        history.require_eltdx = original


def test_build_client_requires_installed_eltdx():
    with pytest.raises(EltdxDependencyError) as info:
        build_eltdx_client()
    assert getattr(info.value, "code", None) == "eltdx.dependency"


def test_build_client_uses_package_client_and_timeout(monkeypatch):
    class RecordingClient:
        def __init__(self, *, timeout):
            self.timeout = timeout

    module = types.SimpleNamespace(Client=RecordingClient)
    monkeypatch.setattr(history, "require_eltdx", lambda module=None: "3.3.7")
    client = build_eltdx_client(timeout=7.5, module=module)
    assert isinstance(client, RecordingClient)
    assert client.timeout == 7.5


def test_close_client_is_idempotent_and_tolerant():
    client = FakeClient()
    close_eltdx_client(client)
    close_eltdx_client(client)
    assert client.closed == 2
    close_eltdx_client(object())  # 没有 close 不抛

    class Exploding:
        def close(self):
            raise RuntimeError("boom")

    close_eltdx_client(Exploding())


def test_importer_end_to_end_with_real_shaped_client(make_importer, memory_store, tmp_path):
    from wtpy.apps.EltdxHistory import dsb_path_for

    bars = [day_bar(index) for index in range(29)]  # 2026-11-02 .. 11-30
    client = FakeClient(bars)
    source = EltdxClientBarSource(client, source_version="eltdx:3.3.7-test")
    report = make_importer(source, page_size=5).run(["SSE.600000"], "day", 20261111, 20261115)
    entry = report["codes"][0]
    assert entry["status"] == "ok"
    assert entry["fetched"] == 5
    assert entry["added"] == 5
    assert entry["missing"] == 0
    assert entry["pages"] == 5  # 3 个空过滤页 + 命中页 + 越过 start_date 的收尾页
    stored = memory_store.bars(dsb_path_for(tmp_path, "d", "SSE.600000"))
    assert [row["date"] for row in stored] == [
        20261111,
        20261112,
        20261113,
        20261114,
        20261115,
    ]
    assert all(call["adjust"] == "none" for call in client.bars.calls)


def test_importer_window_without_data_reports_missing(make_importer, memory_store):
    client = FakeClient([day_bar(index) for index in range(5)])  # 11-02..11-06
    source = EltdxClientBarSource(client, source_version="eltdx:3.3.7-test")
    entry = make_importer(source, page_size=2).run(["SSE.600000"], "day", 20260101, 20260105)["codes"][0]
    assert entry["status"] == "empty"
    assert entry["missing"] == 1
    assert entry["fetched"] == 0
    assert memory_store.write_count == 0


_HERE = os.path.dirname(os.path.abspath(__file__))
_REAL_SAMPLE = os.path.join(_HERE, "real_bars_sample.json")


def _real_sample() -> dict:
    with open(_REAL_SAMPLE, "r", encoding="utf-8") as handle:
        return json.load(handle)


def test_real_t10_samples_normalize_to_frozen_mapping():
    """用 T10 真实返回采样（冻结在 real_bars_sample.json）验证适配层与公共映射。"""
    sample = _real_sample()
    assert sample["facts"]["max_kline_page_size"] == MAX_BARS_PAGE_SIZE == 800
    assert sample["facts"]["start_max"] == MAX_BARS_START == 65535
    for period, payload in sample["samples"].items():
        bar = KlineBar(
            datetime.fromisoformat(payload["time"]),
            payload["open"],
            payload["high"],
            payload["low"],
            payload["close"],
            payload["volume_lots"],
            payload["amount"],
        )
        source = EltdxClientBarSource(FakeClient([bar]), source_version="eltdx:3.3.7")
        page = source.fetch("sh600000", period, 20261130, 20261130, 0, 200)
        assert len(page.bars) == 1
        fields = bar_to_wt_fields(period, page.bars[0])
        expected = payload["expected_wt"]
        assert (fields["date"], fields["time"]) == (expected["date"], expected["time"])
        assert fields["vol"] == expected["vol"]
        assert fields["money"] == expected["money"]


def test_intraday_import_pages_through_same_day(make_importer, memory_store, tmp_path):
    """分钟线窗口同一天：oldest trade_date == start_date 不能提前终止。"""
    from wtpy.apps.EltdxHistory import dsb_path_for

    base = datetime(2026, 11, 30, 9, 30, tzinfo=CST)
    bars = [
        KlineBar(base + timedelta(minutes=index), 10.0, 10.1, 9.9, 10.05, 1.0, 1000.0)
        for index in range(240)
    ]
    source = EltdxClientBarSource(FakeClient(bars), source_version="eltdx:3.3.7-test")
    entry = make_importer(source, page_size=100).run(
        ["SSE.600000"], "1m", 20261130, 20261130
    )["codes"][0]
    assert entry["status"] == "ok"
    assert entry["fetched"] == 240
    assert entry["added"] == 240
    assert entry["pages"] == 4  # 3 页数据 + 末尾空页终止
    stored = memory_store.bars(dsb_path_for(tmp_path, "m1", "SSE.600000"))
    assert len(stored) == 240
    assert stored[0]["time"] == 930
    assert stored[-1]["time"] == 1329


def test_start_beyond_u16_limit_returns_empty_page():
    client = FakeClient([day_bar(0)])
    page = EltdxClientBarSource(client).fetch("sh600000", "day", 20260101, 20260102, 82, 800)
    assert page.bars == []
    assert page.has_more is False
    assert client.bars.calls == []  # 不向上游发非法 start（u16 上限 65535）
