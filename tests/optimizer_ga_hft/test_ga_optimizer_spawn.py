# -*- coding: utf-8 -*-
"""Regression tests for the spawn-based GA optimization path.

The refactored optimizer must:

  * use multiprocessing.get_context("spawn") for its Pool/Manager without
    calling multiprocessing.set_start_method() globally;
  * hand module-level, picklable callables to the workers (never a bound
    method of the optimizer);
  * close/join the pool and shut the Manager down on every path;
  * propagate a worker failure back to the caller.
"""

import importlib
import inspect
import multiprocessing
import os
import pickle
import subprocess
import sys
import warnings

import pandas as pd
import pytest

import ga_hft_helpers as helpers

from wtpy.apps.WtCtaGAOptimizer import WtCtaGAOptimizer

# wtpy.apps re-exports the class under the module name, so importlib is the
# only reliable way to reach the module itself.
ga_module = importlib.import_module("wtpy.apps.WtCtaGAOptimizer")

pytestmark = pytest.mark.timeout(300)


def _pool_children():
    """Alive children created by the optimizer (Manager processes excluded)."""
    return [
        child
        for child in multiprocessing.active_children()
        if child.is_alive() and not child.name.startswith("SyncManager")
    ]


def _managers():
    return [
        child
        for child in multiprocessing.active_children()
        if child.is_alive() and child.name.startswith("SyncManager")
    ]


def _tiny_optimizer(worker_num=2):
    optimizer = WtCtaGAOptimizer(worker_num=worker_num, population_size=2, ngen_size=1)
    optimizer.set_strategy(helpers.MiniCtaStrategy, "ga_")
    optimizer.set_optimizing_target("逐笔胜率%")
    # 个体长度等于可变参数个数，至少两个才能做两点交叉
    optimizer.add_mutable_param("k1", 0.1, 0.3, 0.1)
    optimizer.add_mutable_param("k2", 0.1, 0.3, 0.1)
    optimizer.add_fixed_param("code", helpers.CTA_CODE)
    optimizer.config_backtest_env(
        str(helpers.CTA_DEPS_DIR), "configbt.yaml", "csv", str(helpers.CTA_STORAGE_DIR)
    )
    optimizer.config_backtest_time(201909100930, 201909201500)
    return optimizer


def test_spawn_context_is_spawn_and_cached():
    context = ga_module._spawn_context()
    assert context.get_start_method() == "spawn"
    assert ga_module._spawn_context() is context


def test_import_never_calls_set_start_method():
    code = (
        "import multiprocessing\n"
        "calls = []\n"
        "original = multiprocessing.set_start_method\n"
        "def guard(*args, **kwargs):\n"
        "    calls.append(args)\n"
        "    return original(*args, **kwargs)\n"
        "multiprocessing.set_start_method = guard\n"
        "import importlib\n"
        "ga = importlib.import_module('wtpy.apps.WtCtaGAOptimizer')\n"
        "hft = importlib.import_module('wtpy.apps.WtHftOptimizer')\n"
        "ga._spawn_context()\n"
        "hft._spawn_context()\n"
        "import sys; sys.stdout.write(repr(calls))\n"
    )
    completed = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "[]", completed.stdout


def test_evaluate_context_is_picklable_and_holds_no_bound_methods():
    optimizer = _tiny_optimizer(worker_num=1)
    try:
        context = optimizer._build_evaluate_context(201909100930, 201909201500)
        restored = pickle.loads(pickle.dumps(context))
    finally:
        optimizer.close()

    assert restored["strategy_type"] is helpers.MiniCtaStrategy
    assert restored["deps_dir"] == str(helpers.CTA_DEPS_DIR)
    assert restored["fixed_params"] == {"code": helpers.CTA_CODE}
    assert restored["start_time"] == 201909100930
    for value in context.values():
        assert not hasattr(value, "__self__"), "a bound method leaked into the payload"
        assert not isinstance(value, WtCtaGAOptimizer)


