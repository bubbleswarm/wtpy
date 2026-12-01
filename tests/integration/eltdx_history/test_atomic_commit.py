"""临时文件校验、原子替换与失败不损坏正式文件。"""

from __future__ import annotations

import os

import pytest

from wtpy.apps.EltdxCommon import bar_to_wt_fields, sha256_file
from wtpy.apps.EltdxHistory import (
    EltdxHistoryError,
    EltdxHistoryImporter,
    commit_bars,
    dsb_path_for,
)

pytestmark = pytest.mark.eltdx_history


def test_commit_rejects_empty_payload(memory_store):
    with pytest.raises(EltdxHistoryError):
        commit_bars(memory_store, "/nonexistent/x.dsb", [], "d")
    assert memory_store.write_count == 0


def test_verify_failure_keeps_official_file(memory_store, bars, tmp_path):
    path = str(tmp_path / "his" / "day" / "SSE" / "SSE.600000.dsb")
    before = [bar_to_wt_fields("day", bars.day(20261126))]
    commit_bars(memory_store, path, before, "d")
    store = type(memory_store)(corrupt_verify=True)
    with pytest.raises(EltdxHistoryError) as info:
        commit_bars(store, path, before + [bar_to_wt_fields("day", bars.day(20261127))], "d")
    assert "校验失败" in str(info.value)
    assert memory_store.read(path) == before  # 正式文件未被替换
    assert sorted(os.listdir(os.path.dirname(path))) == ["SSE.600000.dsb"]  # 临时文件已清理


def test_write_failure_keeps_official_file(memory_store, bars, tmp_path):
    path = str(tmp_path / "his" / "day" / "SSE" / "SSE.600000.dsb")
    before = [bar_to_wt_fields("day", bars.day(20261126))]
    commit_bars(memory_store, path, before, "d")
    store = type(memory_store)(fail_write=True)
    with pytest.raises(EltdxHistoryError):
        commit_bars(store, path, before + [bar_to_wt_fields("day", bars.day(20261127))], "d")
    assert memory_store.read(path) == before


def test_failure_on_later_page_keeps_committed_page(
    bars, FakeBarSourceClass, make_importer, memory_store, tmp_path
):
    source = FakeBarSourceClass(fail_on_page=1)
    source.add("SSE.600000", "day", [bars.day(20261101 + index) for index in range(4)])
    report = make_importer(source, page_size=2).run(["SSE.600000"], "day", 20261101, 20261110)
    entry = report["codes"][0]
    assert entry["status"] == "failed"
    assert entry["pages"] == 1  # 已提交的页仍然计入
    assert entry["added"] == 2
    stored = memory_store.bars(dsb_path_for(tmp_path, "d", "SSE.600000"))
    assert [row["date"] for row in stored] == [20261101, 20261102]
    assert report["totals"]["failed_codes"] == 1


@pytest.mark.native_dsb
def test_native_commit_is_atomic_and_verified(native_store, bars, tmp_path):
    path = str(tmp_path / "his" / "day" / "SSE" / "SSE.600000.dsb")
    payload = [
        bar_to_wt_fields("day", bars.day(20261126)),
        bar_to_wt_fields("day", bars.day(20261127)),
    ]
    digest = commit_bars(native_store, path, payload, "d")
    assert os.path.isfile(path)
    assert digest == sha256_file(path)
    assert native_store.read(path) == payload
    assert sorted(os.listdir(os.path.dirname(path))) == ["SSE.600000.dsb"]  # 无临时文件残留


@pytest.mark.native_dsb
def test_native_read_dsb_bars_roundtrip_matches_fixture(
    bars_blocks, FakeBarSourceClass, native_store, tmp_path
):
    source = FakeBarSourceClass(blocks=bars_blocks["blocks"])
    importer = EltdxHistoryImporter(source, dsb_root=str(tmp_path), store=native_store, max_rps=0)
    entry = importer.run(["SSE.600000"], "1m", 20261127, 20261127)["codes"][0]
    assert entry["status"] == "ok"
    expected = [bar_to_wt_fields("1m", bar) for bar in bars_blocks["blocks"][0]["bars"]]
    assert native_store.read(entry["dsb_path"]) == expected


@pytest.mark.native_dsb
def test_native_second_run_does_not_rewrite_file(
    bars_blocks, FakeBarSourceClass, native_store, tmp_path
):
    source = FakeBarSourceClass(blocks=bars_blocks["blocks"])
    importer = EltdxHistoryImporter(source, dsb_root=str(tmp_path), store=native_store, max_rps=0)
    entry = importer.run(["SSE.600000"], "1m", 20261127, 20261127)["codes"][0]
    first_sha = sha256_file(entry["dsb_path"])
    second = importer.run(["SSE.600000"], "1m", 20261127, 20261127)["codes"][0]
    assert second["duplicates"] == 2
    assert sha256_file(second["dsb_path"]) == first_sha
