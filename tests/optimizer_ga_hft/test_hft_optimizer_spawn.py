# -*- coding: utf-8 -*-
"""Regression tests for the spawn-based HFT optimizer plumbing.

The group path is the historical CTA-engine + K-line fast path, the single-task
worker is the only ET_HFT path, and real tick replay lives in
test_hft_real_tick.py.  These tests pin: module-level picklable workers, large
results read before joining, traceback-carrying failures, fail-fast shutdown,
reaped children and the engine type of each worker.
"""

import importlib
import inspect
import multiprocessing
import os
import pathlib
import pickle
import time

import pandas as pd
import pytest

import ga_hft_helpers as helpers

from wtpy import EngineType
from wtpy.apps.WtHftOptimizer import WtHftOptimizer

# wtpy.apps re-exports the class under the module name, so importlib is the
# only reliable way to reach the module itself.
hft_module = importlib.import_module("wtpy.apps.WtHftOptimizer")

pytestmark = pytest.mark.timeout(300)


def _pool_children():
    return [
        child
        for child in multiprocessing.active_children()
        if child.is_alive() and not child.name.startswith("SyncManager")
    ]


def _params(name="hft_k1_0.1", **extra):
    params = {
        "name": name,
        "start_time": 201909100930,
        "end_time": 201909201500,
        "k1": 0.1,
        "code": helpers.CTA_CODE,
    }
    params.update(extra)
    return params


def _optimizer(worker_num=2):
    optimizer = WtHftOptimizer(worker_num=worker_num)
    optimizer.set_strategy(helpers.MiniCtaStrategy, "hft_")
    optimizer.add_mutable_param("k1", 0.1, 0.3, 0.1)
    optimizer.add_fixed_param("code", helpers.CTA_CODE)
    optimizer.config_backtest_env(
        str(helpers.CTA_DEPS_DIR), "configbt.yaml", "csv", str(helpers.CTA_STORAGE_DIR)
    )
    optimizer.config_backtest_time(201909100930, 201909201500)
    return optimizer


def _fake_gen(tasks):
    """Parent-side __gen_tasks__ replacement; never pickled into a child."""
    import json

    def fake(self, markerfile="strategies.json"):
        with open(markerfile, "w", encoding="utf-8") as handle:
            json.dump({task["name"]: task for task in tasks}, handle)
        return [dict(task) for task in tasks]

    return fake


def test_task_payload_never_carries_the_optimizer(cta_workdir):
    optimizer = _optimizer()
    payload = optimizer._build_task_payload(_params())
    restored = pickle.loads(pickle.dumps(payload))

    assert restored["strategy_type"] is helpers.MiniCtaStrategy
    assert restored["params"]["name"] == "hft_k1_0.1"
    assert restored["env_params"]["deps_dir"] == str(helpers.CTA_DEPS_DIR)
    assert isinstance(restored["logcfg_template"], str)
    assert "$NAME$" in restored["logcfg_template"]

    for key, value in payload.items():
        assert not inspect.ismethod(value), "%s is a bound method" % key
        assert not isinstance(value, WtHftOptimizer), "%s is the optimizer" % key
        if isinstance(value, dict):
            for inner_key, inner in value.items():
                assert not inspect.ismethod(inner), "%s[%s] is a bound method" % (key, inner_key)


def test_group_payload_is_picklable(cta_workdir):
    optimizer = _optimizer()
    payload = optimizer._build_task_group_payload([_params("a"), _params("b")])
    restored = pickle.loads(pickle.dumps(payload))

    assert [item["name"] for item in restored["params"]] == ["a", "b"]
    assert restored["strategy_type"] is helpers.MiniCtaStrategy


def test_worker_entry_points_are_module_level():
    for function in (
        hft_module.execute_task_payload,
        hft_module.execute_task_group_payload,
        hft_module.analyze_result,
    ):
        assert "." not in function.__qualname__, function.__qualname__
    for function in (hft_module.execute_task_payload, hft_module.execute_task_group_payload):
        assert "self" not in inspect.signature(function).parameters


def test_spawn_task_runs_module_level_target_in_a_child():
    before = _pool_children()
    task = hft_module._SpawnTask(helpers.payload_probe, {"value": 41})
    task.start()
    result = task.join()

    assert result["pid"] != os.getpid()
    assert result["value"] == 42
    assert task.exitcode == 0
    assert _pool_children() == before


