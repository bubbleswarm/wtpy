"""周期、时间、量额单位与未复权基准在历史回补里的落地。"""

from __future__ import annotations

import pytest

from wtpy.apps.EltdxCommon import BAR_PERIOD_MAP, EltdxRecordError
from wtpy.apps.EltdxConfig import HISTORY_CLI_MODULE, HISTORY_PERIOD_MAP, HISTORY_REPORT_SCHEMA
from wtpy.apps.EltdxHistory import (
    ELTDX_HISTORY_MODULE,
    HISTORY_ADJUSTMENT,
    HISTORY_PERIOD_DIRS,
    dsb_path_for,
    period_dir_of,
    wt_period_of,
)

pytestmark = pytest.mark.eltdx_history


def _entry(report):
    assert len(report["codes"]) == 1
    return report["codes"][0]


def test_period_map_is_single_frozen_definition():
    assert BAR_PERIOD_MAP == {"1m": "m1", "5m": "m5", "day": "d"}
    assert HISTORY_PERIOD_MAP is BAR_PERIOD_MAP
    for period, expected in (("1m", "m1"), ("5m", "m5"), ("day", "d"), ("DAY", "d"), (" M5 ", "m5")):
        assert wt_period_of(period) == expected


def test_unknown_period_is_rejected():
    with pytest.raises(EltdxRecordError) as info:
        wt_period_of("30m")
    assert getattr(info.value, "code", None) == "eltdx.record"


def test_cli_module_constant_matches_config():
    assert ELTDX_HISTORY_MODULE == HISTORY_CLI_MODULE == "wtpy.apps.EltdxHistory"


def test_period_dirs_and_dsb_layout(tmp_path):
    assert HISTORY_PERIOD_DIRS == {"m1": "min1", "m5": "min5", "d": "day"}
    assert period_dir_of("m5") == "min5"
    minute = dsb_path_for(tmp_path, "m1", "SSE.600000").replace("\\", "/")
    assert minute.endswith("his/min1/SSE/SSE.600000.dsb")
    daily = dsb_path_for(tmp_path, "d", "SZSE.000001", period_dirs={"d": "daily"}).replace("\\", "/")
    assert daily.endswith("his/daily/SZSE/SZSE.000001.dsb")


def test_minute_bars_use_base_date_and_hhmm(
    bars_blocks, FakeBarSourceClass, make_importer, memory_store, tmp_path
):
    source = FakeBarSourceClass(blocks=bars_blocks["blocks"])
    report = make_importer(source).run(["SSE.600000"], "1m", "2026-11-27", "2026-11-27")
    entry = _entry(report)
    assert entry["status"] == "ok"
    assert entry["wt_period"] == "m1"
    stored = memory_store.bars(dsb_path_for(tmp_path, "m1", "SSE.600000"))
    assert [row["time"] for row in stored] == [931, 932]
    assert all(row["date"] == 19900101 for row in stored)
    assert stored[0]["vol"] == 1200 * 100.0
    assert stored[0]["money"] == 1344000.0
    assert stored[0]["settle"] == 0.0 and stored[0]["hold"] == 0.0 and stored[0]["diff"] == 0.0


def test_day_bars_use_trade_date_and_zero_time(
    bars_blocks, FakeBarSourceClass, make_importer, memory_store, tmp_path
):
    source = FakeBarSourceClass(blocks=bars_blocks["blocks"])
    report = make_importer(source).run(["SSE.600000"], "day", 20261127, 20261127)
    entry = _entry(report)
    assert entry["status"] == "ok"
    stored = memory_store.bars(dsb_path_for(tmp_path, "d", "SSE.600000"))
    assert len(stored) == 1
    assert stored[0]["date"] == 20261127
    assert stored[0]["time"] == 0
    assert stored[0]["vol"] == 92904300.0
    assert stored[0]["money"] == 1031951488.0


