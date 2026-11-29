"""Checks that the worker entry really runs in a spawn child process."""

from __future__ import annotations

import importlib
import inspect
import json
import os
import pickle
import subprocess
import sys
import textwrap
from pathlib import Path

import cta_opt_fixtures as fixtures
from wtpy.apps.WtCtaOptimizer import (
    build_strategy_reference,
    get_optimizer_mp_context,
    run_task_group,
    start_task_group,
)

MODULE_NAME = "wtpy.apps.WtCtaOptimizer"
# 默认必须用spawn；forkserver复测由 cta_forkserver_plugin.py + 该环境变量切换
EXPECTED_START_METHOD = os.environ.get("WT_CTA_START_METHOD", "spawn")


def _module():
    # wtpy.apps 用类名覆盖了同名模块属性，所以这里必须按模块名取模块对象
    return importlib.import_module(MODULE_NAME)


def test_worker_entry_is_picklable_module_level_function():
    module = _module()

    assert inspect.isfunction(run_task_group)
    assert run_task_group.__module__ == MODULE_NAME
    assert run_task_group.__code__.co_freevars == ()
    assert not hasattr(run_task_group, "__self__")
    assert pickle.loads(pickle.dumps(run_task_group)) is run_task_group

    assert module.WORKER_START_METHOD == EXPECTED_START_METHOD
    assert get_optimizer_mp_context().get_start_method() == EXPECTED_START_METHOD


def test_start_task_group_keeps_backward_compatible_parameters():
    # 老调用方可以直接传策略类；新调用方传 strategy_ref 由子进程自行导入
    parameters = list(inspect.signature(start_task_group).parameters)

    assert parameters[:3] == ["env_params", "gpName", "params"]
    assert parameters[-1] == "strategy_ref"
    assert "strategy_type" in parameters


def test_spawned_child_loads_strategy_from_reference():
    mp_context = get_optimizer_mp_context()
    queue = mp_context.Queue()
    reference = build_strategy_reference(fixtures.load_demo_strategy())

    process = mp_context.Process(
        target=fixtures.spawn_child_probe,
        args=(reference, queue),
        name="ProbeChild",
    )
    process.start()
    try:
        process.join(180)
        assert not process.is_alive(), "spawn 子进程没有在超时内结束"
        assert process.exitcode == 0, "spawn 子进程异常退出"
        result = queue.get(timeout=30)
    finally:
        if process.is_alive():
            process.terminate()
            process.join()
        queue.close()
        queue.join_thread()

    assert "error" not in result, result.get("error")
    assert result["pid"] != os.getpid()
    assert result["module"] == "DualThrust"
    assert result["qualname"] == "StraDualThrust"
    assert result["start_method"] == EXPECTED_START_METHOD


def test_import_does_not_touch_global_start_method():
    script = textwrap.dedent(
        """
        import importlib
        import json
        import multiprocessing
        import sys

        search_paths = json.loads(sys.argv[1])
        sys.path[:0] = [path for path in search_paths if path not in sys.path]
        before = multiprocessing.get_start_method(allow_none=True)
        module = importlib.import_module("wtpy.apps.WtCtaOptimizer")
        after = multiprocessing.get_start_method(allow_none=True)
        print(json.dumps({
            "before": before,
            "after": after,
            "context": module.get_optimizer_mp_context().get_start_method(),
        }))
        """
    )
    search_paths = json.dumps([str(fixtures.REPO_ROOT), str(fixtures.DEMO_STRATEGIES_DIR)])

    completed = subprocess.run(
        [sys.executable, "-c", script, search_paths],
        capture_output=True,
        text=True,
        timeout=300,
    )

    assert completed.returncode == 0, completed.stderr
    observed = json.loads(completed.stdout.strip().splitlines()[-1])
    assert observed["before"] == observed["after"]
    assert observed["context"] == "spawn"


def test_module_never_calls_set_start_method():
    import ast

    source = Path(_module().__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "set_start_method"
    ]

    # 只允许在注释里解释为什么不用它，不允许真的调用
    assert calls == []
