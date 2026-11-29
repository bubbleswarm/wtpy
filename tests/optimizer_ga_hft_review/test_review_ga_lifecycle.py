# -*- coding: utf-8 -*-
"""Independent review tests for WtCtaGAOptimizer lifecycle and output semantics.

Round 2 (SA5) contracts checked here:

  * go() owns the Manager it creates and shuts it down in a finally block,
    leaving a plain-dict snapshot so analyze() still works afterwards;
  * a cache dict supplied by the caller is not closed by close();
  * a failed GA run can be followed by a successful one on the same instance;
  * go() with an empty cache still raises a bare IndexError (unchanged);
  * go() no longer uses pandas inplace= (pandas 3.1 deprecates it, PDEP-8).
"""

import importlib
import multiprocessing
import warnings

import pandas as pd
import pytest

import review_helpers as helpers
from wtpy.apps.WtCtaGAOptimizer import WtCtaGAOptimizer

ga_module = importlib.import_module("wtpy.apps.WtCtaGAOptimizer")

pytestmark = pytest.mark.timeout(600)

TIME_RANGE = {"start_time": 201909100930, "end_time": 201909201500}


def _managers():
    return [
        child
        for child in multiprocessing.active_children()
        if child.is_alive() and child.name.startswith("SyncManager")
    ]


def _tiny_optimizer(worker_num=1):
    optimizer = WtCtaGAOptimizer(worker_num=worker_num, population_size=2, ngen_size=1)
    optimizer.set_strategy(helpers.MiniCtaStrategy, "rev_")
    optimizer.set_optimizing_target("逐笔胜率%")
    optimizer.add_mutable_param("k1", 0.1, 0.3, 0.1)
    optimizer.add_mutable_param("k2", 0.1, 0.3, 0.1)
    optimizer.add_fixed_param("code", helpers.CTA_CODE)
    optimizer.config_backtest_env(str(helpers.COMMON_DEPS), "configbt.yaml", "csv", str(helpers.STORAGE_DIR))
    optimizer.config_backtest_time(201909100930, 201909201500)
    return optimizer


def _skip_without_data():
    if not helpers.native_cta_data_available():
        pytest.skip("demo dependency files or csv bars are not available")


@pytest.mark.native
def test_go_releases_the_manager_and_keeps_a_result_snapshot(cta_workdir):
    """go() is the documented entry point: it must not leak the Manager.

    The SA5 contract: go() shuts the instance-owned Manager down in a finally
    block and stores a plain-dict snapshot, so analyze() still sees this run's
    results without a live Manager.
    """
    _skip_without_data()
    assert _managers() == []
    optimizer = _tiny_optimizer()
    assert optimizer._manager is None

    optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")

    assert _managers() == [], "go() must shut down the Manager it created"
    assert optimizer._manager is None
    snapshot = dict(optimizer.cache_dict)
    assert snapshot, "the run results must survive go() as a snapshot"
    assert optimizer._manager is None, "reading the snapshot must not create a new Manager"
    assert (cta_workdir / "total_summary.csv").is_file()

    # the documented follow-up entry point still works on the snapshot
    optimizer.analyze(out_marker_file="strategies.json", out_summary_file="total_summary.csv")
    assert _managers() == []
    assert [child for child in multiprocessing.active_children() if child.is_alive()] == []


@pytest.mark.native
def test_direct_run_ga_optimizer_manager_is_released_by_close(cta_workdir):
    """run_ga_optimizer() is the low-level entry: the instance owns the Manager
    until close() is called (that ownership rule is what go() automates)."""
    _skip_without_data()
    assert _managers() == []
    optimizer = _tiny_optimizer()
    optimizer.run_ga_optimizer(TIME_RANGE)
    try:
        assert _managers(), "direct run_ga_optimizer() keeps the Manager alive until close()"
        assert dict(optimizer.cache_dict), "the shared cache must hold this run's records"
    finally:
        optimizer.close()
    assert _managers() == [], "close() must release the instance-owned Manager"


def test_external_cache_dict_is_not_closed(cta_workdir):
    """A cache dict supplied by the caller is not owned, so close() must not shut it down."""
    context = ga_module._spawn_context()
    manager = context.Manager()
    external = manager.dict({"probe": 1})
    optimizer = WtCtaGAOptimizer(worker_num=1)
    try:
        optimizer.cache_dict = external
        optimizer.close()
        assert manager._process.is_alive(), "close() must not shut down a caller-owned Manager"
        assert dict(optimizer.cache_dict) == {"probe": 1}
    finally:
        manager.shutdown()


