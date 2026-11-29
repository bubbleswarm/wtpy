"""Offline regression tests for wtpy.apps.datahelper.DHTqSdk.

tqsdk 3.10.6 pins pandas below 3.1, so it cannot share an environment with the
pandas this project uses (3.1.1) and must not force a downgrade.  An isolated
Python 3.14 environment with pandas 3.0.6 is installable, because both projects
publish cp314 wheels, but the helper is covered here against a fake
tqsdk that mimics the two calls the helper makes (query_quotes /
query_symbol_info and the private get_kline_data_series).  That keeps the
helper covered on Python 3.14 without touching the dependency set.
"""

import json
from datetime import datetime

import pandas as pd
import pytest


def _klines(epoch_ns, stamps):
    return pd.DataFrame(
        {
            "datetime": [epoch_ns(*stamp) for stamp in stamps],
            "open": [10.0 + i for i in range(len(stamps))],
            "high": [10.5 + i for i in range(len(stamps))],
            "low": [9.5 + i for i in range(len(stamps))],
            "close": [10.2 + i for i in range(len(stamps))],
            "volume": [1000.0 + i for i in range(len(stamps))],
        }
    )


# --------------------------------------------------------------------------- #
# pure helpers
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "std, expected",
    [
        ("SSE.600000", "SSE.600000"),
        ("SZSE.000001", "SZSE.000001"),
        ("SSE.IDX.000001", "SSE.000001"),
        ("SZSE.ETF.159915", "SZSE.159915"),
        ("CFFEX.IF.2103", "CFFEX.IF2103"),
        ("CFFEX.IF.HOT", "KQ.m@CFFEX.IF"),
        ("SHFE.rb", "SHFE.rb"),
    ],
)
def test_std_code_to_tq(load_module, tqsdk_stub, std, expected):
    module = load_module("DHTqSdk", tqsdk=tqsdk_stub())
    assert module.stdCodeToTQ(std) == expected


# --------------------------------------------------------------------------- #
# auth
# --------------------------------------------------------------------------- #
def test_auth_creates_and_closes_api(load_module, tqsdk_stub):
    stub = tqsdk_stub()
    module = load_module("DHTqSdk", tqsdk=stub)
    helper = module.DHTqSdk()

    helper.auth(username="u", password="p")

    assert helper.isAuthed is True
    assert helper.username == "u"
    assert stub.calls["TqApi"] == 1
    assert stub.calls["close"] == 1


def test_auth_is_idempotent(load_module, tqsdk_stub):
    stub = tqsdk_stub()
    module = load_module("DHTqSdk", tqsdk=stub)
    helper = module.DHTqSdk()

    helper.auth(username="u", password="p")
    helper.auth(username="other", password="other")

    assert stub.calls["TqApi"] == 1
    assert helper.username == "u"


def test_auth_requires_credentials(load_module, tqsdk_stub):
    module = load_module("DHTqSdk", tqsdk=tqsdk_stub())
    helper = module.DHTqSdk()

    with pytest.raises(KeyError):
        helper.auth()


# --------------------------------------------------------------------------- #
# code list
# --------------------------------------------------------------------------- #
def test_dmp_code_list_writes_stocks_indices_and_empty_futures(load_module, tqsdk_stub):
    quotes = {
        ("STOCK", "SSE"): ["SSE.600000"],
        ("STOCK", "SZSE"): ["SZSE.000001"],
        ("INDEX", "SSE"): ["SSE.000001"],
        ("INDEX", "SZSE"): [],
    }
    symbol_info = pd.DataFrame(
        [
            {"instrument_id": "SSE.600000", "instrument_name": "浦发银行"},
            {"instrument_id": "SZSE.000001", "instrument_name": "平安银行"},
            {"instrument_id": "SSE.000001", "instrument_name": "上证指数"},
        ]
    )
    stub = tqsdk_stub(quotes=lambda ins_class, exchange_id: quotes[(ins_class, exchange_id)], symbol_info=symbol_info)
    module = load_module("DHTqSdk", tqsdk=stub)
    helper = module.DHTqSdk()
    helper.auth(username="u", password="p")

    target = None
    import tempfile, os

    folder = tempfile.mkdtemp()
    target = os.path.join(folder, "codes.json")
    helper.dmpCodeListToFile(target)

    with open(target, encoding="utf-8") as handle:
        data = json.load(handle)

    assert data["SSE"]["600000"] == {"exchg": "SSE", "code": "600000", "name": "浦发银行", "product": "STK"}
    assert data["SZSE"]["000001"] == {"exchg": "SZSE", "code": "000001", "name": "平安银行", "product": "STK"}
    assert data["SSE"]["000001"] == {"exchg": "SSE", "code": "000001", "name": "上证指数", "product": "IDX"}
    # the futures exchanges are always present, currently empty because the helper has no futures query
    for exchg in ("SHFE", "CFFEX", "DCE", "CZCE", "INE", "GFEX"):
        assert data[exchg] == {}


