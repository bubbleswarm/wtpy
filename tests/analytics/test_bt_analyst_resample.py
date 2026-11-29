"""Integration regressions for WtBtAnalyst.run_flat().

run_flat() reads the backtest's closes.csv/funds.csv, recomputes the equity
curve and writes rndana.json, whose "month"/"year" sections come from the
monthly and yearly resample of the closed trades.  These tests drive the real
function with small fixed inputs and compare the buckets against the values
produced by the pre-migration code (see golden_samples.py).
"""

import pytest

import bt_fixtures as fx
import golden_samples as golden

from wtpy.apps.WtBtAnalyst import WtBtAnalyst


def run_flat(tmp_path, rows, capital=fx.CAPITAL, straid="strat1"):
    """Run WtBtAnalyst.run_flat() on a generated backtest folder."""
    root = tmp_path / "bt"
    folder = fx.write_strategy_dir(root, straid, rows)
    analyst = WtBtAnalyst()
    analyst.add_strategy(straid, str(root), capital)
    analyst.run_flat()
    return fx.read_json(folder / "rndana.json")


def assert_buckets(actual, expected):
    assert [row[0] for row in actual] == [row[0] for row in expected]
    for got, want in zip(actual, expected):
        assert got[1:] == pytest.approx(tuple(want[1:]), rel=1e-9, abs=1e-9)


def test_multi_period_month_and_year(tmp_path, multi_period_rows):
    result = run_flat(tmp_path, multi_period_rows)

    assert_buckets(fx.tuples(result["month"], fx.MONTH_KEYS), golden.MULTI_MONTH)
    assert_buckets(fx.tuples(result["year"], fx.YEAR_KEYS), golden.MULTI_YEAR)

    # the per-trade and per-direction sections stay consistent with the input
    assert len(result["all"]) == len(multi_period_rows)
    assert len(result["long"]) + len(result["short"]) == len(multi_period_rows)


def test_single_trade_month_and_year(tmp_path, single_row):
    result = run_flat(tmp_path, single_row)

    assert_buckets(fx.tuples(result["month"], fx.MONTH_KEYS), golden.SINGLE_MONTH)
    assert_buckets(fx.tuples(result["year"], fx.YEAR_KEYS), golden.SINGLE_YEAR)
    assert len(result["month"]) == 1
    assert len(result["year"]) == 1


def test_month_and_year_edges(tmp_path, boundary_rows):
    """Timestamps exactly on month/year edges must keep closed='right'
    semantics after the alias migration."""
    result = run_flat(tmp_path, boundary_rows)

    assert_buckets(fx.tuples(result["month"], fx.MONTH_KEYS), golden.BOUNDARY_MONTH)
    assert_buckets(fx.tuples(result["year"], fx.YEAR_KEYS), golden.BOUNDARY_YEAR)

    # 202402 holds both the 2024-02-29 00:00 and 23:59 trades
    february = [row for row in result["month"] if row["time"] == 202402][0]
    assert february["profit"] == pytest.approx(6.0)