def test_spawn_task_returns_results_larger_than_the_pipe_buffer():
    """join() must read the pipe first: 64 KiB+ results would deadlock otherwise."""
    before = _pool_children()
    for size in (1024 * 1024, 4 * 1024 * 1024):
        begin = time.perf_counter()
        task = hft_module._SpawnTask(helpers.big_result, {"size": size})
        try:
            task.start()
            result = task.join()  # no timeout on purpose
        finally:
            task.close()
        elapsed = time.perf_counter() - begin

        assert len(result["blob"]) == size
        assert result["size"] == size
        assert task.exitcode == 0
        assert elapsed < 60
    assert _pool_children() == before


def test_spawn_task_timeout_kills_the_child_and_closes_pipes():
    before = _pool_children()
    task = hft_module._SpawnTask(helpers.payload_sleep, {"seconds": 5.0, "marker": "slow"})
    try:
        task.start()
        with pytest.raises(TimeoutError):
            task.join(timeout=0.5)
        assert task.exitcode is not None, "the timed-out child must be reaped"
    finally:
        task.close()
    assert _pool_children() == before


def test_spawn_task_propagates_child_exception_and_reaps():
    before = _pool_children()
    task = hft_module._SpawnTask(helpers.raise_payload_error, {"message": "worker boom"})
    task.start()

    with pytest.raises(ValueError, match="worker boom"):
        task.join()

    assert task.exitcode is not None
    assert task.exitcode != 0
    assert _pool_children() == before


def test_child_traceback_is_attached_to_the_parent_error():
    task = hft_module._SpawnTask(helpers.raise_payload_error, {"message": "traceback-boom"})
    try:
        task.start()
        with pytest.raises(ValueError, match="traceback-boom") as info:
            task.join()
    finally:
        task.close()

    notes = "\n".join(getattr(info.value, "__notes__", []) or [])
    assert "raise_payload_error" in notes, notes
    assert "ValueError" in notes, notes
    assert info.value.__cause__ is None, "the traceback must ride on notes, not replace the cause"


def test_repeated_spawn_runs_are_isolated_and_clean():
    before = _pool_children()
    pids = []
    for marker in range(3):
        result = hft_module._run_in_subprocess(
            helpers.payload_sleep, {"seconds": 0.01, "marker": marker}
        )
        assert result["marker"] == marker
        pids.append(result["pid"])

    assert len(set(pids)) == 3
    assert os.getpid() not in pids
    assert _pool_children() == before


def test_task_splitting_never_produces_zero_step():
    assert [len(chunk) for chunk in hft_module._split_tasks([{"name": "only"}], 8)] == [1]
    five = [{"name": str(index)} for index in range(5)]
    assert [len(chunk) for chunk in hft_module._split_tasks(five, 2)] == [3, 2]
    assert hft_module._split_tasks([], 4) == []


def test_group_worker_is_cta_and_single_task_worker_is_hft(monkeypatch, cta_workdir):
    """Lock the engine type of both workers: the group path stays the CTA fast path."""
    helpers.ENGINE_RECORDS.clear()
    monkeypatch.setattr(hft_module, "WtBtEngine", helpers.RecordedBtEngine)
    analysed = []
    monkeypatch.setattr(
        hft_module,
        "analyze_result",
        lambda name, time_range, params, output_root="./outputs_bt": analysed.append(name),
    )
    env = {
        "deps_dir": str(helpers.CTA_DEPS_DIR),
        "cfgfile": "configbt.yaml",
        "storage_type": "csv",
        "storage_path": str(helpers.CTA_STORAGE_DIR),
        "storage": None,
    }

    group_payload = {
        "env_params": env,
        "strategy_type": helpers.MiniCtaStrategy,
        "cpp_stra_module": None,
        "cpp_stra_type": None,
        "params": [_params("grp_a")],
        "logcfg_template": helpers.LOGCFG_TEMPLATE,
        "logcfg_is_yaml": True,
    }
    names = hft_module.execute_task_group_payload(group_payload)
    group_engine = helpers.ENGINE_RECORDS[-1]
    kinds = [call[0] for call in group_engine.calls]
    assert group_engine.eType == EngineType.ET_CTA
    assert "set_cta_strategy" in kinds and "set_hft_strategy" not in kinds
    assert group_engine.released == 1
    assert names == ["grp_a"]

    single_payload = dict(group_payload, params=_params("single_a"))
    name = hft_module.execute_task_payload(single_payload)
    single_engine = helpers.ENGINE_RECORDS[-1]
    kinds = [call[0] for call in single_engine.calls]
    assert single_engine.eType == EngineType.ET_HFT
    assert "set_hft_strategy" in kinds and "set_cta_strategy" not in kinds
    assert single_engine.released == 1
    assert name == "single_a"
    assert analysed == ["grp_a", "single_a"]


