"""Offline regression tests for wtpy.apps.datahelper.DHTushare.

The tushare package is replaced by a fake module, so no token, no account and
no network are involved.  Two kinds of tests live here:

* behavioural tests for the stock path, which run against the pandas version
  that is actually installed;
* strict xfail tests for the known defect of the futures mapping.  They assert
  the behaviour the code should have, so the day somebody fixes the defect the
  xfail turns into a failure and the test has to be promoted.
"""

import json
from datetime import datetime

import pandas as pd
import pytest


def _authed(load_module, tushare_stub, **auth_kwargs):
    stub = tushare_stub()
    module = load_module("DHTushare", tushare=stub)
    helper = module.DHTushare()
    helper.auth(**auth_kwargs)
    return module, stub, helper


# --------------------------------------------------------------------------- #
# pure code translation
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "std, expected",
    [
        ("SSE.600000", "600000.SH"),
        ("SZSE.000001", "000001.SZ"),
        ("SSE.STK.600000", "600000.SH"),
        ("SZSE.STK.000001", "000001.SZ"),
        ("SSE.IDX.000001", "000001.SH"),
    ],
)
def test_trans_code_stocks(load_module, tushare_stub, std, expected):
    module = load_module("DHTushare", tushare=tushare_stub())
    assert module.transCode(std) == expected


@pytest.mark.xfail(
    strict=True,
    reason="known defect: the futures branch keeps the product code and drops the contract month",
)
def test_trans_code_futures_contract_is_not_inverted(load_module, tushare_stub):
    module = load_module("DHTushare", tushare=tushare_stub())
    assert module.transCode("CFFEX.IF.2103") == "IF2103.CFX"


@pytest.mark.xfail(
    strict=True,
    reason="known defect: lower case product codes are upper cased but the month is lost",
)
def test_trans_code_futures_lowercase_product(load_module, tushare_stub):
    module = load_module("DHTushare", tushare=tushare_stub())
    assert module.transCode("SHFE.rb.2405") == "RB2405.SHF"


def test_trans_code_two_part_futures_code_raises(load_module, tushare_stub):
    """A futures code without a product part hits items[2] and raises IndexError."""
    module = load_module("DHTushare", tushare=tushare_stub())
    with pytest.raises(IndexError):
        module.transCode("SHFE.2405")


# --------------------------------------------------------------------------- #
# auth
# --------------------------------------------------------------------------- #
def test_auth_passes_token_and_defaults_to_pro(load_module, tushare_stub):
    module, stub, helper = _authed(load_module, tushare_stub, token="secret")

    assert helper.isAuthed is True
    assert helper.use_pro is True
    assert stub.calls["pro_api"] == [{"token": "secret"}]


def test_auth_consumes_use_pro_flag(load_module, tushare_stub):
    module, stub, helper = _authed(load_module, tushare_stub, token="t", use_pro=False)

    assert helper.use_pro is False
    # use_pro is a helper option, it must not leak into the tushare client
    assert stub.calls["pro_api"] == [{"token": "t"}]


def test_auth_is_idempotent(load_module, tushare_stub):
    module, stub, helper = _authed(load_module, tushare_stub, token="t")
    helper.auth(token="other")
    assert stub.calls["pro_api"] == [{"token": "t"}]


