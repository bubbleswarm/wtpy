"""Independent checks that the spawn context really is threaded through.

Nothing here trusts the producer's own tests: the replacement worker entry is a
module-level function injected into the parent process image, so every
assertion below comes from what the spawned child actually observed about
itself.
"""

from __future__ import annotations

import ast
import inspect
import multiprocessing
import pickle
from pathlib import Path

import pytest

import review_support as support


def _run_with_recording(tmp_path, monkeypatch, worker_num=2, **review):
    log = tmp_path / "children.jsonl"
    support.install_stubs(monkeypatch, log, **review)
    optimizer = support.make_optimizer(worker_num=worker_num)
    optimizer.go(out_marker_file=str(tmp_path / "strategies.json"),
                 out_summary_file=str(tmp_path / "total_summary.csv"))
    return support.read_json_lines(log)


def test_context_is_spawn_for_manager_and_process(tmp_path, monkeypatch):
    module = support.optimizer_module()
    real_factory = module.get_optimizer_mp_context
    seen = []

    def factory():
        context = real_factory()
        seen.append(
            {
                "start_method": context.get_start_method(),
                "process_cls": context.Process.__name__,
                "process_module": context.Process.__module__,
                "manager_present": callable(getattr(context, "Manager", None)),
            }
        )
        return context

    monkeypatch.setattr(module, "get_optimizer_mp_context", factory)
    records = _run_with_recording(tmp_path, monkeypatch)

    assert len(seen) == 1, "go() must obtain exactly one explicit context"
    assert seen[0]["start_method"] == "spawn"
    assert seen[0]["process_cls"] == "SpawnProcess"
    assert seen[0]["manager_present"] is True

    assert len(records) == 2
    parent = multiprocessing.current_process().pid
    for record in records:
        assert record["start_method"] == "spawn"
        assert record["pid"] != parent
        assert record["counter_is_proxy"] != "int", "counter must arrive as a manager proxy"
    assert len({record["pid"] for record in records}) == len(records), "each group needs its own process"


def test_source_has_no_global_process_or_manager_constructor():
    module = support.optimizer_module()
    source = Path(module.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr not in {"Process", "Manager", "Pool"}:
            continue
        owner = node.func.value
        name = getattr(owner, "id", None) or getattr(owner, "attr", None)
        if name in {"multiprocessing", "mp", "multiprocessing.context"}:
            offenders.append((node.func.attr, node.lineno))
    assert offenders == [], "module-level multiprocessing constructors would ignore the spawn context"

    assign_targets = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "set_start_method"
    ]
    assert assign_targets == [], "the optimizer must not mutate the global start method"


def test_payload_is_pickle_safe_and_holds_no_parent_objects(tmp_path):
    import ctypes

    module = support.optimizer_module()
    context = module.get_optimizer_mp_context()
    manager = context.Manager()
    try:
        counter = manager.Value(ctypes.c_int, 0)
        errors = manager.list()
        optimizer = support.make_optimizer()
        tasks = optimizer.__gen_tasks__(str(tmp_path / "marker.json"))
        payload = module.build_task_group_payload(
            optimizer.env_params,
            "Worker[1]",
            tasks,
            counter,
            strategy_type=support.load_demo_strategy(),
            errors=errors,
        )
        restored = pickle.loads(pickle.dumps(payload))
    finally:
        manager.shutdown()

    assert restored["strategy_ref"] == {"module": "DualThrust", "qualname": "StraDualThrust"}
    assert restored["strategy_type"] if "strategy_type" in restored else True

    allowed = (str, int, float, bool, type(None), dict, list, tuple)
    problems = []

    def walk(value, path):
        if isinstance(value, multiprocessing.managers.BaseProxy):
            return
        if isinstance(value, allowed):
            if isinstance(value, dict):
                for key, item in value.items():
                    walk(item, path + "." + str(key))
            elif isinstance(value, (list, tuple)):
                for index, item in enumerate(value):
                    walk(item, path + "[" + str(index) + "]")
            return
        problems.append((path, type(value).__module__ + "." + type(value).__qualname__))

    walk(restored, "payload")
    assert problems == [], "payload carries non-primitive objects the child cannot reconstruct"
    assert "strategy_type" not in restored, "the strategy class must not travel in the payload"
    assert all(not hasattr(value, "__self__") for value in restored.values())


def test_child_imports_strategy_by_reference(tmp_path, monkeypatch):
    records = _run_with_recording(tmp_path, monkeypatch)
    for record in records:
        assert record["strategy_ref"] == {"module": "DualThrust", "qualname": "StraDualThrust"}
        assert record.get("loaded_strategy") == "StraDualThrust"
        assert "load_error" not in record, record.get("load_error")


def test_public_call_signatures_stay_backward_compatible():
    module = support.optimizer_module()
    parameters = list(inspect.signature(module.start_task_group).parameters)
    assert parameters[:3] == ["env_params", "gpName", "params"]
    assert "strategy_type" in parameters
    assert parameters[-1] == "strategy_ref"

    legacy = ["env", "Worker[1]", [], 5000000, 0, 240, support.load_demo_strategy()]
    inspect.signature(module.start_task_group).bind(*legacy)
    inspect.signature(module.start_task_group).bind(*legacy, None, None, None, None)

    for name in ("go", "config_backtest_env", "config_backtest_time", "set_strategy"):
        assert hasattr(module.WtCtaOptimizer, name)
