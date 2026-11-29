"""Offline, reproducible fixtures for the wtpy.apps.datahelper test-suite.

Every third-party market-data SDK used by the datahelper modules (baostock,
tushare, rqdatac, tqsdk) is replaced by a small fake module that returns real
pandas objects.  Nothing here touches the network, needs a token or a paid
account, and no package is installed: the fakes are injected into sys.modules
only while a datahelper module is imported, and each test gets a fresh module
object, so the tests are order independent.

Because the fakes hand back the pandas version that is actually installed, the
suite also pins down that the datahelper sources still work against the pandas
that ships today instead of the much older one they were originally written for.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

DATAHELPER_DIR = Path(__file__).resolve().parents[2] / "wtpy" / "apps" / "datahelper"

SDK_MODULES = ("baostock", "tushare", "rqdatac", "tqsdk")


# --------------------------------------------------------------------------- #
# module loading
# --------------------------------------------------------------------------- #
@contextmanager
def _stub_modules(**stubs):
    """Expose fake SDK modules to the import system for the duration of a load."""
    saved = {name: sys.modules.get(name) for name in stubs}
    try:
        for name, module in stubs.items():
            sys.modules[name] = module
        yield
    finally:
        for name, module in saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


def _load_datahelper(module_name, **stubs):
    """Import wtpy/apps/datahelper/<module_name>.py as a private module object."""
    path = DATAHELPER_DIR / (module_name + ".py")
    if not path.is_file():
        raise AssertionError("missing datahelper module: %s" % (path,))
    unique_name = "_dh_offline_%s_%d" % (module_name, id(stubs))
    spec = importlib.util.spec_from_file_location(unique_name, str(path))
    module = importlib.util.module_from_spec(spec)
    with _stub_modules(**stubs):
        spec.loader.exec_module(module)
    return module


def _local_epoch_ns(year, month, day, hour=0, minute=0):
    """Nanoseconds since epoch for a local wall clock time.

    The tqsdk helper calls datetime.fromtimestamp(ns / 1e9), i.e. it renders local
    time, so the fixtures build the nanosecond value the same way to stay
    timezone independent.
    """
    return int(datetime(year, month, day, hour, minute).timestamp()) * 1_000_000_000


class DBRecorder:
    """Stand-in for wtpy.apps.datahelper.DHDefs.DBHelper."""

    def __init__(self):
        self.bars = []
        self.factors = []
        self.init_calls = 0

    def initDB(self):
        self.init_calls += 1

    def writeBars(self, bars, period="day"):
        self.bars.append((list(bars), period))

    def writeFactors(self, factors):
        self.factors.append(factors)


# --------------------------------------------------------------------------- #
# baostock
# --------------------------------------------------------------------------- #
class BaostockResult:
    """Minimal duck-type of a baostock result set."""

    def __init__(self, fields, rows, error_code="0", error_msg=""):
        self.fields = list(fields)
        self.error_code = error_code
        self.error_msg = error_msg
        self._rows = [list(row) for row in rows]
        self._pos = 0

    def next(self):
        if self._pos >= len(self._rows):
            return False
        self._pos += 1
        return True

    def get_row_data(self):
        return list(self._rows[self._pos - 1])


def make_baostock(*, trade_dates=None, all_stock=None, adjust_factors=None, history=None,
                  history_error_code="0", adjust_error_code="0"):
    module = types.ModuleType("baostock")
    calls = {
        "login": 0,
        "query_trade_dates": 0,
        "query_all_stock": [],
        "query_stock_basic": [],
        "query_adjust_factor": [],
        "query_history": [],
    }
    module.calls = calls

    def login(*args, **kwargs):
        calls["login"] += 1
        return BaostockResult([], [])

    def query_trade_dates(*args, **kwargs):
        calls["query_trade_dates"] += 1
        rows = trade_dates
        if rows is None:
            rows = [("2024-01-02", "1"), ("2024-01-03", "1")]
        return BaostockResult(["calendar_date", "is_trading_day"], rows)

    def query_all_stock(day=None, **kwargs):
        calls["query_all_stock"].append(day)
        return BaostockResult(["code", "tradeStatus", "code_name"], all_stock or [])

    def query_stock_basic(code=None, **kwargs):
        calls["query_stock_basic"].append(code)
        return BaostockResult(["code", "code_name"], [(code, code)])

    def query_adjust_factor(code=None, start_date=None, end_date=None, **kwargs):
        calls["query_adjust_factor"].append(code)
        rows = []
        if adjust_factors is not None and adjust_error_code == "0":
            rows = adjust_factors(code)
        return BaostockResult(
            ["code", "dividOperateDate", "foreAdjustFactor", "backAdjustFactor", "adjustFactor"],
            rows,
            error_code=adjust_error_code,
            error_msg="adjust failed",
        )

    def query_history_k_data_plus(code=None, fields="", start_date=None, end_date=None,
                                  frequency=None, **kwargs):
        calls["query_history"].append(
            {"code": code, "fields": fields, "start_date": start_date,
             "end_date": end_date, "frequency": frequency}
        )
        rows = []
        if history is not None and history_error_code == "0":
            rows = history(code, frequency)
        columns = fields.split(",") if fields else []
        return BaostockResult(columns, rows, error_code=history_error_code,
                              error_msg="history failed")

    module.login = login
    module.query_trade_dates = query_trade_dates
    module.query_all_stock = query_all_stock
    module.query_stock_basic = query_stock_basic
    module.query_adjust_factor = query_adjust_factor
    module.query_history_k_data_plus = query_history_k_data_plus
    return module


# --------------------------------------------------------------------------- #
# tushare
# --------------------------------------------------------------------------- #
def make_tushare(*, stock_basic=None, index_basic=None, adj_factors=None,
                 pro_bar=None, k_data=None):
    module = types.ModuleType("tushare")
    calls = {"pro_api": [], "stock_basic": [], "index_basic": [], "adj_factor": [],
             "pro_bar": [], "get_k_data": []}
    module.calls = calls

    class _ProApi:
        def stock_basic(self, **kwargs):
            calls["stock_basic"].append(kwargs)
            if stock_basic is None:
                return pd.DataFrame(columns=["ts_code", "symbol", "name", "area",
                                             "industry", "list_date"])
            return stock_basic()

        def index_basic(self, market=None, **kwargs):
            calls["index_basic"].append(market)
            if index_basic is None:
                return pd.DataFrame(columns=["ts_code", "name"])
            return index_basic(market)

        def adj_factor(self, ts_code=None, **kwargs):
            calls["adj_factor"].append(ts_code)
            if adj_factors is None:
                return pd.DataFrame(columns=["trade_date", "adj_factor"])
            return adj_factors(ts_code)

    def pro_api(**kwargs):
        calls["pro_api"].append(kwargs)
        return _ProApi()

    def _pro_bar(api=None, ts_code=None, start_date=None, end_date=None, freq=None,
                 asset=None, **kwargs):
        calls["pro_bar"].append({"ts_code": ts_code, "start_date": start_date,
                                 "end_date": end_date, "freq": freq, "asset": asset})
        if pro_bar is None:
            return pd.DataFrame(columns=["trade_date", "open", "high", "low", "close",
                                         "vol", "amount"])
        return pro_bar(ts_code, freq, asset)

    def get_k_data(code=None, start=None, end=None, ktype=None, **kwargs):
        calls["get_k_data"].append({"code": code, "start": start, "end": end, "ktype": ktype})
        if k_data is None:
            return pd.DataFrame(columns=["date", "open", "high", "low", "close", "volume"])
        return k_data(code, ktype)

    module.pro_api = pro_api
    module.pro_bar = _pro_bar
    module.get_k_data = get_k_data
    return module


# --------------------------------------------------------------------------- #
# rqdatac
# --------------------------------------------------------------------------- #
def make_rqdatac(*, instruments=None, ex_factors=None, prices=None):
    module = types.ModuleType("rqdatac")
    calls = {"init": [], "all_instruments": [], "get_ex_factor": [], "get_price": []}
    module.calls = calls

    def init(*args, **kwargs):
        calls["init"].append({"args": args, "kwargs": kwargs})

    def all_instruments(type=None, market=None, **kwargs):
        calls["all_instruments"].append({"type": type, "market": market})
        if instruments is None:
            return pd.DataFrame(columns=["order_book_id", "exchange", "symbol"])
        return instruments(type, market)

    def get_ex_factor(order_book_ids=None, start_date=None, end_date=None, **kwargs):
        calls["get_ex_factor"].append({"order_book_ids": order_book_ids,
                                       "start_date": start_date})
        if ex_factors is None:
            return pd.DataFrame(columns=["announcement_date", "ex_cum_factor"])
        return ex_factors(order_book_ids)

    def get_price(order_book_ids=None, start_date=None, end_date=None, frequency=None,
                  adjust_type=None, expect_df=True, **kwargs):
        calls["get_price"].append({"order_book_ids": order_book_ids,
                                   "frequency": frequency,
                                   "start_date": start_date,
                                   "end_date": end_date,
                                   "adjust_type": adjust_type})
        if prices is None:
            return None
        return prices(order_book_ids, frequency)

    module.init = init
    module.all_instruments = all_instruments
    module.get_ex_factor = get_ex_factor
    module.get_price = get_price
    return module


# --------------------------------------------------------------------------- #
# tqsdk
# --------------------------------------------------------------------------- #
def make_tqsdk(*, quotes=None, symbol_info=None, klines=None, kline_error=None):
    module = types.ModuleType("tqsdk")
    calls = {"TqApi": 0, "close": 0, "query_quotes": [], "query_symbol_info": [],
             "kline": []}
    module.calls = calls

    class TqAuth:
        def __init__(self, username, password):
            self.username = username
            self.password = password

    class TqApi:
        def __init__(self, auth=None, **kwargs):
            calls["TqApi"] += 1
            self.auth = auth

        def query_quotes(self, ins_class=None, exchange_id=None):
            calls["query_quotes"].append({"ins_class": ins_class,
                                          "exchange_id": exchange_id})
            if quotes is None:
                return []
            return quotes(ins_class, exchange_id)

        def query_symbol_info(self, codes):
            calls["query_symbol_info"].append(list(codes))
            frame = symbol_info
            if frame is None:
                frame = pd.DataFrame(columns=["instrument_id", "instrument_name"])
            return frame[frame["instrument_id"].isin(list(codes))].reset_index(drop=True)

        def get_kline_data_series(self, symbol=None, duration_seconds=None, start_dt=None,
                                  end_dt=None, adj_type=None, **kwargs):
            calls["kline"].append({"symbol": symbol,
                                   "duration_seconds": duration_seconds,
                                   "start_dt": start_dt, "end_dt": end_dt,
                                   "adj_type": adj_type})
            if kline_error is not None:
                raise kline_error
            if klines is None:
                return pd.DataFrame(columns=["datetime", "open", "high", "low",
                                             "close", "volume"])
            return klines(symbol, duration_seconds)

        def close(self):
            calls["close"] += 1

    module.TqAuth = TqAuth
    module.TqApi = TqApi
    return module


# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def _purge_imported_modules():
    """Keep SDK stubs and freshly imported helpers from leaking between tests."""
    before = set(sys.modules)
    yield
    for name in set(sys.modules) - before:
        if name in SDK_MODULES or name.startswith("wtpy.apps.datahelper."):
            sys.modules.pop(name, None)


@pytest.fixture
def load_module():
    return _load_datahelper


@pytest.fixture
def epoch_ns():
    return _local_epoch_ns


@pytest.fixture
def db_recorder():
    return DBRecorder


@pytest.fixture
def baostock_stub():
    return make_baostock


@pytest.fixture
def tushare_stub():
    return make_tushare


@pytest.fixture
def rqdata_stub():
    return make_rqdatac


@pytest.fixture
def tqsdk_stub():
    return make_tqsdk
