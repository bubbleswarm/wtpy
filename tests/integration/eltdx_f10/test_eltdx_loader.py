"""T04: schema v2 复权事件、WT 乘法通道拒绝规则与精确仿射 K 线。"""

from __future__ import annotations

import ctypes
import os
import sqlite3

import pytest

from wtpy.ExtModuleDefs import BaseExtDataLoader
from wtpy.WtCoreDefs import WTSBarStruct
from wtpy.apps.EltdxCommon import (
    EltdxAdjustmentError,
    EltdxCodeError,
    EltdxConfigError,
)
from wtpy.apps.EltdxDataLoader import EltdxDataLoader
from wtpy.apps.eltdx_f10 import F10Store

from _f10_support import load_fixture


def _event(security: str, date: int, *, hfq_scale: float = 1.0, hfq_offset: float = 0.0, qfq_scale: float = 1.0, qfq_offset: float = 0.0) -> dict:
    return {
        "security": security,
        "event_date": date,
        "event_time": 150000,
        "qfq_scale": qfq_scale,
        "qfq_offset": qfq_offset,
        "hfq_scale": hfq_scale,
        "hfq_offset": hfq_offset,
    }


def _prepare_events(root: str, events: list[dict]) -> None:
    with F10Store.open(root) as store:
        store.ingest_adj_factor_events(events, source_version="3.3.7")


def _prepare_legacy(root: str) -> None:
    with F10Store.open(root) as store:
        store.ingest_adj_factors(load_fixture("adj_factor_sample.json")["records"])


class _Feeder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list, list]] = []

    def __call__(self, stdCode: str, dates: list, factors: list) -> None:
        self.calls.append((stdCode, dates, factors))


class _BarFeeder:
    def __init__(self) -> None:
        self.calls: list[list[dict]] = []

    def __call__(self, pointer, count: int) -> None:
        bars = ctypes.cast(pointer, ctypes.POINTER(WTSBarStruct))
        self.calls.append(
            [
                {
                    "date": bars[index].date,
                    "time": bars[index].time,
                    "open": bars[index].open,
                    "high": bars[index].high,
                    "low": bars[index].low,
                    "close": bars[index].close,
                    "vol": bars[index].vol,
                    "money": bars[index].money,
                }
                for index in range(count)
            ]
        )


def _bars() -> list[dict]:
    return [
        {
            "date": date,
            "reserve": 0,
            "time": 0,
            "open": open_price,
            "high": open_price + 1.0,
            "low": open_price - 1.0,
            "close": open_price + 0.5,
            "settle": 0.0,
            "money": 1000000.0 + date,
            "vol": 1000.0,
            "hold": 0.0,
            "diff": 0.0,
        }
        for date, open_price in ((20200102, 10.0), (20210104, 20.0))
    ]


def _loader(root: str, **kwargs) -> EltdxDataLoader:
    return EltdxDataLoader(root=root, bar_reader=lambda path: _bars(), **kwargs)


def test_loader_is_a_wondertrader_ext_data_loader(data_root) -> None:
    loader = EltdxDataLoader(root=data_root)
    assert isinstance(loader, BaseExtDataLoader)
    assert loader.db_path == os.path.join(data_root, "eltdx_f10.sqlite3")
    assert loader.adjust_mode == "none"


def test_load_adj_factors_feeds_zero_offset_series(data_root) -> None:
    _prepare_events(
        data_root,
        [
            _event("SSE.600000", 20200102, hfq_scale=1.0, hfq_offset=0.0),
            _event("SSE.600000", 20210104, hfq_scale=1.5, hfq_offset=0.0),
            _event("SZSE.000001", 20200601, hfq_scale=2.0, hfq_offset=0.0),
        ],
    )
    loader = _loader(data_root)
    feeder = _Feeder()
    assert loader.load_adj_factors("SSE.600000", feeder) is True
    assert feeder.calls == [("SSE.600000", [20200102, 20210104], [1.0, 1.5])]

    all_calls = _Feeder()
    assert loader.load_adj_factors("", all_calls) is True
    assert [call[0] for call in all_calls.calls] == ["SSE.600000", "SZSE.000001"]


def test_load_adj_factors_rejects_nonzero_offset(data_root) -> None:
    _prepare_events(
        data_root,
        [
            _event("SSE.600000", 20200102, hfq_scale=1.0, hfq_offset=0.15),
            _event("SSE.600000", 20210104, hfq_scale=1.5, hfq_offset=0.0),
        ],
    )
    feeder = _Feeder()
    with pytest.raises(EltdxAdjustmentError) as info:
        _loader(data_root).load_adj_factors("SSE.600000", feeder)
    assert info.value.detail["reason"] == "offset_not_representable"
    assert info.value.detail["event_dates"] == [20200102]
    assert feeder.calls == []


