"""旧 DSB 合并、排序、去重与重复执行幂等。"""

from __future__ import annotations

import pytest

from wtpy.apps.EltdxCommon import bar_to_wt_fields
from wtpy.apps.EltdxHistory import commit_bars, dsb_path_for, merge_bars

pytestmark = pytest.mark.eltdx_history


def _day(date: int, close: float = 10.2) -> dict:
    return {
        "date": date,
        "reserve": 0,
        "time": 0,
        "open": 10.0,
        "high": 10.5,
        "low": 9.9,
        "close": close,
        "settle": 0.0,
        "money": 102000.0,
        "vol": 10000.0,
        "hold": 0.0,
        "diff": 0.0,
    }


def _minute(time_hhmm: int) -> dict:
    fields = _day(19900101)
    fields["time"] = time_hhmm
    return fields


def test_merge_keeps_old_bars_and_appends_new():
    result = merge_bars([_day(20261126)], [_day(20261127)], wt_period="d")
    assert [row["date"] for row in result.bars] == [20261126, 20261127]
    assert (result.added, result.updated, result.duplicates, result.pruned) == (1, 0, 0, 0)


def test_same_key_updates_in_place():
    result = merge_bars([_day(20261127, close=9.9)], [_day(20261127, close=11.11)], wt_period="d")
    assert len(result.bars) == 1
    assert result.bars[0]["close"] == 11.11
    assert (result.added, result.updated, result.duplicates) == (0, 1, 0)


def test_identical_payload_is_duplicate():
    result = merge_bars([_day(20261127)], [_day(20261127)], wt_period="d")
    assert (result.added, result.updated, result.duplicates) == (0, 0, 1)
    assert result.changed is False


def test_minute_bars_sorted_by_time():
    result = merge_bars([_minute(933)], [_minute(931), _minute(932)], wt_period="m1")
    assert [row["time"] for row in result.bars] == [931, 932, 933]


def test_old_file_self_duplicates_are_pruned():
    result = merge_bars([_day(20261127), _day(20261127)], [], wt_period="d")
    assert len(result.bars) == 1
    assert result.pruned == 1
    assert result.changed is True


def test_duplicate_within_incoming_is_counted():
    result = merge_bars([], [_day(20261127), _day(20261127)], wt_period="d")
    assert len(result.bars) == 1
    assert (result.added, result.duplicates) == (1, 1)


def test_import_keeps_existing_history(bars, FakeBarSourceClass, make_importer, memory_store, tmp_path):
    path = dsb_path_for(tmp_path, "d", "SSE.600000")
    old = [bar_to_wt_fields("day", bars.day(20261125)), bar_to_wt_fields("day", bars.day(20261126))]
    commit_bars(memory_store, path, old, "d")
    source = FakeBarSourceClass()
    source.add("SSE.600000", "day", [bars.day(20261127)])
    entry = make_importer(source).run(["SSE.600000"], "day", 20261125, 20261127)["codes"][0]
    assert entry["status"] == "ok"
    assert entry["added"] == 1
    assert entry["stored"] == 3
    stored = memory_store.bars(path)
    assert [row["date"] for row in stored] == [20261125, 20261126, 20261127]
    assert stored[:2] == old  # 增量不丢旧数据


def test_second_run_is_idempotent(bars, FakeBarSourceClass, make_importer, memory_store, tmp_path):
    path = dsb_path_for(tmp_path, "d", "SSE.600000")
    source = FakeBarSourceClass()
    source.add("SSE.600000", "day", [bars.day(20261126), bars.day(20261127)])
    importer = make_importer(source)
    first = importer.run(["SSE.600000"], "day", 20261126, 20261127)["codes"][0]
    assert (first["added"], first["updated"], first["duplicates"]) == (2, 0, 0)
    assert memory_store.write_count == 1
    snapshot = [dict(row) for row in memory_store.bars(path)]
    second = importer.run(["SSE.600000"], "day", 20261126, 20261127)["codes"][0]
    assert second["status"] == "ok"
    assert (second["added"], second["updated"], second["duplicates"]) == (0, 0, 2)
    assert second["stored"] == 2
    assert memory_store.write_count == 1  # 没有新增/更新时不重写正式文件
    assert memory_store.bars(path) == snapshot


def test_same_key_rewrite_updates_official_bars(
    bars, FakeBarSourceClass, make_importer, memory_store, tmp_path
):
    path = dsb_path_for(tmp_path, "d", "SSE.600000")
    source = FakeBarSourceClass()
    source.add("SSE.600000", "day", [bars.day(20261127, close=10.0)])
    make_importer(source).run(["SSE.600000"], "day", 20261127, 20261127)
    source2 = FakeBarSourceClass()
    source2.add("SSE.600000", "day", [bars.day(20261127, close=11.5)])
    entry = make_importer(source2).run(["SSE.600000"], "day", 20261127, 20261127)["codes"][0]
    assert entry["updated"] == 1
    assert memory_store.bars(path)[0]["close"] == 11.5
