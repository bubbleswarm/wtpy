# -*- coding: utf-8 -*-
"""Performance-metric regressions for WtHftOptimizer.analyze_result.

The analyzer used to call the removed numpy 2 alias np.float (AttributeError)
and could not read both the HFT (YYYYMMDDHHMMSSffffff) and the CTA
(YYYYMMDDHHMM) trade timestamps.  These tests pin the full metric block on
synthetic closes.csv / funds.csv files so the numbers cannot drift silently.
"""

import importlib
import json
import pathlib

import pytest

import ga_hft_helpers as helpers

from wtpy.apps.WtHftOptimizer import analyze_result

pytestmark = pytest.mark.timeout(120)

EXPECTED = {
    "总交易次数": 4,
    "盈利次数": 2,
    "亏损次数": 2,
    "毛盈利": 300.0,
    "毛亏损": -150.0,
    "交易净盈亏": 150.0,
    "手续费": 22.0,
    "胜率": 50.0,
    "单次平均盈亏": 37.5,
    "单次盈利均值": 150.0,
    "单次亏损均值": -75.0,
    "单次盈亏均值比": 2.0,
    "最大连续盈利次数": 2,
    "最大连续亏损次数": 2,
    "平均盈利周期(s)": 150.0,
    "平均亏损周期(s)": 180.0,
    # 手续费口径统一为全部funds行合计(10+12=22)：账户净盈亏=150-22=128，128/4=32.0
    "平均账户收益率": 32.0,
    "年均收入": 1830.0,
    "波动率": 55.227,
    "夏普": 33.136,
    "最大回撤": 50000.1,
    "最大回撤发生时间": "20240103",
    "卡玛": 0.037,
}

TIME_RANGE = (202401010900, 202401041500)


def _analyze(tmp_path, trade_rows, fund_rows=None):
    folder = helpers.write_synthetic_trade_outputs(tmp_path, "hft_perf", trade_rows, fund_rows)
    params = {"name": "hft_perf", "k1": 0.2}
    summary = analyze_result(
        "hft_perf", TIME_RANGE, params, output_root=str(tmp_path)
    )
    return folder, summary


def _assert_expected(summary):
    for key, expected in EXPECTED.items():
        actual = summary[key]
        if isinstance(expected, float):
            assert actual == pytest.approx(expected, abs=1e-9), key
        else:
            assert actual == expected, key
    assert summary["name"] == "hft_perf"
    assert summary["k1"] == 0.2
    assert summary["开始时间"] == TIME_RANGE[0]
    assert summary["结束时间"] == TIME_RANGE[1]

    # 手续费列与账户净盈亏必须使用同一个手续费口径
    net = summary["交易净盈亏"]
    total_fee = summary["手续费"]
    assert net == pytest.approx(summary["毛盈利"] + summary["毛亏损"])
    assert summary["平均账户收益率"] * summary["总交易次数"] == pytest.approx(net - total_fee)


def test_analyze_result_metrics_hft_timestamps(tmp_path):
    folder, summary = _analyze(tmp_path, helpers.HFT_TRADE_ROWS)
    _assert_expected(summary)

    written = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    assert written["夏普"] == pytest.approx(33.136, abs=1e-9)
    assert json.dumps(summary)


def test_analyze_result_accepts_cta_timestamps(tmp_path):
    folder, summary = _analyze(tmp_path, helpers.CTA_TRADE_ROWS)
    _assert_expected(summary)
    assert (folder / "summary.json").is_file()


def test_analyze_result_without_trades(tmp_path):
    folder, summary = _analyze(tmp_path, [])
    assert summary["总交易次数"] == 0
    assert summary["胜率"] == 0
    assert summary["单次平均盈亏"] == 0
    assert summary["平均账户收益率"] == 0
    assert summary["平均盈利周期(s)"] == "N/A"
    assert summary["平均亏损周期(s)"] == "N/A"
    assert summary["年均收入"] == pytest.approx(1830.0, abs=1e-9)
    assert summary["最大回撤"] == pytest.approx(50000.1, abs=1e-9)
    json.dumps(summary)


def test_no_numpy_float_alias_left():
    source = pathlib.Path(hft_module_file()).read_text(encoding="utf-8")
    assert "np.float(" not in source


def hft_module_file():
    return importlib.import_module("wtpy.apps.WtHftOptimizer").__file__