def test_load_adj_factors_missing_database_is_explicit(data_root) -> None:
    feeder = _Feeder()
    with pytest.raises(EltdxAdjustmentError) as info:
        EltdxDataLoader(root=data_root).load_adj_factors("SSE.600000", feeder)
    assert info.value.detail["reason"] == "no_database"
    assert feeder.calls == []


def test_load_adj_factors_legacy_only_is_rejected(data_root) -> None:
    _prepare_legacy(data_root)
    with pytest.raises(EltdxAdjustmentError) as info:
        EltdxDataLoader(root=data_root).load_adj_factors("", _Feeder())
    assert info.value.detail["reason"] == "legacy_single_factor"


def test_load_adj_factors_empty_events_is_rejected(data_root) -> None:
    _prepare_events(data_root, [])
    with pytest.raises(EltdxAdjustmentError) as info:
        EltdxDataLoader(root=data_root).load_adj_factors("SSE.600000", _Feeder())
    assert info.value.detail["reason"] == "no_events"


def test_load_adj_factors_unknown_security_is_rejected(data_root) -> None:
    _prepare_events(data_root, [_event("SSE.600000", 20200102)])
    with pytest.raises(EltdxAdjustmentError) as info:
        EltdxDataLoader(root=data_root).load_adj_factors("SSE.688001", _Feeder())
    assert info.value.detail["reason"] == "no_events"


def test_code_and_feeder_validation(data_root) -> None:
    loader = EltdxDataLoader(root=data_root)
    with pytest.raises(EltdxConfigError):
        loader.load_adj_factors("SSE.600000", None)
    with pytest.raises(EltdxCodeError):
        loader.load_adj_factors("600000", _Feeder())
    with pytest.raises(EltdxCodeError):
        loader.load_adj_factors(600000, _Feeder())


def test_load_final_his_bars_mode_none_passes_through(data_root, tmp_path) -> None:
    loader = _loader(data_root, dsb_root=tmp_path)
    bars = _bars()
    feeder = _BarFeeder()
    loader._bar_reader = lambda path: bars  # noqa: SLF001 - 注入离线读取器
    path = loader._dsb_path("SSE.600000", "d")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(b"offline-dsb-placeholder")

    assert loader.load_final_his_bars("SSE.600000", "d1", feeder) is True
    assert feeder.calls[0][0]["close"] == 10.5
    assert feeder.calls[0][1]["date"] == 20210104


def test_load_final_his_bars_qfq_and_hfq_are_exact(data_root, tmp_path) -> None:
    _prepare_events(
        data_root,
        [
            _event(
                "SSE.600000",
                20200601,
                qfq_scale=0.5,
                qfq_offset=-1.0,
                hfq_scale=2.0,
                hfq_offset=0.25,
            ),
            _event(
                "SSE.600000",
                20210101,
                qfq_scale=1.0,
                qfq_offset=0.0,
                hfq_scale=1.0,
                hfq_offset=0.0,
            ),
        ],
    )
    path_bar = _bars()
    for mode, expected_open, expected_close in (
        ("qfq", round(10.0 * 0.5 - 1.0, 2), round(10.5 * 0.5 - 1.0, 2)),
        ("hfq", round(10.0 * 1.0 + 0.0, 2), round(10.5 * 1.0 + 0.0, 2)),
    ):
        loader = _loader(data_root, dsb_root=tmp_path, adjust_mode=mode)
        loader._bar_reader = lambda path: path_bar  # noqa: SLF001
        path = loader._dsb_path("SSE.600000", "d")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(b"offline-dsb-placeholder")
        feeder = _BarFeeder()
        assert loader.load_final_his_bars("SSE.600000", "d1", feeder) is True
        first = feeder.calls[0][0]
        assert first["open"] == expected_open
        assert first["close"] == expected_close
        assert first["date"] == 20200102  # date 不变
        assert first["vol"] == 1000.0  # vol 不变
        assert first["money"] == 1000000.0 + 20200102  # money 不变


def test_load_final_his_bars_minute_affine_is_rejected(data_root, tmp_path) -> None:
    _prepare_events(data_root, [_event("SSE.600000", 20200102)])
    loader = _loader(data_root, dsb_root=tmp_path, adjust_mode="qfq")
    loader._bar_reader = lambda path: _bars()  # noqa: SLF001
    path = loader._dsb_path("SSE.600000", "m1")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(b"offline-dsb-placeholder")
    with pytest.raises(EltdxAdjustmentError) as info:
        loader.load_final_his_bars("SSE.600000", "m1", _BarFeeder())
    assert info.value.detail["reason"] == "missing_bar_date"


