"""Offline fixture builders for the WtBtAnalyst / WtBtSnooper monthly+yearly
resample regression tests.

Both 'wtpy.apps.WtBtAnalyst' and 'wtpy.monitor.WtBtSnooper' read the
closes.csv file written by the wtpy backtest engine and depend on its
*positional* column layout (they do np.array(df).tolist() and then index the
result by position).  The helpers here therefore build that file with the
exact layout the production code assumes, so the tests can drive the real
analysis functions (WtBtAnalyst.run_flat / WtBtSnooper.get_bt_closes) instead
of re-implementing the resample block.

Positional layout assumed by the production code:

index  column        role
0      code          instrument
1      direct        'LONG' / 'SHORT'
2      opentime      YYYYMMDDHHMM of the open
3      openprice
4      closetime     YYYYMMDDHHMM of the close (the monthly/yearly time axis)
5      closeprice
6      qty
7      profit        per-trade profit, summed by the monthly/yearly resample
8      maxprofit     summed by the monthly/yearly resample
9      maxloss       summed by the monthly/yearly resample
10     entertag
11     exittag
12     totalprofit   running total profit (kept as cumsum so the fee is 0)
13     closebarno
14     openbarno

The analysis code appends fee, profit_sum, Withdrawal, profit_ratio and
Withdrawal_ratio to that frame, which is why profit_sum lands on position 16
-- the position the production code hardcodes.
"""

import json
import pathlib
import sys

import pandas as pd

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

CLOSES_COLUMNS = [
    "code",
    "direct",
    "opentime",
    "openprice",
    "closetime",
    "closeprice",
    "qty",
    "profit",
    "maxprofit",
    "maxloss",
    "entertag",
    "exittag",
    "totalprofit",
    "closebarno",
    "openbarno",
]

CAPITAL = 1000.0

#: Trades spanning several months plus a year boundary.
ROWS_MULTI = [
    (202401150900, 10.0, 4.0, -2.0, "LONG"),
    (202401311500, -5.0, 1.0, -3.0, "SHORT"),
    (202402010900, 20.0, 5.0, -1.0, "LONG"),
    (202402291500, 5.0, 2.0, -0.5, "LONG"),
    (202403010900, -10.0, 0.5, -4.0, "SHORT"),
    (202412311500, 7.0, 3.0, -1.0, "LONG"),
    (202501020900, 3.0, 1.5, -0.5, "SHORT"),
]

#: One closed trade only -- the degenerate one-bucket case.
ROWS_SINGLE = [
    (202402291500, 12.5, 5.0, -1.5, "LONG"),
]

#: Trades sitting exactly on month/year edges.  With closed='right' and
#: label='right' a timestamp on the right edge belongs to the period ending on
#: it: 2024-02-29 00:00 is February, 2025-01-01 00:00 starts the 2025 bucket.
ROWS_BOUNDARY = [
    (202401312359, 1.0, 0.5, -0.5, "LONG"),
    (202402290000, 2.0, 0.5, -0.5, "LONG"),
    (202402292359, 4.0, 0.5, -0.5, "LONG"),
    (202403010000, 8.0, 0.5, -0.5, "SHORT"),
    (202412312359, 16.0, 1.0, -1.0, "LONG"),
    (202501010000, 32.0, 1.0, -1.0, "SHORT"),
]


def make_closes_frame(rows):
    """Turn (closetime, profit, maxprofit, maxloss, direct) tuples into a frame
    with the on-disk layout used by the analysis code."""
    records = []
    total_profit = 0.0
    for idx, (closetime, profit, maxprofit, maxloss, direct) in enumerate(rows):
        total_profit += profit
        open_time = int(str(closetime)[:8] + "0900")
        if open_time > int(closetime):
            open_time = int(closetime) - 100
        records.append(
            {
                "code": "IF2406",
                "direct": direct,
                "opentime": open_time,
                "openprice": 3500.0 + idx,
                "closetime": int(closetime),
                "closeprice": 3501.0 + idx,
                "qty": 1 + idx,
                "profit": float(profit),
                "maxprofit": float(maxprofit),
                "maxloss": float(maxloss),
                "entertag": "sig",
                "exittag": "sig",
                "totalprofit": float(total_profit),
                "closebarno": 10 + idx * 5,
                "openbarno": 5 + idx * 5,
            }
        )
    return pd.DataFrame.from_records(records, columns=CLOSES_COLUMNS)


