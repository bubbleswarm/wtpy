# -*- coding: utf-8 -*-
"""Independent verification of the real ET_HFT tick replay (round 2 / SA5).

The bt replayer reads bin-mode ticks from <storage>/his/ticks/<EXCH>/<date>/<code>.dsb.
This module rebuilds that layout itself (from demos/storage/bin/ticks) instead of
reusing the reviewed suite's helper, runs the production worker in a fresh spawn
child, and checks the tick count, the fills, the CSV files and the metric identity.
"""

import importlib
import multiprocessing
import os
import pathlib

import pytest

import review_helpers as helpers

hft_module = importlib.import_module("wtpy.apps.WtHftOptimizer")

pytestmark = [pytest.mark.timeout(900), pytest.mark.native]

CLOSES_COLUMNS = [
    "code", "direct", "opentime", "openprice", "closetime", "closeprice", "qty",
    "profit", "maxprofit", "maxloss", "totalprofit", "entertag", "exittag",
]

#: observed on the shipped 20210104-06 IF tick dumps; a drift means the replay changed
EXPECTED_TICKS = 84339


def _live_children():
    return [
        child
        for child in multiprocessing.active_children()
        if child.is_alive() and not child.name.startswith("SyncManager")
    ]


def _run(storage, name):
    payload = helpers.hft_real_tick_payload(storage, name)
    return hft_module._run_in_subprocess(helpers.run_real_tick_task, payload)


def _analyze(work, name):
    return hft_module.analyze_result(
        name,
        (helpers.HFT_START, helpers.HFT_END),
        {"name": name, "code": helpers.CTA_CODE},
        output_root=str(pathlib.Path(work) / "outputs_bt"),
    )


def _assert_outputs(work, name):
    folder = pathlib.Path(work) / "outputs_bt" / name
    closes = folder / "closes.csv"
    funds = folder / "funds.csv"
    assert closes.is_file() and funds.is_file() and (folder / "summary.json").is_file()

    lines = closes.read_text(encoding="gbk").splitlines()
    assert lines[0].split(",") == CLOSES_COLUMNS, lines[0]
    assert len(lines) == 2, "one round trip must produce exactly one closed trade: %r" % (lines,)
    cells = lines[1].split(",")
    opened = hft_module._parse_trade_time(cells[2])
    closed = hft_module._parse_trade_time(cells[4])
    assert closed > opened
    assert float(cells[6]) > 0
    assert float(cells[7]) != 0.0, "a real fill has a non-zero PnL"

    fund_lines = funds.read_text(encoding="utf-8").splitlines()
    assert fund_lines[0] == "date,closeprofit,positionprofit,dynbalance,fee"
    assert len(fund_lines) > 1
    return folder


def _assert_metrics(summary):
    trades = summary["总交易次数"]
    fee = summary["手续费"]
    net = summary["交易净盈亏"]

    assert isinstance(trades, int) and trades == 1
    assert fee > 0, "real fills must charge fees"
    assert net == pytest.approx(summary["毛盈利"] + summary["毛亏损"])
    account = summary["平均账户收益率"] * trades
    assert account == pytest.approx(net - fee, rel=1e-9, abs=1e-6), (
        "账户净盈亏必须与手续费列使用同一口径"
    )
    assert 0 <= summary["胜率"] <= 100
    assert summary["最大回撤"] > 0


def test_real_hft_tick_replay_fills_and_reports_consistent_metrics(hft_his_tick_workdir):
    if not helpers.native_real_tick_available():
        pytest.skip("demo tick dumps are not available")
    work, storage = hft_his_tick_workdir
    before = _live_children()

    report = _run(storage, "rev_tick_once")

    assert report["pid"] != os.getpid(), "the engine must run in a fresh spawn child"
    assert report["ticks"] == EXPECTED_TICKS, report["ticks"]
    assert len(report["trades"]) == 2, report["trades"]
    assert {trade["tag"] for trade in report["trades"]} == {"probe_in", "probe_out"}
    assert [trade["isBuy"] for trade in report["trades"]] == [True, False]
    assert _live_children() == before

    _assert_outputs(work, report["name"])
    _assert_metrics(_analyze(work, report["name"]))


def test_real_hft_tick_replay_is_repeatable(hft_his_tick_workdir):
    if not helpers.native_real_tick_available():
        pytest.skip("demo tick dumps are not available")
    work, storage = hft_his_tick_workdir
    before = _live_children()

    first = _run(storage, "rev_tick_a")
    second = _run(storage, "rev_tick_b")

    assert first["pid"] != second["pid"]
    assert first["ticks"] == second["ticks"] == EXPECTED_TICKS
    assert len(first["trades"]) == len(second["trades"]) == 2
    assert _live_children() == before

    _assert_outputs(work, first["name"])
    _assert_outputs(work, second["name"])

    summary_a = _analyze(work, first["name"])
    summary_b = _analyze(work, second["name"])
    _assert_metrics(summary_a)
    _assert_metrics(summary_b)
    assert summary_a["交易净盈亏"] == pytest.approx(summary_b["交易净盈亏"])
    assert summary_a["手续费"] == pytest.approx(summary_b["手续费"])
    assert summary_a["胜率"] == summary_b["胜率"]
