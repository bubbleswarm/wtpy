# -*- coding: utf-8 -*-
"""Independent tests for the explicit GA process map (round 4 / SA5 Linux fix).

WtCtaGAOptimizer replaced Pool.map with _process_map: one child per evaluation,
bounded concurrency, input order preserved, child exceptions re-raised with the
child traceback as notes, and a child that dies without a message reported as an
explicit RuntimeError instead of hanging the parent.
"""

import importlib
import multiprocessing
import pathlib
import time
import traceback

import pytest

import review_helpers as helpers

ga_module = importlib.import_module("wtpy.apps.WtCtaGAOptimizer")

pytestmark = pytest.mark.timeout(300)


def _live_children():
    return [
        child
        for child in multiprocessing.active_children()
        if child.is_alive() and not child.name.startswith("SyncManager")
    ]


def test_results_keep_input_order_while_finishing_out_of_order():
    items = [{"value": "slow", "sleep": 0.40}, {"value": "fast", "sleep": 0.01},
             {"value": "middle", "sleep": 0.20}]
    before = _live_children()

    results = ga_module._process_map(ga_module._spawn_context(), helpers.echo_task, items, workers=3)

    assert [item["value"] for item in results] == ["slow", "fast", "middle"]
    assert _live_children() == before


def test_each_item_runs_in_its_own_process():
    items = [{"value": str(index)} for index in range(4)]
    results = ga_module._process_map(ga_module._spawn_context(), helpers.echo_task, items, workers=2)
    pids = [item["pid"] for item in results]
    assert len(set(pids)) == 4, "one evaluation per process, never a reused worker"
    assert multiprocessing.current_process().pid not in pids


def test_concurrency_is_bounded_by_workers(tmp_path):
    path = tmp_path / "timeline.txt"
    items = [{"path": str(path), "sleep": 0.35} for _ in range(4)]
    started = time.perf_counter()

    ga_module._process_map(ga_module._spawn_context(), helpers.timed_task, items, workers=2)
    elapsed = time.perf_counter() - started

    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        kind, stamp, _pid = line.split()
        events.append((float(stamp), 1 if kind == "start" else -1))
    events.sort()
    level = peak = 0
    for _stamp, delta in events:
        level += delta
        peak = max(peak, level)
    assert peak == 2, "two workers must actually run in parallel, and never more"
    assert len({line.split()[2] for line in path.read_text(encoding="utf-8").splitlines()}) == 4
    assert elapsed >= 0.6, "4 x 0.35s with 2 workers needs at least two waves"


def test_child_exception_is_reraised_with_notes_and_workers_reaped():
    items = [{"value": "boom", "fail": True}, {"value": "later", "sleep": 1.0}]
    before = _live_children()

    with pytest.raises(ValueError, match="map boom: boom") as info:
        ga_module._process_map(ga_module._spawn_context(), helpers.fail_on_item, items, workers=1)

    notes = "".join(getattr(info.value, "__notes__", []))
    assert "子进程 traceback" in notes
    assert "fail_on_item" in notes
    text = "".join(traceback.format_exception(type(info.value), info.value, info.value.__traceback__))
    assert "map boom" in text
    assert _live_children() == before, "the map must reap every child it started"


def test_child_dying_without_a_message_raises_instead_of_hanging():
    items = [{"code": 3}]
    before = _live_children()

    with pytest.raises(RuntimeError, match="exitcode=3") as info:
        ga_module._process_map(ga_module._spawn_context(), helpers.exit_task, items, workers=1)

    assert "遗传算法工作进程异常退出" in str(info.value)
    assert _live_children() == before


@pytest.mark.skipif("forkserver" not in multiprocessing.get_all_start_methods(),
                    reason="forkserver is not available on this platform")
def test_process_map_works_under_forkserver(monkeypatch):
    """The same explicit map must work when the context is forkserver (Python 3.14 Linux default)."""
    monkeypatch.setenv("WT_GA_START_METHOD", "forkserver")
    context = ga_module._spawn_context()
    assert context.get_start_method() == "forkserver"

    results = ga_module._process_map(context, helpers.echo_task,
                                     [{"value": "a"}, {"value": "b"}], workers=2)
    assert [item["value"] for item in results] == ["a", "b"]
    assert len({item["pid"] for item in results}) == 2


def test_unpicklable_child_exception_degrades_to_exitcode_error():
    """Known limitation: _map_child_entry has no error_text fallback.

    The child cannot send an unpicklable exception, so the parent only sees the
    exit code.  The HFT worker keeps a text fallback; the GA map does not.
    """
    before = _live_children()
    with pytest.raises(RuntimeError, match="exitcode=1") as info:
        ga_module._process_map(ga_module._spawn_context(), helpers.unpicklable_error_task,
                               [{"value": "x"}], workers=1)
    assert "遗传算法工作进程异常退出" in str(info.value)
    assert "unpicklable boom" not in str(info.value)
    assert _live_children() == before


def test_empty_input_and_worker_floor():
    context = ga_module._spawn_context()
    assert ga_module._process_map(context, helpers.echo_task, [], workers=4) == []

    results = ga_module._process_map(context, helpers.echo_task, [{"value": "a"}, {"value": "b"}], workers=0)
    assert [item["value"] for item in results] == ["a", "b"]
