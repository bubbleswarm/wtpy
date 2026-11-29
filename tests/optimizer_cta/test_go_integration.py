"""End-to-end offline runs of the optimizer against the bundled demo CTA data.

The tests need the native backtest library; on hosts where it cannot be loaded
they are skipped with an explicit reason through the native_cta_backtest
fixture instead of being silently ignored.
"""

from __future__ import annotations

import json

import pytest

import cta_opt_fixtures as fixtures


def test_go_runs_minimal_real_cta_optimization(tmp_path, monkeypatch, native_cta_backtest):
    monkeypatch.chdir(tmp_path)
    notifier = fixtures.RecordingNotifier()
    optimizer = fixtures.make_optimizer(worker_num=1, notifier=notifier)

    optimizer.go()

    summary_path = tmp_path / "total_summary.csv"
    assert summary_path.exists()
    rows = fixtures.read_summary_rows(summary_path)
    assert len(rows) == 2
    assert {row["k1"] for row in rows} == {"0.3", "0.4"}
    assert all(row["name"].startswith("SA4_") for row in rows)
    assert all(int(row["总交易次数"]) >= 0 for row in rows)

    marker = tmp_path / "strategies.json"
    assert marker.exists()
    strategies = json.loads(marker.read_text(encoding="utf-8"))
    assert len(strategies) == 2

    outputs = tmp_path / "outputs_bt"
    assert outputs.is_dir()
    for name in strategies:
        strategy_dir = outputs / name
        assert (strategy_dir / "summary.json").exists()
        assert (strategy_dir / "funds.csv").exists()

    assert notifier.started == 2
    assert notifier.stopped is not None
    assert notifier.states, "notifier.on_state 至少应该被调用一次"
    assert fixtures.wait_for_no_worker_children() == []
    with pytest.raises(Exception):
        optimizer.counter.value


def test_go_with_demo_style_yaml_config(tmp_path, monkeypatch, native_cta_backtest):
    # 走 demos/cta_optimizer 一样的 iscfgfile=True + logcfg_tpl.yaml 路径
    monkeypatch.chdir(tmp_path)
    fixtures.write_demo_config_files(tmp_path)
    optimizer = fixtures.make_optimizer(worker_num=1, single_group=True, iscfgfile=True)

    optimizer.go()

    rows = fixtures.read_summary_rows(tmp_path / "total_summary.csv")
    assert len(rows) == 1
    logs = list((tmp_path / "BtLogs").glob("Runner_*.log"))
    assert logs, "logcfg_tpl.yaml 中的 $NAME$ 应该被替换并生成日志文件"
    assert fixtures.wait_for_no_worker_children() == []


def test_go_more_workers_than_groups(tmp_path, monkeypatch, native_cta_backtest):
    # 生产环境（demos/cta_optimizer）常用 worker_num=8，参数组可能比工作进程少
    monkeypatch.chdir(tmp_path)
    notifier = fixtures.RecordingNotifier()
    optimizer = fixtures.make_optimizer(worker_num=8, notifier=notifier)

    optimizer.go()

    rows = fixtures.read_summary_rows(tmp_path / "total_summary.csv")
    assert len(rows) == 2
    assert fixtures.wait_for_no_worker_children() == []


def test_go_repeated_runs_are_independent(tmp_path, monkeypatch, native_cta_backtest):
    monkeypatch.chdir(tmp_path)
    runs = []

    for label in ("first", "second"):
        optimizer = fixtures.make_optimizer(worker_num=1, single_group=True)
        optimizer.go(
            out_marker_file=f"strategies_{label}.json",
            out_summary_file=f"summary_{label}.csv",
        )
        rows = fixtures.read_summary_rows(tmp_path / f"summary_{label}.csv")
        assert fixtures.wait_for_no_worker_children() == []
        with pytest.raises(Exception):
            optimizer.counter.value
        runs.append(rows)

    assert len(runs[0]) == 1
    assert len(runs[1]) == 1
    # 同样的输入必须得到同样的优化结果，并且两次运行互不影响
    assert runs[0][0]["name"] == runs[1][0]["name"]
    assert runs[0][0]["Sharpe"] == runs[1][0]["Sharpe"]
    assert runs[0][0]["总交易次数"] == runs[1][0]["总交易次数"]
    assert runs[0][0]["区间收益率%"] == runs[1][0]["区间收益率%"]