# --------------------------------------------------------------------------- #
# code list
# --------------------------------------------------------------------------- #
def test_dmp_code_list_writes_stocks_and_indices(load_module, tushare_stub, tmp_path):
    stock_basic = pd.DataFrame(
        [
            {"ts_code": "600000.SH", "symbol": "600000", "name": "浦发银行"},
            {"ts_code": "000001.SZ", "symbol": "000001", "name": "平安银行"},
        ]
    )
    index_basic = {
        "SSE": pd.DataFrame(
            [
                {"ts_code": "000001.SH", "name": "上证指数"},
                {"ts_code": "600000.SH", "name": "不是指数"},
            ]
        ),
        "SZSE": pd.DataFrame(
            [
                {"ts_code": "399001.SZ", "name": "深证成指"},
                {"ts_code": "000001.SZ", "name": "不是指数"},
            ]
        ),
    }

    stub = tushare_stub(stock_basic=lambda: stock_basic, index_basic=lambda market: index_basic[market])
    module = load_module("DHTushare", tushare=stub)
    helper = module.DHTushare()
    helper.auth(token="t")

    target = tmp_path / "codes.json"
    helper.dmpCodeListToFile(str(target))

    stocks = json.loads(target.read_text(encoding="utf-8"))
    assert set(stocks["SSE"]) == {"600000", "000001"}
    assert set(stocks["SZSE"]) == {"000001", "399001"}

    assert stocks["SSE"]["600000"] == {"exchg": "SSE", "code": "600000", "name": "浦发银行", "product": "STK"}
    assert stocks["SZSE"]["000001"] == {"exchg": "SZSE", "code": "000001", "name": "平安银行", "product": "STK"}
    assert stocks["SSE"]["000001"]["product"] == "IDX"
    assert stocks["SZSE"]["399001"]["product"] == "IDX"


def test_dmp_code_list_file_is_utf8(load_module, tushare_stub, tmp_path):
    """The code list must be utf-8 on every platform, not the locale codec."""
    stock_basic = pd.DataFrame([{"ts_code": "600000.SH", "symbol": "600000", "name": "浦发银行"}])
    stub = tushare_stub(stock_basic=lambda: stock_basic)
    module = load_module("DHTushare", tushare=stub)
    helper = module.DHTushare()
    helper.auth(token="t")

    target = tmp_path / "codes.json"
    helper.dmpCodeListToFile(str(target), hasStock=True, hasIndex=False)

    text = target.read_text(encoding="utf-8")
    assert json.loads(text)["SSE"]["600000"]["name"] == "浦发银行"
    assert "浦发银行".encode("utf-8") in target.read_bytes()


# --------------------------------------------------------------------------- #
# adjust factors
# --------------------------------------------------------------------------- #
def test_dmp_adj_factors_dedupes_after_reverse(load_module, tushare_stub, tmp_path):
    factors = pd.DataFrame(
        [
            {"trade_date": "20240101", "adj_factor": 1.0},
            {"trade_date": "20240102", "adj_factor": 2.0},
            {"trade_date": "20240103", "adj_factor": 2.0},
        ]
    )
    stub = tushare_stub(adj_factors=lambda ts_code: factors)
    module = load_module("DHTushare", tushare=stub)
    helper = module.DHTushare()
    helper.auth(token="t")

    target = tmp_path / "factors.json"
    helper.dmpAdjFactorsToFile(["SSE.600000"], str(target))

    data = json.loads(target.read_text(encoding="utf-8"))
    # newest first after the reverse, repeated factor values collapse onto the newest row
    assert data["SSE"]["600000"] == [
        {"date": 20240103, "factor": 2.0},
        {"date": 20240101, "factor": 1.0},
    ]


def test_dmp_adj_factors_calls_api_with_translated_code(load_module, tushare_stub, tmp_path):
    stub = tushare_stub(adj_factors=lambda ts_code: pd.DataFrame(columns=["trade_date", "adj_factor"]))
    module = load_module("DHTushare", tushare=stub)
    helper = module.DHTushare()
    helper.auth(token="t")

    helper.dmpAdjFactorsToFile(["SZSE.000001"], str(tmp_path / "factors.json"))

    assert stub.calls["adj_factor"] == ["000001.SZ"]


# --------------------------------------------------------------------------- #
# bars to csv, pro path
# --------------------------------------------------------------------------- #
def _pro_bar_frame():
    # tushare returns newest first, the helper reverses it
    return pd.DataFrame(
        [
            {"trade_date": "20240103", "open": 11.0, "high": 11.5, "low": 10.5, "close": 11.2, "vol": 1200.0, "amount": 1.3},
            {"trade_date": "20240102", "open": 10.0, "high": 10.5, "low": 9.5, "close": 10.2, "vol": 1000.0, "amount": 1.0},
        ]
    )