@pytest.mark.native
def test_go_cta_group_path_runs_in_spawn_children_and_writes_summary(cta_workdir, native_data):
    """go() runs the group worker (ET_CTA + m5 K lines) in spawn children."""
    before = _pool_children()
    optimizer = _optimizer(worker_num=2)
    optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")

    assert _pool_children() == before, "every group worker must be joined"

    summaries = sorted((cta_workdir / "outputs_bt").glob("*/summary.json"))
    assert summaries, "the child processes must write one summary per parameter set"

    frame = pd.read_csv("total_summary.csv")
    assert len(frame) == len(summaries)
    assert "胜率" in frame.columns
    assert frame["总交易次数"].sum() > 0


@pytest.mark.native
def test_go_cta_group_path_propagates_worker_failure(cta_workdir, native_data):
    before = _pool_children()
    optimizer = _optimizer(worker_num=2)
    optimizer.set_strategy(helpers.ExplodingCtaStrategy, "hft_")

    with pytest.raises(ValueError, match="exploding strategy"):
        optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")

    assert _pool_children() == before


def test_go_start_failure_reaps_started_workers(monkeypatch, cta_workdir):
    """A failing start() must not leak the workers that already started."""
    before = _pool_children()
    original_start = hft_module._SpawnTask.start
    calls = {"count": 0}

    def flaky_start(self):
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("cannot start worker 2")
        return original_start(self)

    monkeypatch.setattr(hft_module._SpawnTask, "start", flaky_start)
    monkeypatch.setattr(hft_module, "execute_task_group_payload", helpers.group_worker_boom)
    monkeypatch.setattr(
        WtHftOptimizer,
        "__gen_tasks__",
        _fake_gen([_params("rev_a"), _params("rev_b")]),
    )

    optimizer = _optimizer(worker_num=2)
    with pytest.raises(OSError, match="cannot start worker 2"):
        optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")

    assert _pool_children() == before
    assert not any(child.name == "wtpy-hft-worker-1" for child in _pool_children())


def test_go_fail_fast_terminates_the_slow_sibling(monkeypatch, cta_workdir):
    """The first worker failure aborts the run without waiting for slow workers."""
    before = _pool_children()
    monkeypatch.setattr(hft_module, "execute_task_group_payload", helpers.group_worker_slow_sentinel)
    monkeypatch.setattr(
        WtHftOptimizer,
        "__gen_tasks__",
        _fake_gen([_params("slow_1", sleep=3.0), _params("boom_2")]),
    )

    optimizer = _optimizer(worker_num=2)
    with pytest.raises(ValueError, match="group boom"):
        optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")

    assert not pathlib.Path("slow_sibling_finished.txt").exists(), (
        "fail-fast must terminate the slow sibling instead of letting it finish"
    )
    assert _pool_children() == before

def test_start_method_env_override(monkeypatch):
    methods = [method for method in multiprocessing.get_all_start_methods() if method != "fork"]
    assert "spawn" in methods
    for method in methods:
        monkeypatch.setenv("WT_HFT_START_METHOD", method)
        context = hft_module._spawn_context()
        assert context.get_start_method() == method
        assert hft_module._spawn_context() is context


@pytest.mark.parametrize("method", ["spawn", "forkserver"])
def test_spawn_task_works_under_requested_start_method(method, monkeypatch):
    """The task machinery itself must not depend on the default spawn context."""
    if method not in multiprocessing.get_all_start_methods():
        pytest.skip("%s is not available on this platform" % method)
    monkeypatch.setenv("WT_HFT_START_METHOD", method)

    before = _pool_children()
    result = hft_module._run_in_subprocess(helpers.payload_probe, {"value": 41})

    assert hft_module._spawn_context().get_start_method() == method
    assert result["pid"] != os.getpid()
    assert result["value"] == 42
    assert _pool_children() == before

def test_go_cleanup_survives_a_broken_connection_wait(monkeypatch, cta_workdir):
    """A failing connection.wait must raise and still reap every started worker."""
    monkeypatch.setattr(hft_module, "execute_task_group_payload", helpers.group_worker_slow_sentinel)
    monkeypatch.setattr(
        WtHftOptimizer,
        "__gen_tasks__",
        _fake_gen([_params("slow_1", sleep=5.0), _params("boom_2")]),
    )

    def boom(*args, **kwargs):
        raise OSError("wait exploded")

    monkeypatch.setattr(hft_module.multiprocessing.connection, "wait", boom)

    before = _pool_children()
    optimizer = _optimizer(worker_num=2)
    with pytest.raises(RuntimeError, match="等待优化器子进程失败"):
        optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")

    assert _pool_children() == before, "cleanup must not leak workers when wait itself fails"
