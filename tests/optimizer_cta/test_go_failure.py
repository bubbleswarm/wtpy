"""Failure paths of WtCtaOptimizer.go: errors must reach the caller and clean up."""

from __future__ import annotations

import pytest

import cta_opt_fixtures as fixtures


def test_go_propagates_worker_exception(tmp_path, monkeypatch, native_cta_backtest):
    monkeypatch.chdir(tmp_path)
    optimizer = fixtures.make_optimizer(strategy_type=fixtures.StraBoom)

    with pytest.raises(RuntimeError) as excinfo:
        optimizer.go()

    message = str(excinfo.value)
    assert "参数优化任务执行失败" in message
    assert "Worker[1]" in message
    assert "boom" in message

    assert fixtures.wait_for_no_worker_children() == []
    # Manager 已经 shutdown，进度代理不能再被使用
    with pytest.raises(Exception):
        optimizer.counter.value


def test_go_propagates_notifier_exception_and_cleans_up(tmp_path, monkeypatch, native_cta_backtest):
    monkeypatch.chdir(tmp_path)
    notifier = fixtures.RecordingNotifier(fail_on_state=True)
    optimizer = fixtures.make_optimizer(notifier=notifier)

    with pytest.raises(RuntimeError, match="notifier boom"):
        optimizer.go()

    assert notifier.states, "notifier.on_state 至少应该被调用一次"
    assert fixtures.wait_for_no_worker_children() == []
    with pytest.raises(Exception):
        optimizer.counter.value