def test_dmp_adj_factors_is_unsupported(load_module, tqsdk_stub, db_recorder):
    module = load_module("DHTqSdk", tqsdk=tqsdk_stub())
    helper = module.DHTqSdk()

    with pytest.raises(Exception, match="has not Adj Factors api"):
        helper.dmpAdjFactorsToFile(["SSE.600000"], "unused.json")
    with pytest.raises(Exception, match="has not Adj Factors api"):
        helper.dmpAdjFactorsToDB(db_recorder(), ["SSE.600000"])


# --------------------------------------------------------------------------- #
# bars to csv
# --------------------------------------------------------------------------- #
def test_dmp_bars_to_file_day(load_module, tqsdk_stub, epoch_ns, tmp_path):
    frames = _klines(epoch_ns, [(2024, 1, 2, 0, 0), (2024, 1, 3, 0, 0)])
    stub = tqsdk_stub(klines=lambda symbol, duration: frames)
    module = load_module("DHTqSdk", tqsdk=stub)
    helper = module.DHTqSdk()
    helper.auth(username="u", password="p")

    helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"])

    written = (tmp_path / "SSE.600000_d.csv").read_text(encoding="utf-8")
    assert written.splitlines() == [
        "date,time,open,high,low,close,volume",
        "2024-01-02,0,10.0,10.5,9.5,10.2,1000.0",
        "2024-01-03,0,11.0,11.5,10.5,11.2,1001.0",
    ]
    assert stub.calls["kline"][0]["duration_seconds"] == 86400
    assert stub.calls["kline"][0]["symbol"] == "SSE.600000"


def test_dmp_bars_to_file_min5_keeps_clock(load_module, tqsdk_stub, epoch_ns, tmp_path):
    frames = _klines(epoch_ns, [(2024, 1, 2, 9, 35)])
    stub = tqsdk_stub(klines=lambda symbol, duration: frames)
    module = load_module("DHTqSdk", tqsdk=stub)
    helper = module.DHTqSdk()
    helper.auth(username="u", password="p")

    helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"], period="min5")

    written = (tmp_path / "SSE.600000_m5.csv").read_text(encoding="utf-8")
    assert written.splitlines()[1] == "2024-01-02,09:35:00,10.0,10.5,9.5,10.2,1000.0"
    assert stub.calls["kline"][0]["duration_seconds"] == 300


def test_dmp_bars_to_file_accepts_custom_seconds(load_module, tqsdk_stub, epoch_ns, tmp_path):
    frames = _klines(epoch_ns, [(2024, 1, 2, 10, 0)])
    stub = tqsdk_stub(klines=lambda symbol, duration: frames)
    module = load_module("DHTqSdk", tqsdk=stub)
    helper = module.DHTqSdk()
    helper.auth(username="u", password="p")

    helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"], period=3600)

    assert (tmp_path / "SSE.600000_3600.csv").is_file()
    assert stub.calls["kline"][0]["duration_seconds"] == 3600


def test_dmp_bars_to_file_accepts_whole_days(load_module, tqsdk_stub, epoch_ns, tmp_path):
    frames = _klines(epoch_ns, [(2024, 1, 2, 0, 0)])
    stub = tqsdk_stub(klines=lambda symbol, duration: frames)
    module = load_module("DHTqSdk", tqsdk=stub)
    helper = module.DHTqSdk()
    helper.auth(username="u", password="p")

    helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"], period=172800)

    assert (tmp_path / "SSE.600000_172800.csv").is_file()


@pytest.mark.parametrize("period", ["min15", -5, 90000.5])
def test_dmp_bars_to_file_rejects_unrecognized_period(load_module, tqsdk_stub, tmp_path, period):
    module = load_module("DHTqSdk", tqsdk=tqsdk_stub())
    helper = module.DHTqSdk()
    helper.username, helper.password = "u", "p"

    with pytest.raises(Exception, match="Unrecognized period"):
        helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"], period=period)


