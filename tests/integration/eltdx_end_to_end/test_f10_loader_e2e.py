"""复权 loader：F10 SQLite(adj_factor_event) → WT 两条通道的真实链路。

契约 13.1 / 十四节的分工：

* `load_adj_factors` 只承载「全部 hfq_offset=0 的乘法后复权」，先由
  `wt_multiplicative_series` 判定；不可表达时抛 `eltdx.adj`，**禁止 scale-only 降级**；
* 前复权与含 offset 的精确复权走 `load_final_his_bars`：读未复权 DSB，按事件日逐根
  仿射（价格 = round(raw*scale+offset, 2)），只改 OHLC，不回写 DSB。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from e2e_support import adj_event_responses, sync_all_f10

from wtpy.apps import EltdxDataLoader
from wtpy.apps.EltdxCommon import EltdxAdjustmentError, EltdxCodeError, EltdxConfigError
from wtpy.apps.EltdxHistory import dsb_path_for


def _securities() -> tuple[str, str]:
    """返回 (乘法通道可表达的安全码, 含非零 hfq_offset 的安全码)。"""
    multiplicative = ""
    offset = ""
    for response in adj_event_responses():
        items = response.get("items", ())
        if items and all(abs(float(item["hfq_offset"])) == 0.0 for item in items):
            multiplicative = multiplicative or str(response["security"])
        else:
            offset = offset or str(response["security"])
    assert multiplicative and offset, "夹具必须同时覆盖纯送转与含 offset 两种事件"
    return multiplicative, offset


def _bar(trade_date: int, close: float) -> dict:
    """未复权 DSB 行（字段与 BAR_FIELDS 对齐，含 reserve）。"""
    return {
        "date": int(trade_date),
        "reserve": 0,
        "time": 0,
        "open": 10.0,
        "high": 10.5,
        "low": 9.9,
        "close": float(close),
        "settle": 0.0,
        "money": 102000.0,
        "vol": 100.0,
        "hold": 0.0,
        "diff": 0.0,
    }


def _write_stub_dsb(dsb_root: Path, period: str) -> str:
    path = dsb_path_for(str(dsb_root), period, "SSE.600000")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Path(path).write_bytes(b"stub")
    return path


def test_multiplicative_channel_feeds_hfq_series(tmp_path):
    root = tmp_path / "root"
    assert sync_all_f10(root)[0] == 0
    security, _ = _securities()
    loader = EltdxDataLoader(root=str(root))
    assert loader.adjust_mode == "none", "默认必须是 none 直通"
    assert loader.db_path == str(root / "eltdx_f10.sqlite3")

    received = []

    def feeder(stdCode, dates, factors):
        received.append((stdCode, list(dates), list(factors)))

    assert loader.load_adj_factors(security, feeder) is True
    assert len(received) == 1
    std_code, dates, factors = received[0]
    assert std_code == security
    assert dates == sorted(dates) and len(dates) >= 1
    assert all(isinstance(date, int) for date in dates)
    assert all(float(factor) > 0 for factor in factors)


def test_cash_dividend_offsets_are_rejected_not_degraded(tmp_path):
    """含现金分红（hfq_offset != 0）时乘法通道必须显式失败，不许 scale-only。"""
    root = tmp_path / "root"
    assert sync_all_f10(root)[0] == 0
    _, offset_security = _securities()
    loader = EltdxDataLoader(root=str(root))

    with pytest.raises(EltdxAdjustmentError) as info:
        loader.load_adj_factors(offset_security, lambda *args: None)
    assert info.value.code == "eltdx.adj"
    assert "hfq_offset" in str(info.value), "报错必须点名非零 offset，而不是静默降级"


def test_missing_database_is_refused_not_passthrough(tmp_path):
    loader = EltdxDataLoader(root=str(tmp_path / "empty"))
    with pytest.raises(EltdxAdjustmentError) as info:
        loader.load_adj_factors("SSE.600000", lambda *args: None)
    assert info.value.code == "eltdx.adj"
    assert not os.path.exists(loader.db_path), "只读 loader 不得建库"


def test_loader_rejects_bare_code(tmp_path):
    loader = EltdxDataLoader(root=str(tmp_path / "root"))
    with pytest.raises(EltdxCodeError):
        loader.load_adj_factors("600000", lambda *args: None)


def test_loader_requires_a_feeder(tmp_path):
    loader = EltdxDataLoader(root=str(tmp_path / "root"))
    with pytest.raises(EltdxConfigError):
        loader.load_adj_factors("SSE.600000", None)
    with pytest.raises(EltdxConfigError):
        loader.load_final_his_bars("SSE.600000", "day", None)


def test_final_his_bars_none_mode_is_passthrough(tmp_path):
    """mode=none 直通：读未复权 DSB，把 bars 以 POINTER(WTSBarStruct) 交给 feeder。"""
    dsb_root = tmp_path / "storage"
    _write_stub_dsb(dsb_root, "d")
    bars = [_bar(20260105, 10.2), _bar(20260106, 10.3)]
    loader = EltdxDataLoader(
        root=str(tmp_path / "root"),
        dsb_root=str(dsb_root),
        bar_reader=lambda _path: [dict(bar) for bar in bars],
    )

    received = []
    assert loader.load_final_his_bars(
        "SSE.600000", "day", lambda pointer, count: received.append((pointer, count))
    ) is True
    assert len(received) == 1
    pointer, count = received[0]
    assert count == 2
    assert pointer[0].close == pytest.approx(10.2)
    assert pointer[1].close == pytest.approx(10.3)
    assert pointer[0].open == pytest.approx(10.0)


def test_final_his_bars_returns_false_without_dsb(tmp_path):
    loader = EltdxDataLoader(root=str(tmp_path / "root"), dsb_root=str(tmp_path / "storage"))
    assert loader.load_final_his_bars("SSE.600000", "day", lambda *args: None) is False


def test_final_his_bars_rejects_minute_adjustment(tmp_path):
    """分钟线 date 是 19900101 基准，非 none 模式必须显式失败，不能错按事件日复权。"""
    dsb_root = tmp_path / "storage"
    _write_stub_dsb(dsb_root, "m1")
    loader = EltdxDataLoader(
        root=str(tmp_path / "root"),
        dsb_root=str(dsb_root),
        adjust_mode="qfq",
        bar_reader=lambda _path: [_bar(19900101, 10.2)],
    )
    with pytest.raises(EltdxAdjustmentError) as info:
        loader.load_final_his_bars("SSE.600000", "1m", lambda *args: None)
    assert info.value.code == "eltdx.adj"
