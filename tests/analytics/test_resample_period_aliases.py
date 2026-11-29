"""Resample-frequency regression tests for the backtest analytics modules.

pandas 3.x removed the legacy 'M' (month end) and 'Y' (year end) offset
aliases: resample(rule='M') now raises
    ValueError: Invalid frequency: M. ... Please use 'ME' instead.
WtBtAnalyst.py and WtBtSnooper.py both bucket closed trades with
resample(rule='M'/'Y', on='time', label='right', closed='right'), so the
aliases have to be 'ME'/'YE' while the label/closed semantics stay the same.

These tests cover the resample call shape itself (empty input, single row,
month/year edges, gap filling) plus a guard that both modules really use the
new aliases.  tests/analytics/test_bt_analyst_resample.py and
test_bt_snooper_resample.py drive the same behaviour through the real
analysis functions.
"""

import pathlib
import re
from datetime import datetime

import pandas as pd
import pytest

import bt_fixtures as fx
import golden_samples as golden

ANALYST_PATH = fx.REPO_ROOT / "wtpy" / "apps" / "WtBtAnalyst.py"
SNOOPER_PATH = fx.REPO_ROOT / "wtpy" / "monitor" / "WtBtSnooper.py"
RESAMPLE_RULE = re.compile(r"resample\(\s*rule='([^']+)'")

AGG = {"profit": "sum", "maxprofit": "sum", "maxloss": "sum"}


def resample_rules(path):
    """Return every resample rule string used in a module source file."""
    return RESAMPLE_RULE.findall(pathlib.Path(path).read_text(encoding="utf-8"))


def resample_closes(rows, rule):
    """Replay the bucket computation the analytics modules perform and return
    (YYYYMM, profit, maxprofit, maxloss) tuples."""
    frame = fx.make_closes_frame(rows)
    frame["time"] = frame["closetime"].apply(
        lambda x: datetime.strptime(str(x), "%Y%m%d%H%M"))
    buckets = frame.resample(rule=rule, on="time", label="right",
                             closed="right").agg(AGG)
    return [
        (int(label.strftime("%Y%m")), float(profit), float(maxprofit), float(maxloss))
        for label, profit, maxprofit, maxloss in zip(
            buckets.index, buckets["profit"], buckets["maxprofit"], buckets["maxloss"])
    ]


@pytest.mark.parametrize("module_path", [ANALYST_PATH, SNOOPER_PATH],
                         ids=["WtBtAnalyst", "WtBtSnooper"])
def test_modules_use_month_and_year_end_aliases(module_path):
    """Both modules must bucket with 'ME' (monthly) and 'YE' (yearly)."""
    rules = resample_rules(module_path)
    assert sorted(rules) == ["ME", "YE"], (
        "expected exactly one monthly (ME) and one yearly (YE) resample in %s, "
        "found %r" % (module_path.name, rules))


@pytest.mark.parametrize("module_path", [ANALYST_PATH, SNOOPER_PATH],
                         ids=["WtBtAnalyst", "WtBtSnooper"])
def test_modules_keep_right_label_and_closed(module_path):
    """The migration must not drop label='right' / closed='right'."""
    text = pathlib.Path(module_path).read_text(encoding="utf-8")
    assert "resample(rule='ME', on='time', label='right'" in text
    assert "resample(rule='YE', on='time', label='right'" in text
    assert text.count("label='right'") == text.count("closed='right'") == 2


@pytest.mark.skipif(int(pd.__version__.split(".")[0]) < 3,
                    reason="pandas < 3 still accepts the legacy 'M'/'Y' aliases")
@pytest.mark.parametrize("rule", ["M", "Y"])
def test_legacy_period_aliases_are_rejected(rule):
    """Documents why the alias change is required on the supported pandas."""
    frame = fx.make_closes_frame(fx.ROWS_MULTI)
    frame["time"] = frame["closetime"].apply(
        lambda x: datetime.strptime(str(x), "%Y%m%d%H%M"))
    with pytest.raises(ValueError, match="no longer supported"):
        frame.resample(rule=rule, on="time", label="right", closed="right")


def test_monthly_buckets_match_golden(multi_period_rows):
    expected = [row[:4] for row in golden.MULTI_MONTH]
    assert resample_closes(multi_period_rows, "ME") == expected


def test_yearly_buckets_match_golden(multi_period_rows):
    expected = [row[:4] for row in golden.MULTI_YEAR]
    assert resample_closes(multi_period_rows, "YE") == expected


def test_month_boundaries_follow_closed_right(boundary_rows):
    """2024-02-29 00:00 belongs to February (closed='right'), so both February
    trades land in the 202402 bucket, and 2025-01-01 00:00 opens 202501."""
    expected = [row[:4] for row in golden.BOUNDARY_MONTH]
    assert resample_closes(boundary_rows, "ME") == expected


def test_year_boundaries_follow_closed_right(boundary_rows):
    expected = [row[:4] for row in golden.BOUNDARY_YEAR]
    assert resample_closes(boundary_rows, "YE") == expected


@pytest.mark.parametrize("rule", ["ME", "YE"])
def test_single_trade_yields_single_bucket(rule):
    source = "SINGLE_MONTH" if rule == "ME" else "SINGLE_YEAR"
    expected = [row[:4] for row in getattr(golden, source)]
    assert resample_closes(fx.ROWS_SINGLE, rule) == expected


EMPTY_FRAME = pd.DataFrame(
    {
        "time": pd.Series([], dtype="datetime64[ns]"),
        "profit": pd.Series([], dtype=float),
        "maxprofit": pd.Series([], dtype=float),
        "maxloss": pd.Series([], dtype=float),
    }
)


@pytest.mark.parametrize("rule", ["ME", "YE"])
def test_empty_input_produces_no_buckets(rule):
    """An empty trade list must aggregate to an empty (but well-typed) result
    instead of raising, and must stay a no-op for the downstream loop."""
    buckets = EMPTY_FRAME.resample(rule=rule, on="time", label="right",
                                   closed="right").agg(AGG)
    assert len(buckets) == 0
    frame = buckets.reset_index()
    assert list(frame.columns) == ["time", "profit", "maxprofit", "maxloss"]
    # The analytics modules iterate over np.array(frame).tolist().
    assert pd.DataFrame(frame).to_numpy().tolist() == []
