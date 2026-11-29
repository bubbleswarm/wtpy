"""Characterization of task chunking, empty runs and worker_num edge cases.

Contract after the SA4 fix: only workers that really get parameters are created
(worker_cnt = min(worker_num, total)), batches are balanced and never empty, and
a non-positive worker_num is rejected before any side effect.

These tests do not use the native engine: the worker entry is replaced, so they
drive the real go() process-management path cheaply and deterministically.
"""

from __future__ import annotations

import json

import pytest

import review_support as support


def _run(tmp_path, monkeypatch, worker_num, **kwargs):
    log = tmp_path / "children.jsonl"
    support.install_stubs(monkeypatch, log)
    optimizer = support.make_optimizer(worker_num=worker_num, **kwargs)
    marker = tmp_path / "strategies.json"
    summary = tmp_path / "total_summary.csv"
    optimizer.go(out_marker_file=str(marker), out_summary_file=str(summary))
    return support.read_json_lines(log), marker, summary, optimizer


def test_more_workers_than_groups_starts_one_worker_per_group(tmp_path, monkeypatch):
    records, marker, _summary, _optimizer = _run(tmp_path, monkeypatch, worker_num=8)

    assigned = [name for record in records for name in record["names"]]
    assert sorted(assigned) == sorted(json.loads(marker.read_text(encoding="utf-8")))
    assert len(assigned) == len(set(assigned)) == 2

    # worker_cnt = min(worker_num, total): two groups means exactly two workers,
    # both with work, and never a zero-parameter worker that would still build a
    # full backtest engine.
    assert len(records) == 2
    assert sorted(len(record["names"]) for record in records) == [1, 1]
    assert len({record["pid"] for record in records}) == 2


def test_uneven_split_still_covers_every_group(tmp_path, monkeypatch):
    records, marker, _summary, _optimizer = _run(
        tmp_path, monkeypatch, worker_num=2, k1_list=[0.30, 0.33, 0.36]
    )
    assigned = sorted(name for record in records for name in record["names"])
    assert assigned == sorted(json.loads(marker.read_text(encoding="utf-8")))
    assert len(assigned) == 3
    assert sorted(len(record["names"]) for record in records) == [1, 2]


def test_empty_parameter_space_skips_workers_but_writes_outputs(tmp_path, monkeypatch, notifier):
    log = tmp_path / "children.jsonl"
    support.install_stubs(monkeypatch, log)
    optimizer = support.make_optimizer(worker_num=2, notifier=notifier, k1_list=[])
    marker = tmp_path / "strategies.json"
    summary = tmp_path / "total_summary.csv"
    optimizer.go(out_marker_file=str(marker), out_summary_file=str(summary))

    assert support.read_json_lines(log) == []
    assert support.worker_children() == []
    assert json.loads(marker.read_text(encoding="utf-8")) == {}
    assert summary.exists()
    assert support.read_summary_rows(summary) == []

    assert notifier.order[0] == "start"
    assert notifier.started == 0
    assert "state" not in notifier.order, "no worker means no progress callback"
    assert notifier.order[-1] == "stop"
    assert notifier.stopped[0] == 0


@pytest.mark.parametrize("total_size,worker_num", [
    (0, 1), (0, 8), (1, 1), (1, 8), (2, 8), (3, 2), (5, 2), (7, 3), (9, 4), (12, 5),
])
def test_batches_are_balanced_and_never_empty(total_size, worker_num):
    module = support.optimizer_module()
    batches = module.build_worker_batches(total_size, worker_num)

    assert sum(batches) == total_size
    assert len(batches) == min(worker_num, total_size)
    assert all(count >= 1 for count in batches)
    if batches:
        assert max(batches) - min(batches) <= 1


@pytest.mark.parametrize("worker_num", [0, -1, -8])
def test_batches_reject_non_positive_worker_num(worker_num):
    module = support.optimizer_module()
    with pytest.raises(ValueError, match="worker_num"):
        module.build_worker_batches(4, worker_num)


@pytest.mark.parametrize("worker_num", [0, -1])
def test_go_rejects_non_positive_worker_num_before_side_effects(tmp_path, monkeypatch, worker_num):
    support.install_stubs(monkeypatch, tmp_path / "children.jsonl")
    optimizer = support.make_optimizer(worker_num=worker_num)
    marker = tmp_path / "strategies.json"
    summary = tmp_path / "total_summary.csv"

    with pytest.raises(ValueError, match="worker_num"):
        optimizer.go(out_marker_file=str(marker), out_summary_file=str(summary))

    assert not marker.exists(), "rejection must precede the marker write"
    assert not summary.exists()
    assert support.worker_children() == []
    assert support.read_json_lines(tmp_path / "children.jsonl") == []
