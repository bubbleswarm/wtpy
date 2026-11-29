"""End-to-end runs against the real native CTA engine.

Every test here is gated on the native library being loadable; the assertions
cover the public result contract (marker JSON, summary CSV, output folders)
rather than the engine's own numbers.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import review_support as support

pytestmark = pytest.mark.usefixtures("native_cta_backtest")


def _go(tmp_path, optimizer, marker_name="strategies.json", summary_name="total_summary.csv"):
    marker = tmp_path / marker_name
    summary = tmp_path / summary_name
    optimizer.go(out_marker_file=str(marker), out_summary_file=str(summary))
    return marker, summary


def test_repeated_go_on_the_same_instance(tmp_path):
    optimizer = support.make_optimizer(worker_num=1, single_group=True)

    first_marker, first_summary = _go(tmp_path, optimizer, "m1.json", "s1.csv")
    first_rows = support.read_summary_rows(first_summary)
    second_marker, second_summary = _go(tmp_path, optimizer, "m2.json", "s2.csv")
    second_rows = support.read_summary_rows(second_summary)

    assert len(first_rows) == len(second_rows) == 1
    assert first_rows[0]["name"] == second_rows[0]["name"]
    for column in ("Sharpe", "总交易次数", "区间收益率%"):
        assert first_rows[0][column] == second_rows[0][column]
    assert json.loads(first_marker.read_text(encoding="utf-8")) == json.loads(
        second_marker.read_text(encoding="utf-8")
    )
    assert support.wait_for_no_worker_children() == []


def test_marker_and_summary_csv_semantics(tmp_path):
    optimizer = support.make_optimizer(worker_num=2)
    marker, summary = _go(tmp_path, optimizer)

    marker_names = json.loads(marker.read_text(encoding="utf-8"))
    rows = support.read_summary_rows(summary)
    assert len(marker_names) == len(rows) == 2
    assert set(marker_names) == {row["name"] for row in rows}
    assert all(name.startswith("RV_") for name in marker_names)

    header = support.read_csv_header(summary)
    assert header.count("name") == 1
    assert header[0] == "", "pre-existing quirk: to_csv() keeps an unnamed index column"
    assert Path(summary).read_bytes()[:3] == b"\xef\xbb\xbf"

    for row in rows:
        summary_json = Path("outputs_bt") / row["name"] / "summary.json"
        assert summary_json.exists(), "each group must leave its own output folder"
        payload = json.loads(summary_json.read_text(encoding="utf-8"))
        assert float(row["Sharpe"]) == pytest.approx(payload["Sharpe"])
        assert float(row["总交易次数"]) == pytest.approx(payload["总交易次数"])


def test_review_owned_strategy_module_runs_under_spawn(tmp_path):
    import review_stra

    optimizer = support.make_optimizer(strategy_type=review_stra.ReviewDualThrust,
                                       worker_num=1, single_group=True)
    marker, summary = _go(tmp_path, optimizer)
    names = json.loads(marker.read_text(encoding="utf-8"))
    rows = support.read_summary_rows(summary)
    assert len(names) == len(rows) == 1
    assert rows[0]["name"].startswith("RV_")