def test_evaluate_and_mutate_are_module_level():
    for function in (ga_module.evaluate_params, ga_module.mutate_ga_individual):
        assert "." not in function.__qualname__, function.__qualname__
        assert "self" not in inspect.signature(function).parameters

    parameters = list(inspect.signature(ga_module.evaluate_params).parameters)
    assert parameters[0] == "context"
    assert parameters[1] == "params"


def test_mutate_ga_individual_swaps_settings():
    individual = [("k1", 0.1), ("k2", 0.2)]
    settings = [[("k1", 0.9)], [("k2", 0.8)]]

    mutated, = ga_module.mutate_ga_individual(list(individual), settings, 1.0)
    assert mutated == settings

    untouched, = ga_module.mutate_ga_individual(list(individual), settings, 0.0)
    assert untouched == individual

    short, = ga_module.mutate_ga_individual([("k1", 0.1)], settings, 1.0)
    assert short == settings[:1]


def test_cache_dict_is_lazy_and_close_shuts_the_manager_down():
    optimizer = WtCtaGAOptimizer(worker_num=1)
    assert optimizer._manager is None

    cache = optimizer.cache_dict
    manager = optimizer._manager
    assert manager is not None
    cache["probe"] = {"value": 1}
    assert dict(optimizer.cache_dict) == {"probe": {"value": 1}}

    optimizer.close()
    assert optimizer._manager is None
    assert not manager._process.is_alive()


@pytest.mark.native
def test_in_process_evaluate_func_still_works(cta_workdir, native_data):
    """evaluate_func remains a usable public entry point outside the pool."""
    optimizer = _tiny_optimizer(worker_num=1)
    cache = {}
    try:
        result = optimizer.evaluate_func(
            201909100930, 201909201500, cache, [("k1", 0.1), ("k2", 0.2)]
        )
    finally:
        optimizer.close()

    assert isinstance(result, tuple) and len(result) == 1
    assert isinstance(result[0], float)
    assert len(cache) == 1
    name, record = next(iter(cache.items()))
    assert name.startswith("ga_")
    assert record["name"] == name
    assert record["逐笔胜率%"] == result[0]


@pytest.mark.native
def test_run_ga_optimizer_uses_spawn_workers(cta_workdir, native_data):
    before = _pool_children()
    optimizer = _tiny_optimizer(worker_num=2)
    try:
        optimizer.run_ga_optimizer({"start_time": 201909100930, "end_time": 201909201500})
        records = dict(optimizer.cache_dict)
    finally:
        optimizer.close()

    assert _pool_children() == before, "the spawn pool must be closed and joined"
    assert records, "every evaluated individual must be cached by the spawn workers"
    for name, record in records.items():
        assert name.startswith("ga_")
        assert record["name"] == name
        assert record["逐笔胜率%"] >= 0
    assert list((cta_workdir / "outputs_bt").glob("*/summary.json"))


@pytest.mark.native
def test_go_runs_spawn_pool_and_writes_summary(cta_workdir, native_data):
    """go() keeps its contract: run the GA in spawn workers and score the result."""
    before = _pool_children()
    optimizer = _tiny_optimizer(worker_num=2)
    try:
        optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")
        assert _managers() == [], "go() releases the Manager it created"
        assert len(optimizer.cache_dict) >= 1, "go() keeps a plain snapshot for a later analyze()"
        frame = pd.read_csv("total_summary.csv", encoding="utf-8-sig")
    finally:
        optimizer.close()

    assert _pool_children() == before
    assert len(frame) >= 1
    assert "逐笔胜率%" in frame.columns
    assert frame["逐笔胜率%"].max() >= 0


