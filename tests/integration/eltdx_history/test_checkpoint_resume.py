"""断点续传：中断可继续、成功清理、非法断点被忽略。"""

from __future__ import annotations

import json
import os

import pytest

from wtpy.apps.EltdxHistory import checkpoint_filename, dsb_path_for

pytestmark = pytest.mark.eltdx_history


def _checkpoint_files(state_dir):
    if not os.path.isdir(state_dir):
        return []
    return sorted(name for name in os.listdir(state_dir) if name.endswith(".json"))


def test_checkpoint_filename_layout():
    assert checkpoint_filename("SSE.600000", "day") == "SSE.600000_day.json"
    assert checkpoint_filename("sh600000", "1m") == "SSE.600000_1m.json"


def test_failure_leaves_checkpoint_and_resume_continues(
    bars, FakeBarSourceClass, make_importer, memory_store, tmp_path
):
    source = FakeBarSourceClass(fail_on_page=1)
    source.add("SSE.600000", "day", [bars.day(20261101 + index) for index in range(5)])
    importer = make_importer(source, page_size=2)
    first = importer.run(["SSE.600000"], "day", 20261101, 20261110)["codes"][0]
    assert first["status"] == "failed"
    state_dir = os.path.join(tmp_path, "state", "history")
    state_file = os.path.join(state_dir, "SSE.600000_day.json")
    assert os.path.isfile(state_file)
    with open(state_file, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    assert payload["schema"] == "eltdx.history.state.v1"
    assert payload["next_page"] == 1
    assert payload["status"] == "partial"
    assert payload["added"] == 2
    assert memory_store.bars(dsb_path_for(tmp_path, "d", "SSE.600000")) != []

    resumed_source = FakeBarSourceClass()
    resumed_source.add("SSE.600000", "day", [bars.day(20261101 + index) for index in range(5)])
    resumed = make_importer(resumed_source, page_size=2, resume=True).run(
        ["SSE.600000"], "day", 20261101, 20261110
    )["codes"][0]
    assert resumed["status"] == "ok"
    assert resumed["resumed_from_page"] == 1
    assert resumed_source.pages_requested == [1, 2]  # 不重复抓第 0 页
    assert resumed["duplicates"] == 0  # 续传只重抓未提交的页，不产生重复
    assert resumed["added"] == 3
    assert resumed["stored"] == 5
    assert _checkpoint_files(state_dir) == []  # 成功后清理


def test_success_clears_checkpoint(bars, FakeBarSourceClass, make_importer, tmp_path):
    source = FakeBarSourceClass()
    source.add("SSE.600000", "day", [bars.day(20261127)])
    make_importer(source).run(["SSE.600000"], "day", 20261127, 20261127)
    assert _checkpoint_files(os.path.join(tmp_path, "state", "history")) == []


def test_checkpoint_for_other_range_is_ignored(
    bars, FakeBarSourceClass, make_importer, tmp_path
):
    state_dir = os.path.join(tmp_path, "state", "history")
    os.makedirs(state_dir, exist_ok=True)
    with open(os.path.join(state_dir, "SSE.600000_day.json"), "w", encoding="utf-8") as handle:
        json.dump(
            {
                "schema": "eltdx.history.state.v1",
                "code": "SSE.600000",
                "period": "day",
                "start": 20260101,
                "end": 20260102,
                "next_page": 7,
                "status": "partial",
            },
            handle,
        )
    source = FakeBarSourceClass()
    source.add("SSE.600000", "day", [bars.day(20261127)])
    entry = make_importer(source, resume=True).run(
        ["SSE.600000"], "day", 20261127, 20261127
    )["codes"][0]
    assert entry["status"] == "ok"
    assert entry["resumed_from_page"] == 0
    assert source.pages_requested == [0]


def test_corrupt_checkpoint_is_ignored(bars, FakeBarSourceClass, make_importer, tmp_path):
    state_dir = os.path.join(tmp_path, "state", "history")
    os.makedirs(state_dir, exist_ok=True)
    with open(os.path.join(state_dir, "SSE.600000_day.json"), "w", encoding="utf-8") as handle:
        handle.write("{not json")
    source = FakeBarSourceClass()
    source.add("SSE.600000", "day", [bars.day(20261127)])
    entry = make_importer(source, resume=True).run(
        ["SSE.600000"], "day", 20261127, 20261127
    )["codes"][0]
    assert entry["status"] == "ok"
    assert entry["resumed_from_page"] == 0