def test_dmp_bars_to_file_closes_api_on_failure(load_module, tqsdk_stub, tmp_path):
    stub = tqsdk_stub(kline_error=RuntimeError("boom"))
    module = load_module("DHTqSdk", tqsdk=stub)
    helper = module.DHTqSdk()
    helper.username, helper.password = "u", "p"

    with pytest.raises(Exception, match="boom"):
        helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"])

    assert stub.calls["close"] == 1


# --------------------------------------------------------------------------- #
# bars to db
# --------------------------------------------------------------------------- #
def test_dmp_bars_to_db_day(load_module, tqsdk_stub, epoch_ns, db_recorder):
    frames = _klines(epoch_ns, [(2024, 1, 2, 0, 0)])
    stub = tqsdk_stub(klines=lambda symbol, duration: frames)
    module = load_module("DHTqSdk", tqsdk=stub)
    helper = module.DHTqSdk()
    helper.auth(username="u", password="p")
    db = db_recorder()

    helper.dmpBarsToDB(db, ["SSE.600000"])

    bars, period = db.bars[0]
    assert period == "day"
    assert bars[0]["exchange"] == "SSE"
    assert bars[0]["code"] == "600000"
    assert bars[0]["date"] == 20240102
    # the value is the session marker zero; the helper keeps it as a string on this path
    assert int(bars[0]["time"]) == 0
    assert bars[0]["close"] == 10.2
    assert bars[0]["volume"] == 1000.0


def test_dmp_bars_to_db_min5_time(load_module, tqsdk_stub, epoch_ns, db_recorder):
    frames = _klines(epoch_ns, [(2024, 1, 2, 9, 35)])
    stub = tqsdk_stub(klines=lambda symbol, duration: frames)
    module = load_module("DHTqSdk", tqsdk=stub)
    helper = module.DHTqSdk()
    helper.auth(username="u", password="p")
    db = db_recorder()

    helper.dmpBarsToDB(db, ["SSE.600000"], period="min5")

    bars, _ = db.bars[0]
    assert bars[0]["time"] == 935


def test_dmp_bars_to_db_rejects_unknown_period(load_module, tqsdk_stub, db_recorder):
    module = load_module("DHTqSdk", tqsdk=tqsdk_stub())
    helper = module.DHTqSdk()
    helper.username, helper.password = "u", "p"

    with pytest.raises(Exception, match="Unrecognized period"):
        helper.dmpBarsToDB(db_recorder(), ["SSE.600000"], period="min15")


# --------------------------------------------------------------------------- #
# bars through the ctypes callback
# --------------------------------------------------------------------------- #
def test_dmp_bars_callback_fills_buffer(load_module, tqsdk_stub, epoch_ns):
    frames = _klines(epoch_ns, [(2024, 1, 2, 0, 0), (2024, 1, 3, 0, 0)])
    stub = tqsdk_stub(klines=lambda symbol, duration: frames)
    module = load_module("DHTqSdk", tqsdk=stub)
    helper = module.DHTqSdk()
    helper.auth(username="u", password="p")
    seen = []

    def cb(exchg, code, buffer, count, period):
        seen.append((exchg, code, count, period))
        seen.append([(buffer[i].date, buffer[i].close, buffer[i].vol) for i in range(count)])

    helper.dmpBars(["SSE.600000"], cb)

    # the second argument is the full standard code on this backend, not the bare symbol
    assert seen[0] == ("SSE", "SSE.600000", 2, "day")
    assert seen[1] == [(20240102, 10.2, 1000.0), (20240103, 11.2, 1001.0)]


def test_dmp_bars_min5_encodes_date_offset(load_module, tqsdk_stub, epoch_ns):
    frames = _klines(epoch_ns, [(2024, 1, 2, 9, 35)])
    stub = tqsdk_stub(klines=lambda symbol, duration: frames)
    module = load_module("DHTqSdk", tqsdk=stub)
    helper = module.DHTqSdk()
    helper.auth(username="u", password="p")
    captured = {}

    def cb(exchg, code, buffer, count, period):
        captured["bar"] = buffer[0]

    helper.dmpBars(["SSE.600000"], cb, period="min5")

    bar = captured["bar"]
    assert bar.date == 20240102
    assert bar.time == 935 + (20240102 - 19900000) * 10000


def test_dmp_bars_closes_api_on_failure(load_module, tqsdk_stub):
    stub = tqsdk_stub(kline_error=RuntimeError("gateway down"))
    module = load_module("DHTqSdk", tqsdk=stub)
    helper = module.DHTqSdk()
    helper.username, helper.password = "u", "p"

    with pytest.raises(Exception, match="gateway down"):
        helper.dmpBars(["SSE.600000"], lambda *args: None)

    assert stub.calls["close"] == 1
