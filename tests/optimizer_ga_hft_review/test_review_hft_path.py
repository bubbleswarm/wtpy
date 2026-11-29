# -*- coding: utf-8 -*-
"""Independent review tests for the WtHftOptimizer execution path.

The decisive question is which native engine each public entry point drives.
The reviewed suite calls WtHftOptimizer.go() a "HFT" run, but go() dispatches
the group worker, and the group worker builds EngineType.ET_CTA.  The only
ET_HFT worker is reachable through __execute_task__/__start_task__, neither of
which go()/analyze() use.
"""

import importlib
import inspect
import json
import pathlib

import pytest

import review_helpers as helpers
from wtpy import EngineType
from wtpy.apps.WtHftOptimizer import WtHftOptimizer

hft_module = importlib.import_module("wtpy.apps.WtHftOptimizer")

pytestmark = pytest.mark.timeout(300)

SINGLE_PARAMS = {"name": "rev_hft_single", "start_time": 202101040931, "end_time": 202101041500, "code": helpers.CTA_CODE}


def _payload(params=None, group=False):
    params = dict(SINGLE_PARAMS if params is None else params)
    env = {"deps_dir": str(helpers.COMMON_DEPS), "cfgfile": "configbt.yaml",
           "storage_type": "bin", "storage_path": str(helpers.STORAGE_DIR), "storage": None}
    if group:
        return {
            "env_params": env,
            "strategy_type": helpers.MiniCtaStrategy,
            "cpp_stra_module": None,
            "cpp_stra_type": None,
            "params": [params],
            "logcfg_template": helpers.LOGCFG_TEMPLATE,
            "logcfg_is_yaml": True,
        }
    return {
        "env_params": env,
        "strategy_type": helpers.MiniCtaStrategy,
        "cpp_stra_module": None,
        "cpp_stra_type": None,
        "params": params,
        "logcfg_template": helpers.LOGCFG_TEMPLATE,
        "logcfg_is_yaml": True,
    }


def _patch_engine(monkeypatch):
    analysed = []
    helpers.RecordedEngine.instances.clear()
    monkeypatch.setattr(hft_module, "WtBtEngine", helpers.RecordedEngine)
    monkeypatch.setattr(
        hft_module, "analyze_result",
        lambda name, time_range, params, output_root="./outputs_bt": analysed.append(name),
    )
    return analysed


def test_group_worker_drives_the_cta_engine(monkeypatch, cta_workdir):
    """go() -> group worker -> ET_CTA + set_cta_strategy (no HFT engine at all)."""
    _patch_engine(monkeypatch)
    names = hft_module.execute_task_group_payload(_payload(group=True))

    engine = helpers.RecordedEngine.instances[-1]
    assert engine.eType == EngineType.ET_CTA, "the HFT optimizer group path runs a CTA engine"
    call_kinds = [call[0] for call in engine.calls]
    assert "set_cta_strategy" in call_kinds
    assert "set_hft_strategy" not in call_kinds
    assert engine.released == 1, "the group worker must release the engine exactly once"
    assert names == ["rev_hft_single"]


def test_single_task_worker_drives_the_hft_engine(monkeypatch, cta_workdir):
    """Only the (unused) single-task worker uses EngineType.ET_HFT."""
    _patch_engine(monkeypatch)
    names = hft_module.execute_task_payload(_payload())

    engine = helpers.RecordedEngine.instances[-1]
    assert engine.eType == EngineType.ET_HFT
    call_kinds = [call[0] for call in engine.calls]
    assert "set_hft_strategy" in call_kinds
    assert "set_cta_strategy" not in call_kinds
    assert engine.released == 1
    assert names == "rev_hft_single"


def test_group_path_is_pinned_to_the_cta_engine():
    """SA5: the group path is deliberately a CTA fast path, and that is locked here.

    If someone flips the group worker to ET_HFT without adding real tick
    coverage, this assertion is the tripwire.
    """
    source = inspect.getsource(hft_module.execute_task_group_payload)
    assert "EngineType.ET_CTA" in source
    assert "EngineType.ET_HFT" not in source
    assert "set_cta_strategy" in source

    single = inspect.getsource(hft_module.execute_task_payload)
    assert "EngineType.ET_HFT" in single
    assert "EngineType.ET_CTA" not in single


def test_engine_is_released_when_the_strategy_constructor_fails(monkeypatch, cta_workdir):
    """The finally/release contract must hold on the abnormal path too."""
    _patch_engine(monkeypatch)

    class Boom(helpers.MiniCtaStrategy):
        def __init__(self, name, **kwargs):
            raise RuntimeError("ctor boom")

    payload = _payload(group=True)
    payload["strategy_type"] = Boom
    with pytest.raises(RuntimeError, match="ctor boom"):
        hft_module.execute_task_group_payload(payload)

    engine = helpers.RecordedEngine.instances[-1]
    assert engine.released == 1, "the engine must be released when the strategy cannot be built"


def test_go_never_reaches_the_hft_engine(monkeypatch, cta_workdir):
    """go() aggregates through the group worker only; the ET_HFT worker is dead code."""
    def fake_tasks(self, markerfile="strategies.json"):
        tasks = [{"name": "rev_go_a", "start_time": 201909100930, "end_time": 201909201500, "k1": 0.1},
                 {"name": "rev_go_b", "start_time": 201909100930, "end_time": 201909201500, "k1": 0.2}]
        with open(markerfile, "w", encoding="utf-8") as handle:
            json.dump({task["name"]: task for task in tasks}, handle)
        return tasks

    # both stand-ins are module level, so the spawn children can import them
    monkeypatch.setattr(hft_module, "execute_task_group_payload", helpers.group_worker_writing_outputs)
    monkeypatch.setattr(hft_module, "execute_task_payload", helpers.fail_fast_probe)
    monkeypatch.setattr(WtHftOptimizer, "__gen_tasks__", fake_tasks)

    optimizer = WtHftOptimizer(worker_num=2)
    optimizer.set_strategy(helpers.MiniCtaStrategy, "rev_")
    optimizer.go(out_marker_file="strategies.json", out_summary_file="total_summary.csv")

    summaries = sorted(pathlib.Path("outputs_bt").glob("*/summary.json"))
    assert len(summaries) == 2, "both groups must be executed by the group worker"
    csv_path = pathlib.Path("total_summary.csv")
    assert csv_path.is_file()
    header = csv_path.read_text(encoding="utf-8-sig").splitlines()[0]
    assert header.startswith(","), "HFT go() writes the DataFrame index as an unnamed column"
    assert header.split(",")[0] == "", "the unnamed index column differs from GA go(), which passes index=False"
    import pandas as pd

    assert pd.read_csv(csv_path).columns[0].startswith("Unnamed"), header
