"""Offline checks on the payload handed to spawn workers.

No backtest is started here: the tests only assert that the payload is a plain
pickle-safe mapping, that the strategy class is replaced by an importable
module reference, and that unimportable strategies fail before any worker is
created.
"""

from __future__ import annotations

import ctypes
import pickle

import pytest

import cta_opt_fixtures as fixtures
from wtpy.apps.WtCtaOptimizer import (
    build_strategy_reference,
    build_task_group_payload,
    get_optimizer_mp_context,
    load_strategy,
)


def _walk(value):
    """Yield every leaf value nested in dicts/lists/tuples."""
    if isinstance(value, dict):
        for item in value.values():
            yield from _walk(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk(item)
    else:
        yield value


def test_payload_is_pickle_roundtrippable_and_native_only(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    optimizer = fixtures.make_optimizer()
    tasks = optimizer.__gen_tasks__("strategies.json", "")

    payload = build_task_group_payload(
        optimizer.env_params,
        "Worker[1]",
        tasks,
        counter=0,
        capital=5000000,
        rf=0.02,
        period=240,
        strategy_type=optimizer.strategy_type,
        errors=None,
    )

    restored = pickle.loads(pickle.dumps(payload))

    assert restored["strategy_ref"] == {"module": "DualThrust", "qualname": "StraDualThrust"}
    assert restored["group_name"] == "Worker[1]"
    assert restored["capital"] == 5000000
    assert restored["rf"] == 0.02
    assert restored["period"] == 240
    assert restored["params"] == tasks
    # 参数组和回测配置都是拷贝，子进程里 pop 参数不会污染父进程
    assert restored["params"][0] is not tasks[0]
    assert restored["env_params"]["deps_files"] is not optimizer.env_params["deps_files"]

    optimizer_type = type(optimizer)
    for leaf in _walk(restored):
        assert not isinstance(leaf, optimizer_type)
        assert not isinstance(leaf, type), "payload 中不允许出现策略类对象"
        assert getattr(leaf, "__self__", None) is None


def test_unimportable_strategy_is_rejected_before_workers_start(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    class LocalStrategy:
        pass

    with pytest.raises(ValueError, match="可导入"):
        build_strategy_reference(LocalStrategy)

    with pytest.raises(ValueError, match="可导入"):
        build_task_group_payload({}, "Worker[1]", [], counter=0, strategy_type=LocalStrategy)


def test_module_level_strategy_reference_round_trips():
    reference = build_strategy_reference(fixtures.load_demo_strategy())

    assert reference == {"module": "DualThrust", "qualname": "StraDualThrust"}
    assert load_strategy(reference) is fixtures.load_demo_strategy()


def test_manager_proxies_survive_pickle_roundtrip():
    mp_context = get_optimizer_mp_context()
    manager = mp_context.Manager()
    counter = manager.Value(ctypes.c_int, 0)
    errors = manager.list()
    try:
        payload = build_task_group_payload(
            {"iscfgfile": False, "deps_files": {"commfile": None}},
            "Worker[1]",
            [{"name": "SA4_group"}],
            counter,
            strategy_type=None,
            errors=errors,
        )
        assert payload["strategy_ref"] is None

        restored = pickle.loads(pickle.dumps(payload))
        restored["counter"].value += 1
        assert counter.value == 1
        restored["errors"].append("worker boom")
        assert list(errors) == ["worker boom"]
    finally:
        manager.shutdown()

    # Manager 关闭以后，父进程持有的代理必须不可再用，说明资源确实被回收
    with pytest.raises(Exception):
        counter.value