@pytest.mark.native
def test_run_ga_optimizer_propagates_worker_failure(cta_workdir, native_data):
    before = _pool_children()
    optimizer = WtCtaGAOptimizer(worker_num=2, population_size=2, ngen_size=1)
    try:
        optimizer.set_strategy(helpers.ExplodingCtaStrategy, "ga_")
        optimizer.set_optimizing_target("逐笔胜率%")
        optimizer.add_listed_param("k1", [0.1, 0.2])
        optimizer.add_fixed_param("code", helpers.CTA_CODE)
        optimizer.config_backtest_env(
            str(helpers.CTA_DEPS_DIR), "configbt.yaml", "csv", str(helpers.CTA_STORAGE_DIR)
        )
        optimizer.config_backtest_time(201909100930, 201909201500)
        with pytest.raises(ValueError, match="exploding strategy"):
            optimizer.run_ga_optimizer({"start_time": 201909100930, "end_time": 201909201500})
    finally:
        optimizer.close()

    assert _pool_children() == before, "a failing pool must be terminated and joined"

@pytest.mark.native
def test_go_releases_manager_rebuilds_and_has_no_pandas_deprecation(cta_workdir, native_data):
    """go() owns its Manager: shutdown on exit, rebuild on the next run, no inplace= left."""
    pandas_warning = getattr(pd.errors, "Pandas4Warning", None)
    assert _managers() == []

    optimizer = _tiny_optimizer(worker_num=2)
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            if pandas_warning is not None:
                warnings.filterwarnings("error", category=pandas_warning)
            optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")
            first = pd.read_csv("total_summary.csv", encoding="utf-8-sig")
            assert _managers() == [], "go() must shut down the Manager it created"
            assert len(optimizer.cache_dict) >= 1, "the result snapshot must survive the shutdown"

            optimizer.go(out_marker_file="strategies2.json", out_summary_file="total_summary2.csv")
            second = pd.read_csv("total_summary2.csv", encoding="utf-8-sig")
            assert _managers() == [], "a repeated go() must shut its Manager down too"
    finally:
        optimizer.close()

    inplace = [str(item.message) for item in caught if "inplace" in str(item.message)]
    assert inplace == [], inplace
    # GA samples random parameter settings per run, so the row counts differ;
    # both runs must still report their evaluated parameter sets.
    assert len(first) >= 1 and len(second) >= 1


@pytest.mark.native
def test_analyze_after_go_uses_the_result_snapshot(cta_workdir, native_data):
    """go() shutdown must not break the documented go() -> analyze() flow."""
    optimizer = _tiny_optimizer(worker_num=2)
    try:
        optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")
        assert _managers() == []
        optimizer.analyze(out_marker_file="strategies.json", out_summary_file="analyzed_summary.csv")
        assert _managers() == [], "analyze() must read the snapshot without creating a Manager"
    finally:
        optimizer.close()

    frame = pd.read_csv("analyzed_summary.csv")
    assert len(frame) >= 1
    assert "逐笔胜率%" in frame.columns


def test_external_cache_dict_is_not_shut_down():
    """close() only owns the Manager it created; a user cache_dict stays usable."""
    optimizer = WtCtaGAOptimizer(worker_num=1)
    external = {"probe": {"name": "external"}}
    optimizer.cache_dict = external

    optimizer.close()

    assert optimizer.cache_dict is external
    assert dict(external) == {"probe": {"name": "external"}}
    assert _managers() == []

@pytest.mark.native
def test_run_ga_optimizer_after_go_keeps_writing_the_shared_cache(cta_workdir, native_data):
    """A later run must not hand the go() snapshot dict to the spawn workers."""
    optimizer = _tiny_optimizer(worker_num=2)
    try:
        optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")
        snapshot = {record["name"] for record in optimizer._cache_values()}
        assert len(snapshot) >= 1
        assert _managers() == []

        # evaluate_params命名只用可变参数，add_fixed_param不会产生新key；
        # 这里加一个新的可变参数k3：第二轮所有key必带k3，与第一轮key不相交，
        # 缓存是否增长不再依赖随机采样到的组合
        assert all("k3" not in name for name in snapshot)
        optimizer.add_mutable_param("k3", 0.5, 0.7, 0.1)
        optimizer.run_ga_optimizer({"start_time": 201909100930, "end_time": 201909201500})

        assert optimizer._cache_live, "shared writes must use a rebuilt owned Manager proxy"
        records = {record["name"]: record for record in optimizer._cache_values()}
        after_run = set(records)
        new_names = after_run - snapshot
        assert new_names, "the second run must add new records"
        assert snapshot < after_run, "child cache writes were silently dropped"
        assert all("k3" in name for name in new_names)

        # 每条记录都必须真的落在重建出的共享proxy里，而不是某个副本dict
        proxy = optimizer._shared_cache()
        assert dict(proxy) == records
        for name in new_names:
            assert proxy[name]["name"] == name
    finally:
        optimizer.close()

    assert _managers() == []