def test_dmp_bars_to_file_pro_day(load_module, tushare_stub, tmp_path):
    stub = tushare_stub(pro_bar=lambda ts_code, freq, asset: _pro_bar_frame())
    module = load_module("DHTushare", tushare=stub)
    helper = module.DHTushare()
    helper.auth(token="t")

    helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"])

    written = (tmp_path / "SSE.600000_d.csv").read_text(encoding="utf-8")
    assert written.splitlines() == [
        "date,time,open,high,low,close,volume,turnover",
        "20240102,0,10.0,10.5,9.5,10.2,100000.0,100.0",
        "20240103,0,11.0,11.5,10.5,11.2,120000.0,130.0",
    ]
    assert stub.calls["pro_bar"][0]["ts_code"] == "600000.SH"
    assert stub.calls["pro_bar"][0]["asset"] == "E"


def test_dmp_bars_to_file_pro_uses_index_asset(load_module, tushare_stub, tmp_path):
    stub = tushare_stub(pro_bar=lambda ts_code, freq, asset: _pro_bar_frame().iloc[0:0])
    module = load_module("DHTushare", tushare=stub)
    helper = module.DHTushare()
    helper.auth(token="t")

    helper.dmpBarsToFile(str(tmp_path), ["SZSE.399001"])

    assert stub.calls["pro_bar"][0]["asset"] == "I"


def test_dmp_bars_to_file_pro_unknown_exchange_uses_futures_asset(load_module, tushare_stub, tmp_path):
    stub = tushare_stub(pro_bar=lambda ts_code, freq, asset: _pro_bar_frame().iloc[0:0])
    module = load_module("DHTushare", tushare=stub)
    helper = module.DHTushare()
    helper.auth(token="t")

    helper.dmpBarsToFile(str(tmp_path), ["SHFE.rb.2405"])

    assert stub.calls["pro_bar"][0]["asset"] == "FT"


def test_dmp_bars_to_file_pro_min5_keeps_clock(load_module, tushare_stub, tmp_path):
    frame = pd.DataFrame(
        [
            {"trade_time": "2024-01-02 09:35:00", "open": 10.0, "high": 10.5, "low": 9.5, "close": 10.2, "vol": 1000.0, "amount": 1.0},
        ]
    )
    stub = tushare_stub(pro_bar=lambda ts_code, freq, asset: frame)
    module = load_module("DHTushare", tushare=stub)
    helper = module.DHTushare()
    helper.auth(token="t")

    helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"], period="min5")

    written = (tmp_path / "SSE.600000_m5.csv").read_text(encoding="utf-8")
    assert written.splitlines()[1] == "2024-01-02,09:35:00,10.0,10.5,9.5,10.2,100000.0,100.0"
    assert stub.calls["pro_bar"][0]["freq"] == "5min"


def test_dmp_bars_to_file_pro_rejects_unknown_period(load_module, tushare_stub, tmp_path):
    module, stub, helper = _authed(load_module, tushare_stub, token="t")
    with pytest.raises(Exception, match="Unrecognized period"):
        helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"], period="min15")


# --------------------------------------------------------------------------- #
# bars to csv, legacy path
# --------------------------------------------------------------------------- #
def test_dmp_bars_to_file_old_day(load_module, tushare_stub, tmp_path):
    frame = pd.DataFrame(
        [
            {"date": "2024-01-02", "open": 10.0, "high": 10.5, "low": 9.5, "close": 10.2, "volume": 1000.0},
        ]
    )
    stub = tushare_stub(k_data=lambda code, ktype: frame)
    module = load_module("DHTushare", tushare=stub)
    helper = module.DHTushare()
    helper.auth(token="t", use_pro=False)

    helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"])

    written = (tmp_path / "SSE.600000_d.csv").read_text(encoding="utf-8")
    assert written.splitlines() == [
        "date,time,open,high,low,close,volume",
        "2024-01-02,0,10.0,10.5,9.5,10.2,1000.0",
    ]
    assert stub.calls["get_k_data"][0] == {
        "code": "600000",
        "start": "1990-01-01",
        "end": stub.calls["get_k_data"][0]["end"],
        "ktype": "D",
    }


