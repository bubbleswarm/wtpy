"""Offline regression tests for wtpy.apps.datahelper.DHBaostock.

The baostock package is replaced by a fake module, so these tests are
deterministic and need no account and no network.  They pin the parts of the
helper that are pure logic (code translation, number coercion, result-set
paging, csv assembly, ctypes buffer hand-off) so a future change to Python or
pandas cannot silently break them.
"""

import importlib.util
import json
import os
import subprocess
import sys
import warnings
from datetime import datetime
from pathlib import Path

import pytest

DATAHELPER_DIR = Path(__file__).resolve().parents[2] / "wtpy" / "apps" / "datahelper"


def _is_datahelper_warning(record):
    """True when the warning came from a file under wtpy/apps/datahelper."""
    try:
        return DATAHELPER_DIR.resolve() in Path(record.filename).resolve().parents
    except (OSError, ValueError):
        return False


def test_module_import_is_clean(load_module, baostock_stub):
    """Importing the helper must not raise warnings of its own on Python 3.14.

    Warnings are attributed by origin instead of being counted blindly.  On
    Linux/CPython 3.14 the first import of wtpy.WtCoreDefs raises five ctypes
    DeprecationWarnings for packed Structures without an explicit _layout_,
    and those belong to wtpy/WtCoreDefs.py.  Counting every captured warning
    made this test depend on whether an earlier test had already imported that
    module, which is why it passed on Windows and failed on the Linux runner.
    """
    stub = baostock_stub()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        module = load_module("DHBaostock", baostock=stub)

    # the module really executed, so an empty warning list cannot pass vacuously
    assert hasattr(module, "DHBaostock")

    relevant = [w for w in caught if issubclass(w.category, (DeprecationWarning, SyntaxWarning))]
    ours = [str(w.message) for w in relevant if _is_datahelper_warning(w)]
    external = [w for w in relevant if not _is_datahelper_warning(w)]

    assert ours == [], "datahelper must not raise deprecation or syntax warnings"
    leaked = sorted({"%s:%s: %s" % (Path(w.filename).name, w.lineno, w.message) for w in external})
    assert all("WtCoreDefs.py" in line for line in leaked), leaked