def test_load_final_his_bars_missing_file_returns_false(data_root, tmp_path) -> None:
    loader = _loader(data_root, dsb_root=tmp_path)
    assert loader.load_final_his_bars("SSE.600000", "d1", _BarFeeder()) is False


def test_load_final_his_bars_without_events_is_explicit(data_root, tmp_path) -> None:
    _prepare_events(data_root, [])
    loader = _loader(data_root, dsb_root=tmp_path, adjust_mode="hfq")
    loader._bar_reader = lambda path: _bars()  # noqa: SLF001
    path = loader._dsb_path("SSE.600000", "d")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(b"offline-dsb-placeholder")
    with pytest.raises(EltdxAdjustmentError) as info:
        loader.load_final_his_bars("SSE.600000", "d1", _BarFeeder())
    assert info.value.detail["reason"] == "no_events"


def test_from_config_binds_mode_and_dsb_root(tmp_path) -> None:
    loader = EltdxDataLoader.from_config(
        {"data_root": str(tmp_path), "adjust_mode": "hfq", "dsb_root": str(tmp_path / "dsb")}
    )
    assert loader.adjust_mode == "hfq"
    assert loader.db_path == os.path.join(str(tmp_path), "eltdx_f10.sqlite3")

    nested = EltdxDataLoader.from_config({"extras": {"adjust_mode": "qfq"}})
    assert nested.adjust_mode == "qfq"


def test_invalid_mode_is_rejected(tmp_path) -> None:
    with pytest.raises(EltdxConfigError):
        EltdxDataLoader(root=str(tmp_path), adjust_mode="split")


# ----------------------------------------------------------------------
# D9：v1 老库（只有 adj_factor 单因子表，没有 adj_factor_event）
# ----------------------------------------------------------------------
def _make_v1_db(path: str, *, legacy_rows: int) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("INSERT INTO schema_meta (key, value) VALUES ('schema_version', '1')")
        conn.execute(
            "CREATE TABLE adj_factor ("
            "security TEXT NOT NULL, trade_date INTEGER NOT NULL, factor REAL NOT NULL, "
            "source_version TEXT NOT NULL, updated_ts INTEGER NOT NULL, "
            "PRIMARY KEY (security, trade_date))"
        )
        for index in range(legacy_rows):
            conn.execute(
                "INSERT INTO adj_factor (security, trade_date, factor, source_version, updated_ts) "
                "VALUES ('SSE.600000', ?, 1.5, '3.3.7', 0)",
                (20200102 + index,),
            )
        conn.commit()
    finally:
        conn.close()


def test_v1_legacy_only_db_raises_eltdx_adj_not_storage_error(tmp_path) -> None:
    root = tmp_path / "legacy"
    root.mkdir()
    _make_v1_db(str(root / "eltdx_f10.sqlite3"), legacy_rows=2)
    feeder = _Feeder()
    loader = EltdxDataLoader(root=str(root))
    with pytest.raises(EltdxAdjustmentError) as info:  # 不是 EltdxConfigError/eltdx.storage
        loader.load_adj_factors("SSE.600000", feeder)
    assert info.value.code == "eltdx.adj"
    assert info.value.detail["reason"] == "legacy_single_factor"
    assert info.value.detail["legacy_rows"] == 2
    assert info.value.detail["schema"] == "v1"
    assert feeder.calls == []


def test_v1_empty_legacy_db_raises_no_events(tmp_path) -> None:
    root = tmp_path / "legacy-empty"
    root.mkdir()
    _make_v1_db(str(root / "eltdx_f10.sqlite3"), legacy_rows=0)
    with pytest.raises(EltdxAdjustmentError) as info:
        EltdxDataLoader(root=str(root)).load_adj_factors("", _Feeder())
    assert info.value.code == "eltdx.adj"
    assert info.value.detail["reason"] == "no_events"
    assert info.value.detail["legacy_rows"] == 0


def test_v1_db_affine_bars_also_raise_legacy_reason(tmp_path) -> None:
    root = tmp_path / "legacy-bars"
    root.mkdir()
    _make_v1_db(str(root / "eltdx_f10.sqlite3"), legacy_rows=1)
    loader = EltdxDataLoader(root=str(root), adjust_mode="qfq", dsb_root=tmp_path / "dsb")
    loader._bar_reader = lambda path: _bars()  # noqa: SLF001
    path = loader._dsb_path("SSE.600000", "d")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(b"offline-dsb-placeholder")
    with pytest.raises(EltdxAdjustmentError) as info:
        loader.load_final_his_bars("SSE.600000", "d1", _BarFeeder())
    assert info.value.detail["reason"] == "legacy_single_factor"
