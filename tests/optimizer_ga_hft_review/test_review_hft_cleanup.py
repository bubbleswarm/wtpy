# -*- coding: utf-8 -*-
"""Independent review tests for cleanup, fail-fast and pipe handling in
WtHftOptimizer (round 2 / SA5 contracts).
"""

import importlib
import json
import multiprocessing
import pathlib
import traceback

import pytest

import review_helpers as helpers
from wtpy.apps.WtHftOptimizer import WtHftOptimizer

hft_module = importlib.import_module("wtpy.apps.WtHftOptimizer")

pytestmark = pytest.mark.timeout(300)


def _live_children():
    return [
        child
        for child in multiprocessing.active_children()
        if child.is_alive() and not child.name.startswith("SyncManager")
    ]


def _fake_gen(tasks):
    def fake(self, markerfile="strategies.json"):
        with open(markerfile, "w", encoding="utf-8") as handle:
            json.dump({task["name"]: task for task in tasks}, handle)
        return tasks
    return fake


TASK = {"start_time": 201909100930, "end_time": 201909201500, "k1": 0.1}


def test_start_failure_reaps_already_started_workers(monkeypatch, cta_workdir):
    """SA5: a failure inside go()'s start loop must reap the workers already started."""
    assert _live_children() == []
    original_start = hft_module._SpawnTask.start
    calls = {"count": 0}

    def flaky_start(self):
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("cannot start worker 2")
        return original_start(self)

    monkeypatch.setattr(hft_module._SpawnTask, "start", flaky_start)
    monkeypatch.setattr(hft_module, "execute_task_group_payload", helpers.group_worker)
    monkeypatch.setattr(WtHftOptimizer, "__gen_tasks__",
                        _fake_gen([dict(TASK, name="rev_a"), dict(TASK, name="rev_b")]))

    optimizer = WtHftOptimizer(worker_num=2)
    optimizer.set_strategy(helpers.MiniCtaStrategy, "rev_")
    try:
        with pytest.raises(OSError, match="cannot start worker 2"):
            optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")
        assert _live_children() == [], "the already started worker must be terminated and reaped"
    finally:
        for child in _live_children():
            child.terminate()
            child.join(5)


def test_worker_failure_stops_the_slow_sibling(monkeypatch, cta_workdir):
    """SA5: the first worker error aborts the batch instead of waiting for the others."""
    tasks = [dict(TASK, name="slow_1", sleep=5.0), dict(TASK, name="boom_2")]
    monkeypatch.setattr(hft_module, "execute_task_group_payload", helpers.group_worker_sentinel)
    monkeypatch.setattr(WtHftOptimizer, "__gen_tasks__", _fake_gen(tasks))

    optimizer = WtHftOptimizer(worker_num=2)
    optimizer.set_strategy(helpers.MiniCtaStrategy, "rev_")
    try:
        with pytest.raises(ValueError, match="group boom"):
            optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")
        assert not pathlib.Path("slow_sibling_finished.txt").exists(), (
            "the slow sibling must be terminated before it finishes its work"
        )
        assert _live_children() == [], "every remaining worker must be terminated and reaped"
    finally:
        for child in _live_children():
            child.terminate()
            child.join(5)


def test_go_documents_the_cta_fast_path():
    """The CTA behaviour must be discoverable from the public API, not just from tests."""
    doc = hft_module.WtHftOptimizer.go.__doc__ or ""
    assert "ET_CTA" in doc, doc
    assert "tick" in doc.lower(), doc
    assert "execute_task_payload" in doc, doc


def test_wait_failure_reaps_workers_and_raises(monkeypatch, cta_workdir):
    """Round 3: a connection.wait failure is raised, not silently turned into a full join."""
    tasks = [dict(TASK, name="slow_1", sleep=5.0), dict(TASK, name="boom_2")]
    monkeypatch.setattr(hft_module, "execute_task_group_payload", helpers.group_worker_sentinel)
    monkeypatch.setattr(WtHftOptimizer, "__gen_tasks__", _fake_gen(tasks))

    def boom(*args, **kwargs):
        raise OSError("wait exploded")

    monkeypatch.setattr(hft_module.multiprocessing.connection, "wait", boom)

    optimizer = WtHftOptimizer(worker_num=2)
    optimizer.set_strategy(helpers.MiniCtaStrategy, "rev_")
    try:
        with pytest.raises(RuntimeError, match="等待优化器子进程失败"):
            optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")
        assert _live_children() == [], "the finally block must reap every pending worker"
    finally:
        for child in _live_children():
            child.terminate()
            child.join(5)


def test_child_traceback_is_kept_in_the_exception_notes():
    """SA5: the child traceback text is attached to the propagated exception."""
    task = hft_module._SpawnTask(helpers.fail_fast_probe, {"message": "review-boom"})
    try:
        task.start()
        with pytest.raises(RuntimeError) as info:
            task.join()
    finally:
        task.close()

    notes = getattr(info.value, "__notes__", [])
    joined = "".join(notes)
    assert notes, "the propagated exception must carry the child traceback as notes"
    assert "子进程 traceback" in joined
    assert "fail_fast_probe" in joined, "the child-side frames must survive the pipe"
    assert info.value.__cause__ is None


@pytest.mark.parametrize("size", [1024 * 1024, 4 * 1024 * 1024])
def test_large_results_are_received_without_a_timeout(size):
    """SA5: join() reads the pipe before waiting, so oversized results cannot deadlock.

    No timeout is passed here on purpose: the call must return on its own.
    """
    result = hft_module._run_in_subprocess(helpers.big_result, {"size": size})
    assert len(result["blob"]) == size, len(result["blob"])


@pytest.mark.parametrize("worker_num", [0, None, True, 1, 2, 3, 999])
def test_split_tasks_never_produces_an_empty_worker(worker_num):
    tasks = [{"name": str(index)} for index in range(5)]
    groups = hft_module._split_tasks(tasks, worker_num)
    assert groups, worker_num
    assert all(group for group in groups), groups
    assert [task["name"] for group in groups for task in group] == [task["name"] for task in tasks]
    if worker_num in (1, 0, None, True):
        assert len(groups) == 1
    assert hft_module._split_tasks([], 4) == []


def test_repeated_go_runs_are_stable(monkeypatch, cta_workdir):
    """Two consecutive go() calls must neither leak children nor duplicate rows."""
    monkeypatch.setattr(hft_module, "execute_task_group_payload", helpers.group_worker_writing_outputs)

    optimizer = WtHftOptimizer(worker_num=2)
    optimizer.set_strategy(helpers.MiniCtaStrategy, "rev_")
    optimizer.add_listed_param("k1", [0.1, 0.2])
    optimizer.add_fixed_param("code", helpers.CTA_CODE)
    optimizer.config_backtest_env(str(helpers.COMMON_DEPS), "configbt.yaml", "csv", str(helpers.STORAGE_DIR))
    optimizer.config_backtest_time(201909100930, 201909201500)

    outputs = []
    try:
        for run in range(2):
            optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")
            outputs.append(pathlib.Path("total_summary.csv").read_text(encoding="utf-8-sig"))
            assert _live_children() == [], "run %d left a worker behind" % (run + 1)
    finally:
        for child in _live_children():
            child.terminate()
            child.join(5)

    assert outputs[0] == outputs[1]
    assert len(outputs[0].splitlines()) == 3, "two parameter sets -> header plus two rows"
