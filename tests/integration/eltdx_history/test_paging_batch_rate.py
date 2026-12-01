"""分页、批量与限速行为。"""

from __future__ import annotations

import pytest

from wtpy.apps.EltdxConfig import EltdxConfigError
from wtpy.apps.EltdxHistory import (
    DEFAULT_BATCH_SIZE,
    EltdxHistoryImporter,
    RateLimiter,
    batch_codes,
)

pytestmark = pytest.mark.eltdx_history


class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.sleeps = []

    def __call__(self):
        return self.t

    def sleep(self, delay):
        self.sleeps.append(delay)
        self.t += delay


def _entry(report):
    assert len(report["codes"]) == 1
    return report["codes"][0]


def test_pagination_walks_every_page(bars, FakeBarSourceClass, make_importer, memory_store, tmp_path):
    source = FakeBarSourceClass()
    source.add("SSE.600000", "day", [bars.day(20261101 + index) for index in range(5)])
    report = make_importer(source, page_size=2).run(["SSE.600000"], "day", 20261101, 20261110)
    entry = _entry(report)
    assert entry["pages"] == 3
    assert entry["fetched"] == 5
    assert entry["added"] == 5
    assert entry["stored"] == 5
    assert source.pages_requested == [0, 1, 2]
    assert all(call["page_size"] == 2 for call in source.calls)
    assert all(call["start"] == 20261101 and call["end"] == 20261110 for call in source.calls)
    assert memory_store.write_count == 3


def test_has_more_false_stops_after_first_page(bars, FakeBarSourceClass, make_importer):
    source = FakeBarSourceClass(has_more=False)
    source.add("SSE.600000", "day", [bars.day(20261101 + index) for index in range(5)])
    entry = _entry(make_importer(source, page_size=2).run(["SSE.600000"], "day", 20261101, 20261110))
    assert entry["pages"] == 1
    assert entry["fetched"] == 2
    assert source.pages_requested == [0]


def test_empty_first_page_reports_missing(FakeBarSourceClass, make_importer, memory_store):
    source = FakeBarSourceClass()
    report = make_importer(source).run(["SSE.600000"], "day", 20261101, 20261110)
    entry = _entry(report)
    assert entry["status"] == "empty"
    assert entry["missing"] == 1
    assert entry["fetched"] == 0
    assert memory_store.write_count == 0
    assert report["totals"]["missing"] == 1


def test_max_pages_guard_stops_runaway_has_more(bars, FakeBarSourceClass, make_importer):
    source = FakeBarSourceClass(has_more=True)
    source.add("SSE.600000", "day", [bars.day(20261101 + index) for index in range(5)])
    report = make_importer(source, page_size=1, max_pages=3).run(
        ["SSE.600000"], "day", 20261101, 20261110
    )
    entry = _entry(report)
    assert entry["status"] == "failed"
    assert entry["error"]["code"] == "eltdx.storage"
    assert "分页数超过上限" in entry["error"]["message"]
    assert len(source.calls) == 3


def test_batch_codes_preserves_order():
    codes = ["SSE.600000", "SZSE.000001", "SSE.600001"]
    assert [len(batch) for batch in batch_codes(codes, 2)] == [2, 1]
    assert batch_codes(codes, 2)[0] == ["SSE.600000", "SZSE.000001"]
    assert DEFAULT_BATCH_SIZE == 50
    with pytest.raises(EltdxConfigError):
        batch_codes(codes, 0)


def test_batch_size_is_honoured_in_processing_order(bars, FakeBarSourceClass, make_importer):
    source = FakeBarSourceClass()
    for code in ("SSE.600000", "SZSE.000001", "SSE.600001"):
        source.add(code, "day", [bars.day(20261127)])
    report = make_importer(source, batch_size=2).run(
        ["SSE.600000", "SZSE.000001", "SSE.600001"], "day", 20261127, 20261127
    )
    assert [entry["code"] for entry in report["codes"]] == [
        "SSE.600000",
        "SZSE.000001",
        "SSE.600001",
    ]
    assert all(entry["status"] == "ok" for entry in report["codes"])
    assert report["batch_size"] == 2


def test_importer_rejects_invalid_batch_and_page_sizes(FakeBarSourceClass, tmp_path):
    source = FakeBarSourceClass()
    with pytest.raises(EltdxConfigError):
        EltdxHistoryImporter(source, dsb_root=str(tmp_path), store=None, batch_size=0)
    with pytest.raises(EltdxConfigError):
        EltdxHistoryImporter(source, dsb_root=str(tmp_path), page_size=0)
    with pytest.raises(EltdxConfigError):
        EltdxHistoryImporter(source, dsb_root=str(tmp_path), max_pages=0)


def test_rate_limiter_spacing():
    clock = FakeClock()
    limiter = RateLimiter(4.0, clock=clock, sleep=clock.sleep)
    assert limiter.min_interval == pytest.approx(0.25)
    for _ in range(3):
        limiter.wait()
    assert limiter.waits == 2
    assert clock.sleeps == pytest.approx([0.25, 0.25])
    assert limiter.total_wait_s == pytest.approx(0.5)


def test_rate_limiter_disabled_when_rps_zero():
    clock = FakeClock()
    limiter = RateLimiter(0.0, clock=clock, sleep=clock.sleep)
    limiter.wait()
    limiter.wait()
    assert limiter.waits == 0
    assert clock.sleeps == []


def test_importer_uses_rate_limiter(bars, FakeBarSourceClass, make_importer, memory_store):
    clock = FakeClock()
    limiter = RateLimiter(10.0, clock=clock, sleep=clock.sleep)
    source = FakeBarSourceClass()
    source.add("SSE.600000", "day", [bars.day(20261101 + index) for index in range(3)])
    report = make_importer(source, page_size=1, rate_limiter=limiter).run(
        ["SSE.600000"], "day", 20261101, 20261110
    )
    assert report["codes"][0]["pages"] == 3
    assert limiter.waits == 2  # 3 次请求之间只等 2 次
    assert clock.sleeps == pytest.approx([0.1, 0.1])
