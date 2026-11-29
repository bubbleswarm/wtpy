# -*- coding: utf-8 -*-
"""Real ET_HFT tick replay on the shipped 20210104-06 IF tick dumps.

The bt replayer reads bin-mode ticks from <storage>/his/ticks/<EXCH>/<date>/<code>.dsb,
while the demo data ships raw dumps under <storage>/bin/ticks, so each test rebuilds
that layout in a private temp storage root.  These are the only tests that let the
native HFT engine replay ticks, fill orders and produce real closes/funds files.

WtBtEngine is a process-wide singleton, so every run happens in a spawn child:
that is both the production path (WtHftOptimizer workers) and the only way to get a
fresh engine per test.
"""

import importlib
import json
import multiprocessing
import os
import pathlib

import pytest

import ga_hft_helpers as helpers

hft_module = importlib.import_module("wtpy.apps.WtHftOptimizer")

pytestmark = [pytest.mark.timeout(600), pytest.mark.native]


@pytest.fixture()
def tick_workdir(tmp_path, monkeypatch):
    if not helpers.native_hft_tick_available():
        pytest.skip("demo tick dumps are not available")
    work = pathlib.Path(tmp_path) / "tick_work"
    work.mkdir()
    storage = helpers.write_his_tick_storage(work)
    helpers.write_hft_tick_config(work, storage)
    monkeypatch.chdir(work)
    return work, storage


def _workers():
    return [
        child
        for child in multiprocessing.active_children()
        if child.is_alive() and not child.name.startswith("SyncManager")
    ]


def _run_tick_task(name, storage):
    payload = helpers.hft_task_payload(name=name, storage_path=storage)
    return hft_module._run_in_subprocess(helpers.execute_tick_payload_and_report, payload)


def _assert_trade_outputs(work, name, ticks):
    folder = work / "outputs_bt" / name
    closes = folder / "closes.csv"
    funds = folder / "funds.csv"
    summary_file = folder / "summary.json"
    assert closes.is_file() and funds.is_file() and summary_file.is_file()
    assert ticks > 1000, "the engine must replay the shipped ticks, not just open files"

    lines = closes.read_text(encoding="gbk").splitlines()
    assert lines[0].split(",") == helpers.CLOSES_COLUMNS, lines[0]
    assert len(lines) > 1, "the tick strategy must close at least one real trade"
    for row in lines[1:]:
        cells = row.split(",")
        opened = hft_module._parse_trade_time(cells[2])
        closed = hft_module._parse_trade_time(cells[4])
        assert closed > opened, row
        assert float(cells[6]) > 0

    fund_lines = funds.read_text(encoding="utf-8").splitlines()
    assert fund_lines[0] == "date,closeprofit,positionprofit,dynbalance,fee"
    assert len(fund_lines) > 1
    return folder


def _analyze(work, name):
    return hft_module.analyze_result(
        name,
        (helpers.HFT_START, helpers.HFT_END),
        {"name": name, "code": helpers.HFT_CODE},
        output_root=str(work / "outputs_bt"),
    )


def _assert_summary_metrics(summary):
    trades = summary["总交易次数"]
    total_fee = summary["手续费"]
    net = summary["交易净盈亏"]

    assert isinstance(trades, int) and trades >= 1
    assert total_fee > 0, "real fills must charge fees"
    assert net == pytest.approx(summary["毛盈利"] + summary["毛亏损"])

    # fee basis: the reported fee is exactly the fee used for the account profit
    account = summary["平均账户收益率"] * trades
    assert account == pytest.approx(net - total_fee, rel=1e-9, abs=1e-6)
    assert 0 <= summary["胜率"] <= 100
    assert summary["最大回撤"] > 0
    json.dumps(summary)


def test_real_hft_tick_replay_fills_orders_and_reports_metrics(tick_workdir):
    work, storage = tick_workdir
    before = _workers()

    report = _run_tick_task("hft_tick_replay", storage)

    assert report["name"] == "hft_tick_replay"
    assert report["pid"] != os.getpid(), "the engine must run in a fresh spawn child"
    assert report["ticks"] > 1000
    assert len(report["trades"]) >= 2, report["trades"]  # one entry fill and one exit fill
    assert {trade["tag"] for trade in report["trades"]} == {"tick_in", "tick_out"}
    assert _workers() == before

    _assert_trade_outputs(work, report["name"], report["ticks"])
    _assert_summary_metrics(_analyze(work, report["name"]))


def test_real_hft_tick_replay_is_repeatable_in_fresh_children(tick_workdir):
    work, storage = tick_workdir
    before = _workers()

    first = _run_tick_task("hft_tick_repeat_a", storage)
    second = _run_tick_task("hft_tick_repeat_b", storage)

    assert first["pid"] != second["pid"]
    for report in (first, second):
        assert report["ticks"] > 1000
        assert len(report["trades"]) >= 2
        _assert_trade_outputs(work, report["name"], report["ticks"])
    assert _workers() == before

    summary_a = _analyze(work, first["name"])
    summary_b = _analyze(work, second["name"])
    assert summary_a["总交易次数"] == summary_b["总交易次数"] >= 1
    assert summary_a["交易净盈亏"] == pytest.approx(summary_b["交易净盈亏"])
