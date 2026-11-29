"""Offline regression tests for wtpy.apps.datahelper.DHRqData.

rqdatac is a paid service, so the module is exercised through a fake rqdatac
module that hands back real pandas objects.  The price frames keep the
MultiIndex shape the real client returns (order_book_id, date), because the
helper relies on the second level of the index name for every bar.

Strict xfail tests mark the defects that were found while writing this suite.
They describe the behaviour the code should have, so fixing the source turns
them into failures and forces the test to be updated.
"""

import json
from datetime import datetime

import pandas as pd
import pytest


def _price_frame(rows, columns=("open", "high", "low", "close", "volume", "total_turnover")):
    index = pd.MultiIndex.from_tuples(
        [("600000.XSHG", pd.Timestamp(stamp)) for stamp in rows],
        names=["order_book_id", "date"],
    )
    data = {}
    for name in columns:
        if name == "open":
            data[name] = [10.0 + i for i in range(len(rows))]
        elif name == "high":
            data[name] = [10.5 + i for i in range(len(rows))]
        elif name == "low":
            data[name] = [9.5 + i for i in range(len(rows))]
        elif name == "close":
            data[name] = [10.2 + i for i in range(len(rows))]
        elif name == "volume":
            data[name] = [1000.0 + i for i in range(len(rows))]
        elif name == "total_turnover":
            data[name] = [10200.0 + i for i in range(len(rows))]
        elif name == "open_interest":
            data[name] = [500.0 + i for i in range(len(rows))]
        elif name == "settlement":
            data[name] = [10.1 + i for i in range(len(rows))]
    return pd.DataFrame(data, index=index)


# --------------------------------------------------------------------------- #
# pure helpers
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "std, expected",
    [
        ("SSE", "XSHG"),
        ("SZSE", "XSHE"),
        ("CFFEX", "CFFEX"),
    ],
)
def test_exchg_std_to_rq(load_module, rqdata_stub, std, expected):
    module = load_module("DHRqData", rqdatac=rqdata_stub())
    assert module.exchgStdToRQ(std) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [("XSHG", "SSE"), ("XSHE", "SZSE"), ("CFFEX", "CFFEX")],
)
def test_exchg_rq_to_std(load_module, rqdata_stub, raw, expected):
    module = load_module("DHRqData", rqdatac=rqdata_stub())
    assert module.exchgRQToStd(raw) == expected


@pytest.mark.parametrize(
    "std, expected",
    [
        ("SSE.600000", "600000.XSHG"),
        ("SZSE.000001", "000001.XSHE"),
        ("SSE.IDX.000001", "000001.XSHG"),
        ("SZSE.ETF.159915", "159915.XSHE"),
        ("CFFEX.IF.2103", "IF2103"),
        ("CFFEX.IF.HOT", "IF88"),
    ],
)
def test_std_code_to_rq(load_module, rqdata_stub, std, expected):
    module = load_module("DHRqData", rqdatac=rqdata_stub())
    assert module.stdCodeToRQ(std) == expected


@pytest.mark.parametrize("raw, expected", [("1.5", 1.5), ("", 0.0), ("x", 0.0)])
def test_to_float(load_module, rqdata_stub, raw, expected):
    module = load_module("DHRqData", rqdatac=rqdata_stub())
    assert module.to_float(raw) == expected


# --------------------------------------------------------------------------- #
# auth
# --------------------------------------------------------------------------- #
def test_auth_calls_init_once_with_kwargs(load_module, rqdata_stub):
    stub = rqdata_stub()
    module = load_module("DHRqData", rqdatac=stub)
    helper = module.DHRqData()

    helper.auth(username="u", password="p")
    helper.auth(username="ignored")

    assert helper.isAuthed is True
    assert len(stub.calls["init"]) == 1
    assert stub.calls["init"][0]["kwargs"] == {"username": "u", "password": "p"}


# --------------------------------------------------------------------------- #
# code list
# --------------------------------------------------------------------------- #
def test_dmp_code_list_splits_stocks_and_indices(load_module, rqdata_stub, tmp_path):
    stocks = pd.DataFrame(
        [
            {"order_book_id": "600000.XSHG", "exchange": "XSHG", "symbol": "浦发银行"},
            {"order_book_id": "000001.XSHE", "exchange": "XSHE", "symbol": "平安银行"},
        ]
    )
    indices = pd.DataFrame(
        [{"order_book_id": "000001.XSHG", "exchange": "XSHG", "symbol": "上证指数"}]
    )
    frames = {"CS": stocks, "INDX": indices}

    stub = rqdata_stub(instruments=lambda type, market: frames[type])
    module = load_module("DHRqData", rqdatac=stub)
    helper = module.DHRqData()

    target = tmp_path / "codes.json"
    helper.dmpCodeListToFile(str(target))

    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["SSE"]["600000"] == {"exchg": "SSE", "code": "600000", "name": "浦发银行", "product": "STK"}
    assert data["SZSE"]["000001"] == {"exchg": "SZSE", "code": "000001", "name": "平安银行", "product": "STK"}
    assert data["SSE"]["000001"] == {"exchg": "SSE", "code": "000001", "name": "上证指数", "product": "IDX"}