def test_dmp_bars_to_file_old_min5_appends_seconds(load_module, tushare_stub, tmp_path):
    frame = pd.DataFrame(
        [
            {"date": "2024-01-02 09:35", "open": 10.0, "high": 10.5, "low": 9.5, "close": 10.2, "volume": 1000.0},
        ]
    )
    stub = tushare_stub(k_data=lambda code, ktype: frame)
    module = load_module("DHTushare", tushare=stub)
    helper = module.DHTushare()
    helper.auth(token="t", use_pro=False)

    helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"], period="min5")

    written = (tmp_path / "SSE.600000_m5.csv").read_text(encoding="utf-8")
    assert written.splitlines()[1] == "2024-01-02,09:35:00,10.0,10.5,9.5,10.2,1000.0"


def test_dmp_bars_to_file_old_rejects_index(load_module, tushare_stub, tmp_path):
    module, stub, helper = _authed(load_module, tushare_stub, token="t", use_pro=False)
    with pytest.raises(Exception, match="Old api only supports stocks"):
        helper.dmpBarsToFile(str(tmp_path), ["SSE.000001"])


# --------------------------------------------------------------------------- #
# bars to db
# --------------------------------------------------------------------------- #
def test_dmp_bars_to_db_pro_day(load_module, tushare_stub, db_recorder):
    stub = tushare_stub(pro_bar=lambda ts_code, freq, asset: _pro_bar_frame())
    module = load_module("DHTushare", tushare=stub)
    helper = module.DHTushare()
    helper.auth(token="t")
    db = db_recorder()

    helper.dmpBarsToDB(db, ["SSE.600000"])

    bars, period = db.bars[0]
    assert period == "day"
    assert bars[0] == {
        "exchange": "SSE",
        "code": "600000",
        "date": 20240103,
        "time": 0,
        "open": 11.0,
        "high": 11.5,
        "low": 10.5,
        "close": 11.2,
        "volume": 120000.0,
        "turnover": 130.0,
    }


def test_dmp_bars_to_db_pro_min5_parses_trade_time(load_module, tushare_stub, db_recorder):
    frame = pd.DataFrame(
        [
            {"trade_time": "2024-01-02 09:35:00", "open": 10.0, "high": 10.5, "low": 9.5, "close": 10.2, "vol": 1000.0, "amount": 1.0},
        ]
    )
    stub = tushare_stub(pro_bar=lambda ts_code, freq, asset: frame)
    module = load_module("DHTushare", tushare=stub)
    helper = module.DHTushare()
    helper.auth(token="t")
    db = db_recorder()

    helper.dmpBarsToDB(db, ["SSE.600000"], period="min5")

    bars, _ = db.bars[0]
    assert bars[0]["date"] == 20240102
    assert bars[0]["time"] == 935


def test_dmp_bars_to_db_old_day(load_module, tushare_stub, db_recorder):
    frame = pd.DataFrame(
        [
            {"date": "2024-01-02", "open": 10.0, "high": 10.5, "low": 9.5, "close": 10.2, "volume": 1000.0},
        ]
    )
    stub = tushare_stub(k_data=lambda code, ktype: frame)
    module = load_module("DHTushare", tushare=stub)
    helper = module.DHTushare()
    helper.auth(token="t", use_pro=False)
    db = db_recorder()

    helper.dmpBarsToDB(db, ["SSE.600000"])

    bars, _ = db.bars[0]
    assert bars[0]["date"] == 20240102
    assert bars[0]["time"] == 0
    assert bars[0]["volume"] == 1000.0


def test_dmp_bars_to_db_unknown_period_raises(load_module, tushare_stub, db_recorder):
    module, stub, helper = _authed(load_module, tushare_stub, token="t")
    with pytest.raises(Exception, match="Unrecognized period"):
        helper.dmpBarsToDB(db_recorder(), ["SSE.600000"], period="min15")