def test_explicit_lot_size_scales_volume_only(
    bars, FakeBarSourceClass, make_importer, memory_store, tmp_path
):
    source = FakeBarSourceClass()
    source.add("SSE.600000", "day", [bars.day(20261127, volume_hand=5, amount=5000.0)])
    report = make_importer(source, lot_size=10.0).run(["SSE.600000"], "day", 20261127, 20261127)
    entry = _entry(report)
    assert entry["lot_size"] == 10.0
    stored = memory_store.bars(dsb_path_for(tmp_path, "d", "SSE.600000"))
    assert stored[0]["vol"] == 50.0
    assert stored[0]["money"] == 5000.0


def test_etf_uses_contract_lot_size(
    bars, FakeBarSourceClass, make_importer, memory_store, tmp_path
):
    source = FakeBarSourceClass()
    source.add("SSE.510300", "day", [bars.day(20261127, volume_hand=3)])
    report = make_importer(source, sec_type="etf").run(["SSE.510300"], "day", 20261127, 20261127)
    entry = _entry(report)
    assert entry["lot_size"] == 100.0
    stored = memory_store.bars(dsb_path_for(tmp_path, "d", "SSE.510300"))
    assert stored[0]["vol"] == 300.0


def test_convertible_bond_requires_explicit_flag(
    bars, FakeBarSourceClass, make_importer, memory_store
):
    source = FakeBarSourceClass()
    source.add("SSE.113050", "day", [bars.day(20261127)])
    report = make_importer(source, sec_type="convertible_bond").run(
        ["SSE.113050"], "day", 20261127, 20261127
    )
    entry = _entry(report)
    assert entry["status"] == "failed"
    assert entry["error"]["code"] == "eltdx.unit"
    assert memory_store.write_count == 0


def test_unadjusted_baseline_ignores_adjustment_fields(
    bars, FakeBarSourceClass, make_importer, memory_store, tmp_path
):
    source = FakeBarSourceClass()
    source.add("SSE.600000", "day", [bars.day(20261127, close=10.2, adj_factor=2.0, adjustment=2.0)])
    report = make_importer(source).run(["SSE.600000"], "day", 20261127, 20261127)
    entry = _entry(report)
    assert entry["status"] == "ok"
    assert report["adjustment"] == HISTORY_ADJUSTMENT == "none"
    stored = memory_store.bars(dsb_path_for(tmp_path, "d", "SSE.600000"))
    assert stored[0]["close"] == 10.2  # 未复权：不乘任何因子


def test_invalid_minute_bar_aborts_without_writing(
    bars, FakeBarSourceClass, make_importer, memory_store, tmp_path
):
    source = FakeBarSourceClass()
    source.add("SSE.600000", "1m", [bars.minute(20261127, 93130)])  # 秒位非 0
    report = make_importer(source).run(["SSE.600000"], "1m", 20261127, 20261127)
    entry = _entry(report)
    assert entry["status"] == "failed"
    assert entry["error"]["code"] == "eltdx.record"
    assert entry["failed"] == 1
    assert memory_store.write_count == 0
    assert memory_store.read(dsb_path_for(tmp_path, "m1", "SSE.600000")) == []


def test_report_schema_matches_contract(bars, FakeBarSourceClass, make_importer):
    source = FakeBarSourceClass()
    source.add("SSE.600000", "day", [bars.day(20261127)])
    report = make_importer(source).run(["SSE.600000"], "day", 20261127, 20261127)
    assert report["schema"] == HISTORY_REPORT_SCHEMA == "eltdx.history.report.v1"
    for key in (
        "schema",
        "period",
        "wt_period",
        "start",
        "end",
        "start_date",
        "end_date",
        "dry_run",
        "resume",
        "adjustment",
        "source_version",
        "codes",
        "totals",
        "limitations",
    ):
        assert key in report, key
    for key in (
        "codes",
        "pages",
        "fetched",
        "added",
        "updated",
        "duplicates",
        "missing",
        "failed",
        "stored",
        "failed_codes",
    ):
        assert key in report["totals"], key
    assert report["source_version"] == "fake-eltdx-3.3.7"
