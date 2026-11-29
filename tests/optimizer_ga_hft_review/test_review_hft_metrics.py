# -*- coding: utf-8 -*-
"""Independent review tests for WtHftOptimizer metric semantics (round 2).

The fee basis contract: 手续费, 交易净盈亏 and 平均账户收益率 must all use the
same fee number (the sum over all funds rows).
"""

import importlib

import pytest

import review_helpers as helpers
from wtpy.apps.WtHftOptimizer import analyze_result

hft_module = importlib.import_module("wtpy.apps.WtHftOptimizer")

pytestmark = pytest.mark.timeout(300)

TIME_RANGE = (202401010900, 202401041500)

TRADE_ROWS = [
    ("20240102093000000", "20240102093200000", 100.0),
    ("20240102093500000", "20240102093800000", 200.0),
    ("20240103093000000", "20240103093100000", -50.0),
    ("20240103094000000", "20240103094500000", -100.0),
]
FUND_ROWS = [
    ("20240102", 10.0, 0.0, 1000000.0, 10.0),
    ("20240103", 5.0, 0.0, 950000.0, 12.0),
]


def _summary(tmp_path, trade_rows=None, fund_rows=None):
    helpers.write_synthetic_trades(tmp_path, "rev_perf", trade_rows or TRADE_ROWS, fund_rows or FUND_ROWS)
    return analyze_result("rev_perf", TIME_RANGE, {"name": "rev_perf"}, output_root=str(tmp_path))


def test_fee_total_matches_the_account_net_profit(tmp_path):
    """SA5: the reported fee is exactly the fee used for the account profit."""
    summary = _summary(tmp_path)

    total_fee = summary["手续费"]
    net_profit = summary["交易净盈亏"]
    per_trade = summary["平均账户收益率"]
    trades = summary["总交易次数"]

    assert trades == 4
    assert total_fee == 22.0
    assert net_profit == 150.0
    assert net_profit == pytest.approx(summary["毛盈利"] + summary["毛亏损"])
    assert per_trade * trades == pytest.approx(net_profit - total_fee), (
        "账户净盈亏必须扣掉与手续费列相同的合计（22），而不是最后一日（12）"
    )
    assert per_trade * trades == pytest.approx(128.0)


def test_zero_profit_trades_are_counted_as_losses(tmp_path):
    """Unchanged known behaviour: profit == 0 lands in df_loses (profit <= 0)."""
    rows = [("20240102093000000", "20240102093200000", 0.0)]
    summary = _summary(tmp_path, trade_rows=rows)

    assert summary["盈利次数"] == 0
    assert summary["亏损次数"] == 1
    assert summary["胜率"] == 0.0
    assert summary["单次亏损均值"] == 0.0


def test_unsupported_timestamp_raises_value_error():
    with pytest.raises(ValueError):
        hft_module._parse_trade_time("not-a-time")
    with pytest.raises(ValueError):
        hft_module._parse_trade_time("")