def test_snapshot_transition_rebuilds_a_single_owned_manager():
    """The go() snapshot is converted exactly once into an owned Manager proxy."""
    optimizer = WtCtaGAOptimizer(worker_num=1)
    optimizer._cache_dict = {"snap": {"name": "snap"}}
    optimizer._cache_owned = False
    optimizer._cache_live = False
    try:
        snapshot_view = optimizer.cache_dict
        assert isinstance(snapshot_view, dict), "the plain snapshot stays readable as-is"
        assert _managers() == [], "reading the snapshot must not create a Manager"

        cache = optimizer._shared_cache()
        assert _managers(), "a plain snapshot must be converted into an owned Manager proxy"
        assert dict(cache) == {"snap": {"name": "snap"}}
        assert optimizer._shared_cache() is cache, "repeated access must not rebuild again"
        assert len(_managers()) == 1
    finally:
        optimizer.close()

    assert _managers() == []

def test_start_method_env_override(monkeypatch):
    """The context follows WT_GA_START_METHOD, cached per start method."""
    methods = [method for method in multiprocessing.get_all_start_methods() if method != "fork"]
    assert "spawn" in methods
    for method in methods:
        monkeypatch.setenv("WT_GA_START_METHOD", method)
        context = ga_module._spawn_context()
        assert context.get_start_method() == method
        assert ga_module._spawn_context() is context, "one cached context per start method"


def test_process_map_uses_one_process_per_task():
    """One backtest per process: Linux cannot build a second native engine in one process."""
    context = ga_module._spawn_context()
    results = ga_module._process_map(
        context, helpers.payload_probe, [{"value": 1}, {"value": 2}, {"value": 3}], workers=2
    )

    assert [item["value"] for item in results] == [2, 3, 4], results
    pids = {item["pid"] for item in results}
    assert len(pids) == 3, "every evaluation must run in its own process"
    assert os.getpid() not in pids


def test_process_map_propagates_child_error_with_traceback():
    context = ga_module._spawn_context()
    with pytest.raises(ValueError, match="worker boom") as info:
        ga_module._process_map(context, helpers.raise_payload_error, [{"message": "worker boom"}], workers=1)

    notes = "\n".join(getattr(info.value, "__notes__", []) or [])
    assert "raise_payload_error" in notes, notes


@pytest.mark.native
def test_run_ga_optimizer_under_forkserver(cta_workdir, native_data, monkeypatch):
    """forkserver evidence: the same real GA task must run and clean up under forkserver."""
    if "forkserver" not in multiprocessing.get_all_start_methods():
        pytest.skip("forkserver is not available on this platform")
    monkeypatch.setenv("WT_GA_START_METHOD", "forkserver")

    before = _pool_children()
    optimizer = _tiny_optimizer(worker_num=2)
    try:
        assert ga_module._spawn_context().get_start_method() == "forkserver"
        optimizer.run_ga_optimizer({"start_time": 201909100930, "end_time": 201909201500})
        records = dict(optimizer.cache_dict)
    finally:
        optimizer.close()

    assert records, "the forkserver workers must evaluate and cache individuals"
    for name, record in records.items():
        assert name.startswith("ga_")
        assert record["逐笔胜率%"] >= 0
        assert record["name"] == name
    assert _pool_children() == before
    assert _managers() == []
