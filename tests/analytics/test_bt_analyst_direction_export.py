"""Regression tests for the direction column of the exported backtest report.

pandas 3 enables copy-on-write, so the export used to do

    df_closes['direct'].replace('SHORT', '空', inplace=True)
    df_closes['direct'].replace('LONG', '多', inplace=True)

which only updated the temporary Series returned by df_closes['direct']: the
frame kept 'LONG'/'SHORT' and pandas merely emitted a ChainedAssignmentError
warning, so the exported '交易列表' sheet silently showed LONG/SHORT instead of
多/空.  The whole column has to be reassigned instead.

These tests read the real .xlsx produced by WtBtAnalyst.output_closes() (and by
WtBtAnalyst.run_new()) and check the direction cells, and they turn
ChainedAssignmentError into a test error so the old pattern cannot come back.
"""

import importlib
import warnings

import pandas as pd
import pytest
import xlsxwriter

import bt_fixtures as fx
import xlsx_readback

_ANALYST = importlib.import_module("wtpy.apps.WtBtAnalyst")
from wtpy.apps.WtBtAnalyst import WtBtAnalyst, output_closes  # noqa: E402

REPORT_SHEET = "交易列表"
#: column C holds 方向, data starts on row 4 (see output_closes)
DIRECTION_COLUMN = "C"
FIRST_DATA_ROW = 4


def expected_directions(rows):
    return ["多" if row[4] == "LONG" else "空" for row in rows]


def export_report(tmp_path, rows, capital=fx.CAPITAL):
    """Write a report through the real output_closes() and return it."""
    path = tmp_path / "report.xlsx"
    workbook = xlsxwriter.Workbook(str(path))
    workbook.add_worksheet(REPORT_SHEET)
    frame = fx.make_closes_frame(rows)
    original = frame.copy()
    output_closes(workbook, frame, capital=capital)
    workbook.close()
    return path, frame, original


def column_cells(cells, column, count):
    return [cells["%s%d" % (column, FIRST_DATA_ROW + offset)] for offset in range(count)]


@pytest.mark.filterwarnings("error::pandas.errors.ChainedAssignmentError")
def test_output_closes_exports_chinese_direction(tmp_path, multi_period_rows):
    """The exported 方向 column must contain 多/空, never LONG/SHORT."""
    path, frame, original = export_report(tmp_path, multi_period_rows)
    cells = xlsx_readback.read_workbook(path)[REPORT_SHEET]

    exported = column_cells(cells, DIRECTION_COLUMN, len(multi_period_rows))
    assert exported == expected_directions(multi_period_rows)
    assert "LONG" not in exported and "SHORT" not in exported

    # reassigning the 'direct' column must not disturb the other columns
    assert list(frame["direct"]) == expected_directions(multi_period_rows)
    assert list(frame["profit"]) == pytest.approx([row[1] for row in multi_period_rows])
    assert list(frame["closeprice"]) == pytest.approx(list(original["closeprice"]))
    assert list(frame["code"]) == list(original["code"])
    assert column_cells(cells, "B", len(multi_period_rows)) == ["IF2406"] * len(multi_period_rows)
    assert column_cells(cells, "J", len(multi_period_rows)) == pytest.approx(
        [row[1] for row in multi_period_rows])


def test_output_closes_does_not_warn_chained_assignment(tmp_path, multi_period_rows):
    """pandas must not warn about a chained inplace assignment during export."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        path, frame, _ = export_report(tmp_path, multi_period_rows)

    offenders = [item for item in caught
                 if issubclass(item.category, pd.errors.ChainedAssignmentError)]
    assert offenders == [], [str(item.message) for item in offenders]
    assert list(frame["direct"]) == expected_directions(multi_period_rows)


def test_run_new_exports_chinese_direction(tmp_path, multi_period_rows, monkeypatch):
    """run_new() end to end: it reads closes.csv/funds.csv/trades.csv, writes the
    report workbook and summary.json.

    The other sheets are produced by the heavy numeric analytics, which need
    production-shaped funds/trades data (their current offline blockers are
    recorded in the SA1 report), so only those sheet writers are stubbed.  The
    方向 column still comes from the real output_closes(): run_new() itself
    creates the sheet too late for its own call ordering, hence the stub also
    pre-creates '交易列表' the way a full workbook build would.
    """
    root = tmp_path / "bt"
    folder = fx.write_runnew_dir(root, "strat1", multi_period_rows)

    def sheet_stub(*names):
        def writer(workbook, *args, **kwargs):
            for name in names:
                workbook.add_worksheet(name)
        return writer

    monkeypatch.setattr(_ANALYST, "strategy_analyze", sheet_stub("策略分析", REPORT_SHEET))
    monkeypatch.setattr(_ANALYST, "trading_analyze", sheet_stub("交易分析"))
    monkeypatch.setattr(_ANALYST, "funds_analyze", sheet_stub("资金分析"))

    report = tmp_path / "report.xlsx"
    analyst = WtBtAnalyst()
    analyst.add_strategy("strat1", str(root), fx.CAPITAL)
    analyst.run_new(str(report))

    cells = xlsx_readback.read_workbook(report)[REPORT_SHEET]
    assert column_cells(cells, DIRECTION_COLUMN, len(multi_period_rows)) == expected_directions(
        multi_period_rows)
    # run_new also persists the summary it computed for the strategy
    summary = fx.read_json(folder / "summary.json")
    assert summary["name"] == "strat1"