@pytest.mark.native
def test_failed_run_can_be_followed_by_a_successful_run(cta_workdir):
    """A worker failure must not poison the optimizer for a later run."""
    _skip_without_data()
    optimizer = WtCtaGAOptimizer(worker_num=2, population_size=2, ngen_size=1)
    try:
        optimizer.set_strategy(helpers.ExplodingCtaStrategy, "rev_")
        optimizer.set_optimizing_target("逐笔胜率%")
        optimizer.add_listed_param("k1", [0.1, 0.2])
        optimizer.add_fixed_param("code", helpers.CTA_CODE)
        optimizer.config_backtest_env(str(helpers.COMMON_DEPS), "configbt.yaml", "csv", str(helpers.STORAGE_DIR))
        optimizer.config_backtest_time(201909100930, 201909201500)
        with pytest.raises(ValueError, match="exploding strategy"):
            optimizer.run_ga_optimizer(TIME_RANGE)

        optimizer.set_strategy(helpers.MiniCtaStrategy, "rev_")
        optimizer.add_mutable_param("k2", 0.1, 0.3, 0.1)
        optimizer.run_ga_optimizer(TIME_RANGE)
        records = dict(optimizer.cache_dict)
        assert records, "the second run must evaluate individuals after the first one failed"
    finally:
        optimizer.close()

    assert _managers() == []
    assert [child for child in multiprocessing.active_children() if child.is_alive()] == []


@pytest.mark.native
def test_rebuilt_cache_is_reclaimed_by_the_next_go_and_by_close(cta_workdir):
    """Repeated snapshot -> proxy conversion must not accumulate Managers."""
    _skip_without_data()
    optimizer = _tiny_optimizer()
    try:
        optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")
        assert optimizer._manager is None and _managers() == []

        optimizer.run_ga_optimizer(TIME_RANGE)
        rebuilt = optimizer._manager
        assert rebuilt is not None and _managers() == [rebuilt._process], "one rebuilt Manager, no leak"

        # a second go() must reclaim the rebuilt Manager before starting over
        optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")
        assert not rebuilt._process.is_alive(), "go() must shut down the proxy it rebuilt earlier"
        assert optimizer._manager is None and _managers() == []
        assert (cta_workdir / "total_summary.csv").is_file()
    finally:
        optimizer.close()
        optimizer.close()  # idempotent
    assert _managers() == []


@pytest.mark.native
def test_external_manager_dict_ownership_survives_go(cta_workdir):
    """A caller-owned Manager dict stays the cache, and go() does not close it."""
    _skip_without_data()
    context = ga_module._spawn_context()
    manager = context.Manager()
    external = manager.dict()
    optimizer = _tiny_optimizer()
    try:
        optimizer.cache_dict = external
        assert optimizer._cache_owned is False and optimizer._external_cache is True

        optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")

        assert manager._process.is_alive(), "go() must not shut down a caller-owned Manager"
        assert optimizer.cache_dict is external, "go() must not replace the caller's cache"
        assert optimizer._cache_owned is False
        assert dict(external), "the workers must have written their results into the caller's proxy"
        assert (cta_workdir / "total_summary.csv").is_file()
    finally:
        optimizer.close()
        assert manager._process.is_alive(), "close() must not touch a caller-owned Manager"
        manager.shutdown()


def test_external_plain_dict_is_marked_live_but_not_shareable(cta_workdir):
    """Known limitation: a plain dict handed to cache_dict is not converted."""
    optimizer = WtCtaGAOptimizer(worker_num=1)
    plain = {}
    optimizer.cache_dict = plain
    try:
        assert optimizer._shared_cache() is plain, (
            "a caller-supplied plain dict is treated as live; spawn workers would get a copy, "
            "so direct run_ga_optimizer() writes into it are lost (go() fails loudly with IndexError)"
        )
        assert optimizer._cache_live is True and optimizer._cache_owned is False
    finally:
        optimizer.close()
    assert _managers() == []