def test_dmp_code_list_can_skip_stocks(load_module, rqdata_stub, tmp_path):
    indices = pd.DataFrame([{"order_book_id": "000001.XSHG", "exchange": "XSHG", "symbol": "上证指数"}])
    stub = rqdata_stub(instruments=lambda type, market: indices)
    module = load_module("DHRqData", rqdatac=stub)
    helper = module.DHRqData()

    target = tmp_path / "codes.json"
    helper.dmpCodeListToFile(str(target), hasStock=False)

    data = json.loads(target.read_text(encoding="utf-8"))
    assert list(data["SSE"]) == ["000001"]
    assert data["SZSE"] == {}


def test_dmp_code_list_file_is_utf8(load_module, rqdata_stub, tmp_path):
    """The code list must be utf-8 on every platform, not the locale codec."""
    frame = pd.DataFrame([{"order_book_id": "600000.XSHG", "exchange": "XSHG", "symbol": "浦发银行"}])
    stub = rqdata_stub(instruments=lambda type, market: frame)
    module = load_module("DHRqData", rqdatac=stub)
    helper = module.DHRqData()

    target = tmp_path / "codes.json"
    helper.dmpCodeListToFile(str(target), hasIndex=False)

    text = target.read_text(encoding="utf-8")
    assert json.loads(text)["SSE"]["600000"]["name"] == "浦发银行"
    assert "浦发银行".encode("utf-8") in target.read_bytes()


# --------------------------------------------------------------------------- #
# adjust factors
# --------------------------------------------------------------------------- #
def test_dmp_adj_factors_shifts_announcement_date(load_module, rqdata_stub, tmp_path):
    factors = pd.DataFrame(
        [{"announcement_date": pd.Timestamp("2023-06-01"), "ex_cum_factor": 2.5}]
    )
    stub = rqdata_stub(ex_factors=lambda code: factors)
    module = load_module("DHRqData", rqdatac=stub)
    helper = module.DHRqData()

    target = tmp_path / "factors.json"
    helper.dmpAdjFactorsToFile(["SSE.600000"], str(target))

    data = json.loads(target.read_text(encoding="utf-8"))
    # the factor becomes effective one day after the announcement
    assert data["SSE"]["600000"] == [{"date": 20230602, "factor": 2.5}]
    assert stub.calls["get_ex_factor"][0]["order_book_ids"] == "600000.XSHG"
    assert stub.calls["get_ex_factor"][0]["start_date"] == "1990-01-01"


def test_dmp_adj_factors_to_db(load_module, rqdata_stub, db_recorder):
    factors = pd.DataFrame(
        [{"announcement_date": pd.Timestamp("2023-06-01"), "ex_cum_factor": 2.5}]
    )
    stub = rqdata_stub(ex_factors=lambda code: factors)
    module = load_module("DHRqData", rqdatac=stub)
    helper = module.DHRqData()
    db = db_recorder()

    helper.dmpAdjFactorsToDB(db, ["SZSE.000001"])

    assert db.factors == [{"SSE": {}, "SZSE": {"000001": [{"date": 20230602, "factor": 2.5}]}}]


# --------------------------------------------------------------------------- #
# bars to csv
# --------------------------------------------------------------------------- #
@pytest.mark.xfail(
    strict=True,
    reason="known defect: the header has nine columns, rows only eight when open_interest is absent",
)
def test_dmp_bars_to_file_columns_match_header(load_module, rqdata_stub, tmp_path):
    stub = rqdata_stub(prices=lambda code, freq: _price_frame(["2024-01-02", "2024-01-03"]))
    module = load_module("DHRqData", rqdatac=stub)
    helper = module.DHRqData()

    helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"])

    lines = (tmp_path / "SSE.600000_d.csv").read_text(encoding="utf-8").splitlines()
    width = len(lines[0].split(","))
    assert [len(line.split(",")) for line in lines[1:]] == [width, width]


