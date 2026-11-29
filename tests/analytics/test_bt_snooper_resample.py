"""Integration regressions for WtBtSnooper.get_bt_closes().

get_bt_closes() is the HTTP-backend path used by the monitoring UI: it reads
<straid>/closes.csv plus <straid>/summary.json and returns
(long, short, all, month, year).  The month/year lists are the monthly and
yearly resample of the closed trades, so these tests drive the real function
with small fixed inputs and compare against the pre-migration baseline
(see golden_samples.py).
"""

import pytest

import bt_fixtures as fx
import golden_samples as golden

from wtpy.monitor.WtBtSnooper import WtBtSnooper


def get_closes(tmp_path, rows, capital=fx.CAPITAL, straid="stra_test"):
    fx.write_snooper_dir(tmp_path, straid, rows, capital)
    return WtBtSnooper().get_bt_closes(str(tmp_path), straid)


def assert_buckets(actual, expected):
    assert [row[0] for row in actual] == [row[0] for row in expected]
    for got, want in zip(actual, expected):
        assert got[1:] == pytest.approx(tuple(want[1:]), rel=1e-9, abs=1e-9)


def test_multi_period_month_and_year(tmp_path, multi_period_rows):
    long_rows, short_rows, all_rows, month, year = get_closes(tmp_path, multi_period_rows)

    assert_buckets(fx.tuples(month, fx.MONTH_KEYS), golden.MULTI_MONTH)
    assert_buckets(fx.tuples(year, fx.YEAR_KEYS), golden.MULTI_YEAR)

    assert len(all_rows) == len(multi_period_rows)
    assert len(long_rows) == 4          # 3, 4 and 7 are LONG in ROWS_MULTI
    assert len(short_rows) == 3


def test_single_trade_month_and_year(tmp_path, single_row):
    long_rows, short_rows, all_rows, month, year = get_closes(tmp_path, single_row)

    assert_buckets(fx.tuples(month, fx.MONTH_KEYS), golden.SINGLE_MONTH)
    assert_buckets(fx.tuples(year, fx.YEAR_KEYS), golden.SINGLE_YEAR)
    assert len(all_rows) == len(long_rows) == 1
    assert short_rows == []


def test_month_and_year_edges(tmp_path, boundary_rows):
    long_rows, short_rows, all_rows, month, year = get_closes(tmp_path, boundary_rows)

    assert_buckets(fx.tuples(month, fx.MONTH_KEYS), golden.BOUNDARY_MONTH)
    assert_buckets(fx.tuples(year, fx.YEAR_KEYS), golden.BOUNDARY_YEAR)

    assert len(all_rows) == 6
    assert len(long_rows) == 4
    assert len(short_rows) == 2
    # 2024-12-31 23:59 still belongs to the 2024 year bucket
    year_2024 = [row for row in year if row["time"] == 202412][0]
    assert year_2024["profit"] == pytest.approx(31.0)


def test_empty_closes_csv_fails_before_bucketing(tmp_path):
    """Pre-existing limitation, NOT introduced by the 'M'/'Y' -> 'ME'/'YE'
    migration: an empty closes.csv makes the closetime column parse to object
    dtype, so pandas refuses to resample on a non-datetime 'time' column before
    any frequency is applied.  Recorded here so the gap stays visible; the
    empty-input bucket semantics are covered by
    test_resample_period_aliases.test_empty_input_produces_no_buckets.
    """
    fx.write_snooper_dir(tmp_path, "stra_empty", [])
    with pytest.raises(TypeError, match="DatetimeIndex"):
        WtBtSnooper().get_bt_closes(str(tmp_path), "stra_empty")
