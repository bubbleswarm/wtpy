"""历史 K 线回补全链路：真实 importer + 离线源 + 真实文件系统 DSB 路径。

真实 `EltdxHistoryImporter` 负责分页、映射、合并与原子替换；这里只把「上游」换成
离线 `OfflineBarSource`、把「DSB 编码」换成 JSON 替身（路径与原子替换语义仍是真实的）。
"""

from __future__ import annotations

import os

import pytest

from e2e_support import JsonDsbStore, OfflineBarSource

from wtpy.apps import EltdxHistoryImporter, dsb_path_for, resolve_dsb_root


def _day(trade_date: int, close: float = 10.2, **overrides) -> dict:
    bar = {
        "trade_date": int(trade_date),
        "bar_time": 0,
        "open": 10.0,
        "high": 10.5,
        "low": 9.9,
        "close": float(close),
        "volume_hand": 100,
        "amount": 102000.0,
    }
    bar.update(overrides)
    return bar


def _importer(root, source, *, store=None, **options) -> EltdxHistoryImporter:
    merged = {
        "dsb_root": str(root),
        "store": store if store is not None else JsonDsbStore(),
        "max_rps": 0.0,
        "page_size": 2,
        "batch_size": 10,
        "lot_size": 100.0,
    }
    merged.update(options)
    return EltdxHistoryImporter(source, **merged)


def test_history_run_writes_wt_dsb_path_and_is_idempotent(tmp_path):
    root = tmp_path / "storage"
    source = OfflineBarSource([_day(20260105), _day(20260106, 10.3), _day(20260107, 10.4)])
    store = JsonDsbStore()
    importer = _importer(root, source, store=store)

    report = importer.run(["SSE.600000"], "day", 20260101, 20260131)
    assert report["totals"]["failed_codes"] == 0
    assert report["totals"]["failed"] == 0
    assert report["totals"]["added"] == 3
    assert report["totals"]["updated"] == 0

    path = dsb_path_for(importer.dsb_root, "d", "SSE.600000")
    assert path == str(root / "his" / "day" / "SSE" / "SSE.600000.dsb")
    assert os.path.isfile(path)
    stored = store.read(path)
    assert [row["date"] for row in stored] == [20260105, 20260106, 20260107]
    assert stored[-1]["close"] == pytest.approx(10.4)

    # 同一窗口重跑：不新增、不重写，重复计数如实上报（幂等）。
    second = importer.run(["SSE.600000"], "day", 20260101, 20260131)
    assert second["totals"]["added"] == 0
    assert second["totals"]["duplicates"] == 3
    assert store.read(path) == stored

    # 周期目录映射与契约一致（day -> his/day，m5 -> his/min5）。
    assert dsb_path_for(importer.dsb_root, "m5", "SSE.600000") == str(
        root / "his" / "min5" / "SSE" / "SSE.600000.dsb"
    )


def test_failed_source_leaves_no_partial_dsb(tmp_path):
    root = tmp_path / "storage"
    source = OfflineBarSource([_day(20260105)], fail=True)
    importer = _importer(root, source)

    report = importer.run(["SSE.600000"], "day", 20260101, 20260131)
    assert report["totals"]["failed_codes"] == 1
    assert report["codes"][0]["status"] == "failed"
    path = dsb_path_for(importer.dsb_root, "d", "SSE.600000")
    assert not os.path.isfile(path)
    leftovers = [item for item in root.rglob("*") if ".tmp.dsb" in item.name]
    assert leftovers == [], "失败不得留下临时 DSB 文件"


def test_history_and_f10_roots_are_separate_directories(tmp_path):
    """历史 DSB 与 F10 库是两个目录：备份/回滚必须分别处理。"""
    from wtpy.apps import EltdxStorage

    history_root = tmp_path / "storage"
    f10_root = tmp_path / "storage" / "eltdx"
    importer = _importer(history_root, OfflineBarSource([_day(20260105)]))
    importer.run(["SSE.600000"], "day", 20260101, 20260131)

    storage = EltdxStorage.from_root(str(f10_root))
    assert storage.db_path == str(f10_root / "eltdx_f10.sqlite3")
    assert not os.path.exists(storage.db_path)
    assert os.path.isfile(dsb_path_for(importer.dsb_root, "d", "SSE.600000"))


def test_resolve_dsb_root_argument_beats_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("WTPY_ELTDX_HISTORY_ROOT", str(tmp_path / "envroot"))
    assert resolve_dsb_root() == str(tmp_path / "envroot")
    assert resolve_dsb_root(str(tmp_path / "explicit")) == str(tmp_path / "explicit")