def write_closes_csv(path, rows):
    pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
    make_closes_frame(rows).to_csv(path, index=False)
    return path


def write_funds_csv(path):
    pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
    frame = pd.DataFrame(
        {
            "date": [20240105, 20240108, 20240109, 20240110, 20240111],
            "dynbalance": [10.0, 20.0, 30.0, 25.0, 40.0],
        }
    )
    frame.to_csv(path, index=False)
    return path


def write_strategy_dir(root, straid, closes_rows):
    """Create <root>/<straid>/ with the funds.csv + closes.csv pair consumed by
    WtBtAnalyst.run_flat (it appends the strategy name to the folder)."""
    folder = pathlib.Path(root) / straid
    folder.mkdir(parents=True, exist_ok=True)
    write_closes_csv(folder / "closes.csv", closes_rows)
    write_funds_csv(folder / "funds.csv")
    return folder


def write_snooper_dir(root, straid, closes_rows, capital=CAPITAL):
    """Create <root>/<straid>/ with the summary.json + closes.csv pair consumed
    by WtBtSnooper.get_bt_closes."""
    folder = pathlib.Path(root) / straid
    folder.mkdir(parents=True, exist_ok=True)
    write_closes_csv(folder / "closes.csv", closes_rows)
    with open(folder / "summary.json", "w", encoding="utf-8") as handle:
        handle.write(json.dumps({"capital": capital}))
    return folder


def read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.loads(handle.read())


def tuples(entries, keys):
    """Project a list of analysis dicts onto a tuple of keys."""
    return [tuple(entry[key] for key in keys) for entry in entries]


MONTH_KEYS = ("time", "profit", "maxprofit", "maxloss", "equity", "monthly_profit")
YEAR_KEYS = ("time", "profit", "maxprofit", "maxloss", "equity", "annual_profit")

# --- fixtures for the WtBtAnalyst.run_new() report export -------------------

#: trades.csv layout the analyst reads (run_new only needs the file to load).
TRADES_COLUMNS = [
    "code",
    "time",
    "direct",
    "action",
    "price",
    "qty",
    "tag",
    "fee",
]


def make_trades_frame(rows):
    """Turn the closes fixture into the paired OPEN/CLOSE trade log."""
    records = []
    for _, row in make_closes_frame(rows).iterrows():
        for action, stamp, price, tag in (
            ("OPEN", row["opentime"], row["openprice"], row["entertag"]),
            ("CLOSE", row["closetime"], row["closeprice"], row["exittag"]),
        ):
            records.append(
                {
                    "code": row["code"],
                    "time": int(stamp),
                    "direct": row["direct"],
                    "action": "%s %s" % (action, row["direct"]),
                    "price": float(price),
                    "qty": int(row["qty"]),
                    "tag": tag,
                    "fee": 0.0,
                }
            )
    return pd.DataFrame.from_records(records, columns=TRADES_COLUMNS)


def write_runnew_dir(root, straid, closes_rows):
    """Create the closes.csv + trades.csv + funds.csv triple run_new() reads."""
    folder = write_strategy_dir(root, straid, closes_rows)
    make_trades_frame(closes_rows).to_csv(folder / "trades.csv", index=False)
    funds = pd.DataFrame(
        {
            "date": [20240105, 20240108, 20240109, 20240110, 20240111, 20241231, 20250102],
            "dynbalance": [10.0, 20.0, 15.0, 8.0, 5.0, 25.0, 40.0],
            "closeprofit": [10.0, 20.0, 15.0, 8.0, 5.0, 25.0, 40.0],
        }
    )
    funds.to_csv(folder / "funds.csv", index=False)
    return folder
