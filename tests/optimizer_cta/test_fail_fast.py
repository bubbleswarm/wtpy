"""Fail-fast: a crashing worker must terminate siblings instead of waiting."""

from __future__ import annotations

import datetime
import time

import pytest

import cta_opt_fixtures as fixtures
from wtpy.apps.WtCtaOptimizer import get_optimizer_mp_context


def test_wait_workers_terminates_busy_siblings_on_first_failure():
    mp_context = get_optimizer_mp_context()
    failing = mp_context.Process(target=fixtures.failing_child, args=(3,), name="Worker[fail]")
    busy = mp_context.Process(target=fixtures.long_running_child, args=(30.0,), name="Worker[busy]")
    failing.start()
    busy.start()

    optimizer = fixtures.make_optimizer()
    started = time.monotonic()
    try:
        # 双下划线包围的名字不会做名字改写，直接按原名调用
        failures = optimizer.__wait_workers__(
            [failing, busy], 2, datetime.datetime.now())
        elapsed = time.monotonic() - started
    finally:
        for process in (failing, busy):
            if process.is_alive():
                process.terminate()
            process.join()

    assert elapsed < 10.0, "fail-fast 必须在长任务（30s）结束之前返回"
    assert failures == [("Worker[fail]", 3)]
    assert not busy.is_alive(), "仍在运行的同组进程必须被终止"
    assert fixtures.wait_for_no_worker_children() == []


def test_real_go_fails_fast_and_kills_the_busy_worker(tmp_path, monkeypatch, native_cta_backtest):
    monkeypatch.chdir(tmp_path)
    optimizer = fixtures.make_optimizer(
        strategy_type=fixtures.StraFailFast, worker_num=2, k1_list=[0.3, 0.4])
    tasks = optimizer.__gen_tasks__("probe.json", "")
    assert [task["k1"] for task in tasks] == [0.3, 0.4], "第一个参数组负责失败，第二个负责占住原生引擎"

    started = time.monotonic()
    with pytest.raises(RuntimeError) as excinfo:
        optimizer.go()
    elapsed = time.monotonic() - started

    message = str(excinfo.value)
    assert "Worker[1]" in message
    assert "boom" in message
    assert elapsed < 15.0, "崩溃后必须立即终止仍在回测的worker，而不是等它跑完"
    assert fixtures.wait_for_no_worker_children() == []
    with pytest.raises(Exception):
        optimizer.counter.value