def test_dmp_bars_to_file_day_row_content(load_module, rqdata_stub, tmp_path):
    stub = rqdata_stub(prices=lambda code, freq: _price_frame(["2024-01-02"]))
    module = load_module("DHRqData", rqdatac=stub)
    helper = module.DHRqData()

    helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"])

    lines = (tmp_path / "SSE.600000_d.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "date,time,open,high,low,close,volume,turnover,hold"
    assert lines[1] == "2024-01-02,0,10.0,10.5,9.5,10.2,1000.0,10200.0"


def test_dmp_bars_to_file_min5_keeps_clock(load_module, rqdata_stub, tmp_path):
    stub = rqdata_stub(prices=lambda code, freq: _price_frame(["2024-01-02 09:35:00"]))
    module = load_module("DHRqData", rqdatac=stub)
    helper = module.DHRqData()

    helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"], period="min5")

    lines = (tmp_path / "SSE.600000_m5.csv").read_text(encoding="utf-8").splitlines()
    assert lines[1] == "2024-01-02,09:35:00,10.0,10.5,9.5,10.2,1000.0,10200.0"
    assert stub.calls["get_price"][0]["frequency"] == "5m"


def test_dmp_bars_to_file_appends_open_interest(load_module, rqdata_stub, tmp_path):
    frame = _price_frame(
        ["2024-01-02"],
        columns=("open", "high", "low", "close", "volume", "total_turnover", "open_interest"),
    )
    stub = rqdata_stub(prices=lambda code, freq: frame)
    module = load_module("DHRqData", rqdatac=stub)
    helper = module.DHRqData()

    helper.dmpBarsToFile(str(tmp_path), ["CFFEX.IF.2103"])

    lines = (tmp_path / "CFFEX.IF.2103_d.csv").read_text(encoding="utf-8").splitlines()
    assert lines[1].endswith(",500.0")
    assert stub.calls["get_price"][0]["order_book_ids"] == "IF2103"


def test_dmp_bars_to_file_rejects_unknown_period(load_module, rqdata_stub, tmp_path):
    module = load_module("DHRqData", rqdatac=rqdata_stub())
    helper = module.DHRqData()

    with pytest.raises(Exception, match="Unrecognized period"):
        helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"], period="min15")


# --------------------------------------------------------------------------- #
# bars to db
# --------------------------------------------------------------------------- #
@pytest.mark.xfail(
    strict=True,
    reason="known defect: high, low and close are filled from the open column",
)
def test_dmp_bars_to_db_uses_ohlc_columns(load_module, rqdata_stub, db_recorder):
    stub = rqdata_stub(prices=lambda code, freq: _price_frame(["2024-01-02"]))
    module = load_module("DHRqData", rqdatac=stub)
    helper = module.DHRqData()
    db = db_recorder()

    helper.dmpBarsToDB(db, ["SSE.600000"])

    bars, _ = db.bars[0]
    assert (bars[0]["open"], bars[0]["high"], bars[0]["low"], bars[0]["close"]) == (10.0, 10.5, 9.5, 10.2)


def test_dmp_bars_to_db_bar_shape(load_module, rqdata_stub, db_recorder):
    stub = rqdata_stub(prices=lambda code, freq: _price_frame(["2024-01-02"]))
    module = load_module("DHRqData", rqdatac=stub)
    helper = module.DHRqData()
    db = db_recorder()

    helper.dmpBarsToDB(db, ["SSE.600000"])

    bars, period = db.bars[0]
    assert period == "day"
    assert bars[0]["exchange"] == "SSE"
    assert bars[0]["code"] == "600000"
    assert bars[0]["date"] == 20240102
    assert bars[0]["time"] == 0
    assert bars[0]["volume"] == 1000.0
    assert bars[0]["turnover"] == 10200.0


def test_dmp_bars_to_db_maps_settle_and_interest(load_module, rqdata_stub, db_recorder):
    frame = _price_frame(
        ["2024-01-02"],
        columns=("open", "high", "low", "close", "volume", "total_turnover", "settlement", "open_interest"),
    )
    stub = rqdata_stub(prices=lambda code, freq: frame)
    module = load_module("DHRqData", rqdatac=stub)
    helper = module.DHRqData()
    db = db_recorder()

    helper.dmpBarsToDB(db, ["CFFEX.IF.2103"])

    bars, _ = db.bars[0]
    assert bars[0]["settle"] == 10.1
    assert bars[0]["interest"] == 500.0


def test_dmp_bars_to_db_min5_time(load_module, rqdata_stub, db_recorder):
    stub = rqdata_stub(prices=lambda code, freq: _price_frame(["2024-01-02 09:35:00"]))
    module = load_module("DHRqData", rqdatac=stub)
    helper = module.DHRqData()
    db = db_recorder()

    helper.dmpBarsToDB(db, ["SSE.600000"], period="min5")

    bars, period = db.bars[0]
    assert period == "min5"
    assert bars[0]["time"] == 935


# --------------------------------------------------------------------------- #
# bars through the ctypes callback
# --------------------------------------------------------------------------- #
def test_dmp_bars_callback_fills_buffer(load_module, rqdata_stub):
    stub = rqdata_stub(prices=lambda code, freq: _price_frame(["2024-01-02", "2024-01-03"]))
    module = load_module("DHRqData", rqdatac=stub)
    helper = module.DHRqData()
    seen = []

    def cb(exchg, code, buffer, count, period):
        seen.append((exchg, code, count, period))
        seen.append([(buffer[i].date, buffer[i].close, buffer[i].money) for i in range(count)])

    helper.dmpBars(["SSE.600000"], cb)

    assert seen[0] == ("SSE", "SSE.600000", 2, "day")
    assert seen[1] == [(20240102, 10.2, 10200.0), (20240103, 11.2, 10201.0)]


def test_dmp_bars_skips_missing_symbol(load_module, rqdata_stub):
    stub = rqdata_stub(prices=lambda code, freq: None)
    module = load_module("DHRqData", rqdatac=stub)
    helper = module.DHRqData()
    calls = []

    helper.dmpBars(["SSE.600000"], lambda *args: calls.append(args))

    assert calls == []