def test_wtcoredefs_layout_warning_stays_outside_datahelper():
    """Python 3.14 warns about packed ctypes structures outside Windows.

    The probe runs in a fresh interpreter so the warning registry cannot hide
    the warning, and it pins the origin to wtpy/WtCoreDefs.py: this is a real
    forward-compatibility item for the wtpy core (packed Structures that do not
    set _layout_), not a datahelper regression.
    """
    repo_root = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [sys.executable, "-W", "always::DeprecationWarning", "-c", "import wtpy.WtCoreDefs"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        timeout=180,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert proc.returncode == 0, proc.stderr

    packed = [line for line in proc.stderr.splitlines() if "_pack_" in line]
    for line in packed:
        origin = line.split(":")[0].replace("\\", "/")
        assert origin.endswith("wtpy/WtCoreDefs.py"), line
        assert "/apps/" not in origin, line


def test_trans_codes_maps_exchange_prefix(load_module, baostock_stub):
    module = load_module("DHBaostock", baostock=baostock_stub())
    assert module.transCodes(["SSE.600000", "SZSE.000001"]) == ["sh.600000", "sz.000001"]
    assert module.transCodes([]) == []


@pytest.mark.parametrize(
    "raw, expected",
    [("1.5", 1.5), (" 2 ", 2.0), ("", 0.0), ("abc", 0.0), ("-3.25", -3.25)],
)
def test_to_float_coerces_defensively(load_module, baostock_stub, raw, expected):
    module = load_module("DHBaostock", baostock=baostock_stub())
    assert module.to_float(raw) == expected


def test_to_float_uses_custom_default(load_module, baostock_stub):
    module = load_module("DHBaostock", baostock=baostock_stub())
    assert module.to_float("", 1.0) == 1.0
    assert module.to_float("oops", 1.0) == 1.0


def test_auth_is_idempotent(load_module, baostock_stub):
    stub = baostock_stub()
    module = load_module("DHBaostock", baostock=stub)
    helper = module.DHBaostock()

    assert helper.isAuthed is False
    helper.auth()
    helper.auth()

    assert helper.isAuthed is True
    assert stub.calls["login"] == 1


def _code_list_stub(baostock_stub):
    return baostock_stub(
        trade_dates=[("2024-01-02", "1"), ("2024-01-03", "1"), ("2024-01-04", "1")],
        all_stock=[
            ("sh.600000", "1", "浦发银行"),
            ("sh.000001", "1", "上证指数"),
            ("sh.510300", "1", "沪深300ETF"),
            ("sh.100001", "1", "国债"),
            ("sz.000001", "1", "平安银行"),
            ("sz.399001", "1", "深证成指"),
            ("sz.159915", "1", "创业板ETF"),
            ("sz.900001", "1", "B股"),
            ("sh.600001", "0", "停牌"),
            ("sh.600002", "1", ""),
        ],
    )


def test_dmp_code_list_classifies_products(load_module, baostock_stub, tmp_path):
    stub = _code_list_stub(baostock_stub)
    module = load_module("DHBaostock", baostock=stub)
    helper = module.DHBaostock()

    target = tmp_path / "codes.json"
    helper.dmpCodeListToFile(str(target))

    stocks = json.loads(target.read_text(encoding="utf-8"))
    assert set(stocks) == {"SSE", "SZSE"}

    assert stocks["SSE"]["600000"]["product"] == "STK"
    assert stocks["SSE"]["000001"]["product"] == "IDX"
    assert stocks["SSE"]["510300"]["product"] == "ETF"
    assert stocks["SSE"]["100001"]["product"] == "ETFO"
    assert stocks["SZSE"]["000001"]["product"] == "STK"
    assert stocks["SZSE"]["399001"]["product"] == "IDX"
    assert stocks["SZSE"]["159915"]["product"] == "ETF"
    assert stocks["SZSE"]["900001"]["product"] == "ETFO"

    assert stocks["SSE"]["600000"]["name"] == "浦发银行"
    assert stocks["SSE"]["600000"]["exchg"] == "SSE"
    assert stocks["SZSE"]["000001"]["exchg"] == "SZSE"

    # suspended symbols and symbols without a name are dropped
    assert "600001" not in stocks["SSE"]
    assert "600002" not in stocks["SSE"]


def test_dmp_code_list_uses_previous_trading_day(load_module, baostock_stub, tmp_path):
    stub = _code_list_stub(baostock_stub)
    module = load_module("DHBaostock", baostock=stub)
    helper = module.DHBaostock()

    helper.dmpCodeListToFile(str(tmp_path / "codes.json"))

    # the newest calendar row is the current day, the previous row is a settled session
    assert stub.calls["query_all_stock"] == ["2024-01-03"]


def test_dmp_adj_factors_groups_by_exchange(load_module, baostock_stub, tmp_path):
    factors = {
        "sh.600000": [("sh.600000", "2024-01-02", "1.0", "1.0", "1.0")],
        "sz.000001": [
            ("sz.000001", "2023-06-01", "1.0", "1.0", "2.5"),
            ("sz.000001", "2024-01-02", "1.0", "1.0", ""),
        ],
    }
    stub = baostock_stub(adjust_factors=lambda code: factors[code])
    module = load_module("DHBaostock", baostock=stub)
    helper = module.DHBaostock()

    target = tmp_path / "factors.json"
    helper.dmpAdjFactorsToFile(["SSE.600000", "SZSE.000001"], str(target))

    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["SSE"]["600000"] == [{"date": 20240102, "factor": 1.0}]
    # a blank factor falls back to 1.0
    assert data["SZSE"]["000001"] == [
        {"date": 20230601, "factor": 2.5},
        {"date": 20240102, "factor": 1.0},
    ]


def test_dmp_code_list_file_is_utf8(load_module, baostock_stub, tmp_path):
    """The code list must be utf-8 on every platform, not the locale codec."""
    stub = _code_list_stub(baostock_stub)
    module = load_module("DHBaostock", baostock=stub)
    helper = module.DHBaostock()

    target = tmp_path / "codes.json"
    helper.dmpCodeListToFile(str(target))

    text = target.read_text(encoding="utf-8")  # raises if the writer used gbk/cp1252
    assert json.loads(text)["SSE"]["600000"]["name"] == "浦发银行"

    raw = target.read_bytes()
    assert "浦发银行".encode("utf-8") in raw
    assert "浦发银行".encode("gbk") not in raw


def test_dmp_adj_factors_error_keeps_empty_entry(load_module, baostock_stub, tmp_path):
    stub = baostock_stub(adjust_error_code="10001", adjust_factors=lambda code: [])
    module = load_module("DHBaostock", baostock=stub)
    helper = module.DHBaostock()

    target = tmp_path / "factors.json"
    helper.dmpAdjFactorsToFile(["SSE.600000"], str(target))

    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["SSE"]["600000"] == []


def _day_row(date="2024-01-02"):
    return [date, "10.0", "10.5", "9.8", "10.2", "1000", "10200"]


def _min5_row(date="2024-01-02", stamp="20240102093500000"):
    return [date, stamp, "10.0", "10.5", "9.8", "10.2", "1000", "10200"]


def test_dmp_bars_to_file_day(load_module, baostock_stub, tmp_path):
    stub = baostock_stub(history=lambda code, freq: [_day_row(), _day_row("2024-01-03")])
    module = load_module("DHBaostock", baostock=stub)
    helper = module.DHBaostock()

    helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"])

    written = (tmp_path / "SSE.600000_d.csv").read_text(encoding="utf-8")
    assert written.splitlines() == [
        "date,time,open,high,low,close,volume,turnover",
        "2024-01-02,0,10.0,10.5,9.8,10.2,1000,10200",
        "2024-01-03,0,10.0,10.5,9.8,10.2,1000,10200",
    ]


def test_dmp_bars_to_file_min5_formats_clock(load_module, baostock_stub, tmp_path):
    stub = baostock_stub(history=lambda code, freq: [_min5_row()])
    module = load_module("DHBaostock", baostock=stub)
    helper = module.DHBaostock()

    helper.dmpBarsToFile(str(tmp_path), ["SZSE.000001"], period="min5")

    written = (tmp_path / "SZSE.000001_m5.csv").read_text(encoding="utf-8")
    assert written.splitlines()[1] == "2024-01-02,09:35:00,10.0,10.5,9.8,10.2,1000,10200"


def test_dmp_bars_to_file_rejects_unknown_period(load_module, baostock_stub, tmp_path):
    module = load_module("DHBaostock", baostock=baostock_stub())
    helper = module.DHBaostock()

    with pytest.raises(Exception, match="only bars of frequency day and min5"):
        helper.dmpBarsToFile(str(tmp_path), ["SSE.600000"], period="min1")


def test_dmp_bars_to_db_writes_numeric_bars(load_module, baostock_stub, db_recorder):
    stub = baostock_stub(history=lambda code, freq: [_day_row()])
    module = load_module("DHBaostock", baostock=stub)
    helper = module.DHBaostock()
    db = db_recorder()

    helper.dmpBarsToDB(db, ["SSE.600000"])

    assert len(db.bars) == 1
    bars, period = db.bars[0]
    assert period == "day"
    assert bars == [
        {
            "exchange": "SSE",
            "code": "600000",
            "date": 20240102,
            "time": 0,
            "open": 10.0,
            "high": 10.5,
            "low": 9.8,
            "close": 10.2,
            "volume": 1000.0,
            "turnover": 10200.0,
        }
    ]


def test_dmp_bars_to_db_min5_offset(load_module, baostock_stub, db_recorder):
    stub = baostock_stub(history=lambda code, freq: [_min5_row()])
    module = load_module("DHBaostock", baostock=stub)
    helper = module.DHBaostock()
    db = db_recorder()

    helper.dmpBarsToDB(db, ["SSE.600000"], period="min5")

    bars, period = db.bars[0]
    assert period == "min5"
    assert bars[0]["time"] == 935
    assert bars[0]["open"] == 10.0
    assert bars[0]["turnover"] == 10200.0


def test_dmp_bars_callback_gets_ctypes_buffer(load_module, baostock_stub):
    stub = baostock_stub(history=lambda code, freq: [_day_row(), _day_row("2024-01-03")])
    module = load_module("DHBaostock", baostock=stub)
    helper = module.DHBaostock()
    seen = []

    def cb(exchg, code, buffer, count, period):
        seen.append((exchg, code, count, period, [buffer[i].date for i in range(count)]))

    helper.dmpBars(["SSE.600000"], cb)

    assert seen == [("SSE", "600000", 2, "day", [20240102, 20240103])]


def test_dmp_bars_min5_time_encodes_date_offset(load_module, baostock_stub):
    stub = baostock_stub(history=lambda code, freq: [_min5_row()])
    module = load_module("DHBaostock", baostock=stub)
    helper = module.DHBaostock()
    captured = {}

    def cb(exchg, code, buffer, count, period):
        captured["bar"] = buffer[0]

    helper.dmpBars(["SSE.600000"], cb, period="min5")

    bar = captured["bar"]
    assert bar.date == 20240102
    assert bar.time == 935 + (20240102 - 19900000) * 10000
    assert bar.close == 10.2
    assert bar.vol == 1000.0
    assert bar.money == 10200.0


def test_dmp_bars_error_result_invokes_nothing(load_module, baostock_stub):
    stub = baostock_stub(history_error_code="10002", history=lambda code, freq: [])
    module = load_module("DHBaostock", baostock=stub)
    helper = module.DHBaostock()
    calls = []

    helper.dmpBars(["SSE.600000"], lambda *args: calls.append(args))

    assert calls == []


def test_dmp_bars_empty_result_reports_zero(load_module, baostock_stub):
    stub = baostock_stub(history=lambda code, freq: [])
    module = load_module("DHBaostock", baostock=stub)
    helper = module.DHBaostock()
    counts = []

    helper.dmpBars(["SSE.600000"], lambda exchg, code, buffer, count, period: counts.append(count))

    assert counts == [0]