def test_strategy_name_ignores_fixed_params(monkeypatch, cta_workdir):
    """The strategy name (the cache key) is built from mutable params only.

    evaluate_params composes strName from tmp_params *before* fixed_params are
    merged in, so changing a fixed param cannot produce a new name.  That is why
    a "second run must add a new cache record" assertion cannot rely on
    add_fixed_param: the production suite does exactly that and is therefore
    flaky, not because the shared cache is broken.
    """

    class Boom(Exception):
        pass

    def fake_engine(eType=None, logCfg=None, isFile=False):
        raise Boom(logCfg)

    monkeypatch.setattr(ga_module, "WtBtEngine", fake_engine)

    base = {
        "deps_dir": "d", "cfgfile": "c.yaml", "storage_type": "csv", "storage_path": "p",
        "storage": None, "start_time": 201909100930, "end_time": 201909201500,
        "capital": 1, "rf": 0, "period": 240, "strategy_type": helpers.MiniCtaStrategy,
        "cpp_stra_module": None, "cpp_stra_type": None, "name_prefix": "rev_",
        "optimizing_target": "逐笔胜率%", "optimizing_target_func": None, "cache_dict": None,
    }
    params = [("k1", 0.1), ("k2", 0.2)]
    rendered = []
    for tag in (1, 2):
        context = dict(base, fixed_params={"tag": tag})
        with pytest.raises(Boom) as info:
            ga_module.evaluate_params(context, params)
        rendered.append(str(info.value))

    assert rendered[0] == rendered[1], (
        "different fixed params produced different names; if this ever changes, the "
        "production after-go test can rely on add_fixed_param again"
    )
    assert "rev_k1_0.1_k2_0.2_201909100930_201909201500" in rendered[0]
    assert "tag" not in rendered[0]


def test_go_without_cached_results_raises_a_bare_index_error(monkeypatch, cta_workdir):
    """Still an unhelpful 'list index out of range' when nothing was cached."""
    optimizer = WtCtaGAOptimizer(worker_num=1)
    optimizer.set_strategy(helpers.MiniCtaStrategy, "rev_")
    optimizer.add_listed_param("k1", [0.1, 0.2])
    optimizer.config_backtest_time(201909100930, 201909201500)
    monkeypatch.setattr(WtCtaGAOptimizer, "run_ga_optimizer", lambda self, *args, **kwargs: None)
    try:
        with pytest.raises(IndexError):
            optimizer.go(out_marker_file="strategies.json")
    finally:
        optimizer.close()
    assert _managers() == []


@pytest.mark.native
def test_run_ga_optimizer_after_go_keeps_writing_the_shared_cache(cta_workdir):
    """SA5 round 3: the write path rebuilds a shareable proxy from the snapshot.

    go() leaves a plain-dict snapshot (so reads never need a Manager).  A later
    run_ga_optimizer() must rebuild a Manager-backed proxy from that snapshot and
    seed it, otherwise the spawn workers' cache writes would be lost silently.
    """
    _skip_without_data()
    optimizer = WtCtaGAOptimizer(worker_num=1, population_size=4, ngen_size=1)
    optimizer.set_strategy(helpers.MiniCtaStrategy, "rev_")
    optimizer.set_optimizing_target("逐笔胜率%")
    optimizer.add_mutable_param("k1", 0.1, 0.3, 0.1)
    optimizer.add_mutable_param("k2", 0.1, 0.3, 0.1)
    optimizer.add_fixed_param("code", helpers.CTA_CODE)
    optimizer.config_backtest_env(str(helpers.COMMON_DEPS), "configbt.yaml", "csv", str(helpers.STORAGE_DIR))
    optimizer.config_backtest_time(201909100930, 201909201500)
    try:
        optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")
        after_go = len(dict(optimizer.cache_dict))
        # move the mutable grid off the first run's values: mutable params are part of
        # the generated strategy name, so every second-run record is guaranteed new
        optimizer.add_mutable_param("k1", 0.9, 1.0, 0.1)
        optimizer.add_mutable_param("k2", 0.9, 1.0, 0.1)
        optimizer.run_ga_optimizer(TIME_RANGE)
        after_run = len(dict(optimizer.cache_dict))
        assert after_run > after_go, (
            "run_ga_optimizer() after go() wrote into a plain snapshot dict, "
            "so the shared cache no longer records new individuals"
        )
        assert optimizer._manager is not None, "the write path must rebuild a Manager-backed proxy"
        assert optimizer._cache_live is True
        assert len(_managers()) == 1
    finally:
        optimizer.close()


@pytest.mark.native
def test_go_emits_no_pandas_inplace_deprecation(cta_workdir):
    """pandas 3.1 removed nothing yet, but it does warn about inplace= (PDEP-8).

    The SA5 contract: go() must not trigger that warning at all, and this env
    must be one where the warning is actually available.
    """
    _skip_without_data()
    assert hasattr(pd.errors, "Pandas4Warning"), "pandas must expose the PDEP-8 warning class here"

    optimizer = _tiny_optimizer()
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")
    finally:
        optimizer.close()

    inplace = [str(item.message) for item in caught if "inplace" in str(item.message)]
    assert inplace == [], inplace
    module_warnings = [item for item in caught if str(getattr(item, "filename", "")).endswith("WtCtaGAOptimizer.py")]
    assert module_warnings == [], [str(item.message) for item in module_warnings]
