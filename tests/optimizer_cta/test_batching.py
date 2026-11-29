"""Sharding must never create empty workers and must not drop or duplicate groups."""

from __future__ import annotations

import importlib
import json

import pytest

import cta_opt_fixtures as fixtures
from wtpy.apps.WtCtaOptimizer import build_worker_batches, get_optimizer_mp_context


@pytest.mark.parametrize(
    "total_size,worker_num,expected",
    [
        (2, 8, [1, 1]),
        (1, 8, [1]),
        (8, 8, [1] * 8),
        (10, 3, [4, 3, 3]),
        (3, 2, [2, 1]),
        (5, 5, [1] * 5),
        (0, 4, []),
    ],
)
def test_batches_are_non_empty_and_balanced(total_size, worker_num, expected):
    batches = build_worker_batches(total_size, worker_num)

    assert batches == expected
    assert sum(batches) == total_size
    assert all(count > 0 for count in batches), "不能产生空任务的工作进程"
    assert len(batches) == min(worker_num, total_size)


@pytest.mark.parametrize("worker_num", [0, -1])
def test_batches_reject_non_positive_worker_num(worker_num):
    with pytest.raises(ValueError, match="worker_num"):
        build_worker_batches(5, worker_num)


@pytest.mark.parametrize("worker_num", [0, -1])
def test_go_rejects_non_positive_worker_num_before_side_effects(tmp_path, monkeypatch, worker_num):
    monkeypatch.chdir(tmp_path)
    optimizer = fixtures.make_optimizer(worker_num=worker_num)

    with pytest.raises(ValueError, match="worker_num"):
        optimizer.go()

    assert not (tmp_path / "strategies.json").exists(), "校验必须先于落盘和建进程"
    assert fixtures.wait_for_no_worker_children() == []


def test_go_only_spawns_workers_that_have_parameter_groups(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    module = importlib.import_module("wtpy.apps.WtCtaOptimizer")
    mp_context = get_optimizer_mp_context()
    manager = mp_context.Manager()
    records = manager.list()
    real_build = module.build_task_group_payload

    def build(env_params, gpName, params, counter, **kwargs):
        payload = real_build(env_params, gpName, params, counter, **kwargs)
        payload["records"] = records
        return payload

    try:
        monkeypatch.setattr(module, "build_task_group_payload", build)
        monkeypatch.setattr(module, "run_task_group", fixtures.recording_task_group)

        optimizer = fixtures.make_optimizer(worker_num=8)
        optimizer.go()
        seen = list(records)
    finally:
        monkeypatch.undo()
        manager.shutdown()

    assert len(seen) == 2, "8个worker配2组参数只应启动2个工作进程"
    assert sorted(len(item["names"]) for item in seen) == [1, 1]
    assigned = sorted(name for item in seen for name in item["names"])
    assert len(assigned) == len(set(assigned)) == 2
    marker = json.loads((tmp_path / "strategies.json").read_text(encoding="utf-8"))
    assert assigned == sorted(marker)


def test_uneven_groups_are_covered_exactly_once(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    module = importlib.import_module("wtpy.apps.WtCtaOptimizer")
    mp_context = get_optimizer_mp_context()
    manager = mp_context.Manager()
    records = manager.list()
    real_build = module.build_task_group_payload

    def build(env_params, gpName, params, counter, **kwargs):
        payload = real_build(env_params, gpName, params, counter, **kwargs)
        payload["records"] = records
        return payload

    try:
        monkeypatch.setattr(module, "build_task_group_payload", build)
        monkeypatch.setattr(module, "run_task_group", fixtures.recording_task_group)

        optimizer = fixtures.make_optimizer(worker_num=2, k1_list=[0.30, 0.33, 0.36, 0.39, 0.42])
        optimizer.go()
        seen = list(records)
    finally:
        monkeypatch.undo()
        manager.shutdown()

    assigned = sorted(name for item in seen for name in item["names"])
    assert len(assigned) == len(set(assigned)) == 5, "参数组不丢不重"
    assert sorted(len(item["names"]) for item in seen) == [2, 3]
