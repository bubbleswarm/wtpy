"""Failure propagation and shutdown behaviour of the spawn refactor."""

from __future__ import annotations

import pytest

import review_support as support


def _optimizer(tmp_path, monkeypatch, worker_num=1, notifier=None, **review):
    log = tmp_path / "children.jsonl"
    support.install_stubs(monkeypatch, log, **review)
    return support.make_optimizer(worker_num=worker_num, notifier=notifier), log


def _dead(optimizer):
    with pytest.raises((EOFError, OSError, BrokenPipeError, AssertionError, AttributeError)):
        _ = optimizer.counter.value


def test_worker_nonzero_exit_is_reported_and_children_reaped(tmp_path, monkeypatch):
    optimizer, log = _optimizer(tmp_path, monkeypatch, behaviour="exit_nonzero", code=3, single_group=True)
    marker = tmp_path / "strategies.json"
    summary = tmp_path / "total_summary.csv"
    with pytest.raises(RuntimeError) as excinfo:
        optimizer.go(out_marker_file=str(marker), out_summary_file=str(summary))

    message = str(excinfo.value)
    assert "参数优化任务执行失败" in message
    assert "exitcode=3" in message
    assert support.wait_for_no_worker_children() == []
    assert marker.exists(), "the marker is written before any worker starts"
    assert not summary.exists(), "a failed run must not publish a summary CSV"
    _dead(optimizer)


def test_worker_exception_detail_reaches_the_caller(tmp_path, monkeypatch):
    optimizer, _log = _optimizer(tmp_path, monkeypatch, behaviour="raise", message="review boom",
                                 single_group=True)
    with pytest.raises(RuntimeError) as excinfo:
        optimizer.go(out_marker_file=str(tmp_path / "strategies.json"),
                     out_summary_file=str(tmp_path / "total_summary.csv"))
    assert "review boom" in str(excinfo.value)
    assert support.wait_for_no_worker_children() == []
    _dead(optimizer)


def test_notifier_on_start_failure_happens_before_any_process(tmp_path, monkeypatch):
    notifier = support.RecordingNotifier(fail_on_start=True)
    optimizer, log = _optimizer(tmp_path, monkeypatch, notifier=notifier)
    with pytest.raises(RuntimeError, match="notifier on_start boom"):
        optimizer.go(out_marker_file=str(tmp_path / "strategies.json"),
                     out_summary_file=str(tmp_path / "total_summary.csv"))
    assert support.read_json_lines(log) == [], "no worker may start before on_start succeeds"
    assert support.wait_for_no_worker_children() == []


def test_notifier_on_state_failure_terminates_workers_and_shuts_manager(tmp_path, monkeypatch):
    notifier = support.RecordingNotifier(fail_on_state=True)
    optimizer, _log = _optimizer(tmp_path, monkeypatch, notifier=notifier, behaviour="sleep", sleep=5.0)
    with pytest.raises(RuntimeError, match="notifier on_state boom"):
        optimizer.go(out_marker_file=str(tmp_path / "strategies.json"),
                     out_summary_file=str(tmp_path / "total_summary.csv"))
    assert support.wait_for_no_worker_children() == []
    _dead(optimizer)


def test_notifier_on_stop_failure_propagates_after_workers_finished(tmp_path, monkeypatch):
    notifier = support.RecordingNotifier(fail_on_stop=True)
    optimizer, _log = _optimizer(tmp_path, monkeypatch, notifier=notifier)
    with pytest.raises(RuntimeError, match="notifier on_stop boom"):
        optimizer.go(out_marker_file=str(tmp_path / "strategies.json"),
                     out_summary_file=str(tmp_path / "total_summary.csv"))
    assert support.wait_for_no_worker_children() == []
    assert notifier.states, "progress callbacks precede on_stop"


def test_notifier_lifecycle_contract(tmp_path, monkeypatch, notifier):
    optimizer, _log = _optimizer(tmp_path, monkeypatch, worker_num=2, notifier=notifier)
    optimizer.go(out_marker_file=str(tmp_path / "strategies.json"),
                 out_summary_file=str(tmp_path / "total_summary.csv"))

    assert notifier.order[0] == "start"
    assert notifier.order[-1] == "stop"
    assert notifier.started == 2
    assert notifier.stopped[0] == 2
    assert all(state[0] == 2 for state in notifier.states)
    assert all(state[2] == state[1] * 100 / 2 for state in notifier.states)
    assert notifier.states[-1][1] == 2, "final progress must report every finished group"

def test_fail_fast_kills_busy_siblings_instead_of_waiting(tmp_path, monkeypatch):
    import time

    plans = {
        "Worker[1]": {"behaviour": "exit_nonzero", "code": 3},
        "Worker[2]": {"behaviour": "sleep", "sleep": 30.0},
    }
    support.install_stubs(monkeypatch, tmp_path / "children.jsonl", plans=plans)
    optimizer = support.make_optimizer(worker_num=2)
    marker = tmp_path / "strategies.json"
    summary = tmp_path / "total_summary.csv"

    started = time.monotonic()
    with pytest.raises(RuntimeError) as excinfo:
        optimizer.go(out_marker_file=str(marker), out_summary_file=str(summary))
    elapsed = time.monotonic() - started

    assert "exitcode=3" in str(excinfo.value)
    assert elapsed < 15.0, "fail-fast must not wait for the 30s sibling to finish"
    records = support.read_json_lines(tmp_path / "children.jsonl")
    assert len(records) == 2, "the busy sibling must have started before being killed"
    assert support.wait_for_no_worker_children() == []
    assert not summary.exists()
    _dead(optimizer)


def test_fail_fast_reaps_busy_sibling_leaving_no_child_behind(tmp_path, monkeypatch):
    import multiprocessing
    import time

    plans = {
        "Worker[1]": {"behaviour": "exit_nonzero", "code": 1},
        "Worker[2]": {"behaviour": "sleep", "sleep": 60.0},
    }
    support.install_stubs(monkeypatch, tmp_path / "children.jsonl", plans=plans)
    optimizer = support.make_optimizer(worker_num=2)
    with pytest.raises(RuntimeError):
        optimizer.go(out_marker_file=str(tmp_path / "strategies.json"),
                     out_summary_file=str(tmp_path / "total_summary.csv"))

    deadline = time.monotonic() + 10.0
    while multiprocessing.active_children() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert multiprocessing.active_children() == []
    for child in multiprocessing.active_children():
        assert "Worker[" not in child.name

