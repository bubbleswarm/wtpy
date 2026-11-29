# -*- coding: utf-8 -*-
"""Module-level helpers for the independent GA/HFT review suite.

Everything here is importable by module name so a multiprocessing spawn child
can unpickle it by reference.
"""

import os
import pickle
import time

import wtpy as _wtpy


def unpickle_and_call(payload):
    """Unpickle a callable payload in a spawn child and call it."""
    blob = payload["blob"] if isinstance(payload, dict) else payload
    try:
        func = pickle.loads(blob)
    except BaseException as error:  # noqa: BLE001
        return ("unpickle_error", type(error).__name__, str(error)[:300])
    try:
        return ("ok", func({"x": 1}))
    except BaseException as error:  # noqa: BLE001
        return ("call_error", type(error).__name__, str(error)[:300])


def big_result(payload):
    """Return a payload larger than the OS pipe buffer."""
    return {"blob": "x" * int(payload.get("size", 2 * 1024 * 1024))}


def sleep_then_return(payload):
    time.sleep(float(payload.get("seconds", 0.0)))
    return payload.get("tag")


class TickHftStrategy(_wtpy.BaseHftStrategy):
    """Python HFT tick strategy that forces a couple of round trips."""

    def __init__(self, name, code="CFFEX.IF.HOT", **kwargs):
        _wtpy.BaseHftStrategy.__init__(self, name)
        self.code = code
        self.ticks = 0

    def on_init(self, context):
        context.stra_sub_ticks(self.code)

    def on_tick(self, context, stdCode, newTick):
        if stdCode != self.code:
            return
        self.ticks += 1
        if self.ticks == 5:
            context.stra_buy(self.code, newTick.get("ask_price_0") or newTick.get("price", 0.0), 1, "probe_in")
        elif self.ticks == 20:
            context.stra_sell(self.code, newTick.get("bid_price_0") or newTick.get("price", 0.0), 1, "probe_out")


class ReviewHftStrategy:
    """A Python HFT strategy placeholder (importable by module name)."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs


def group_worker(payload):
    """Stand-in for execute_task_group_payload used by the fail-fast probe."""
    name = payload["params"][0]["name"]
    if "boom" in name:
        raise ValueError("group boom: %s" % (name,))
    if "slow" in name:
        time.sleep(float(payload["params"][0].get("sleep", 2.0)))
    return [param["name"] for param in payload["params"]]


def fail_fast_probe(payload):
    raise RuntimeError(payload.get("message", "boom"))


class RecordedEngine:
    """Stand-in for WtBtEngine that records how the optimizer configures it."""

    instances = []

    def __init__(self, eType=None, logCfg=None, isFile=False):
        self.eType = eType
        self.logCfg = logCfg
        self.isFile = isFile
        self.calls = []
        self.released = 0
        RecordedEngine.instances.append(self)

    def init(self, deps_dir, cfgfile):
        self.calls.append(("init", deps_dir, cfgfile))

    def configBacktest(self, start, end):
        self.calls.append(("configBacktest", start, end))

    def configBTStorage(self, mode=None, path=None, storage=None):
        self.calls.append(("configBTStorage", mode, path, storage))

    def set_cta_strategy(self, stra):
        self.calls.append(("set_cta_strategy", type(stra).__name__))

    def set_hft_strategy(self, stra):
        self.calls.append(("set_hft_strategy", type(stra).__name__))

    def setExternalCtaStrategy(self, *args):
        self.calls.append(("setExternalCtaStrategy",) + args)

    def setExternalHftStrategy(self, *args):
        self.calls.append(("setExternalHftStrategy",) + args)

    def commitBTConfig(self):
        self.calls.append(("commitBTConfig",))

    def run_backtest(self):
        self.calls.append(("run_backtest",))

    def release_backtest(self):
        self.released += 1
        self.calls.append(("release_backtest",))

# ---------------------------------------------------------------------------
# independent config/logcfg writers and group-worker stand-ins
# ---------------------------------------------------------------------------
import json
import pathlib

COMMON_DEPS = pathlib.Path(__file__).resolve().parents[2] / "demos" / "common"
STORAGE_DIR = pathlib.Path(__file__).resolve().parents[2] / "demos" / "storage"
CTA_CODE = "CFFEX.IF.HOT"

LOGCFG_TEMPLATE = """root:
    async: false
    level: debug
    sinks:
    -   filename: BtLogs/Runner_$NAME$.log
        pattern: '[%Y.%m.%d %H:%M:%S - %-5l] %v'
        truncate: true
        type: basic_file_sink
"""


def native_cta_data_available():
    needed = ["commodities.json", "contracts.json", "holidays.json", "hots.json", "sessions.json", "fees.json"]
    if not all((COMMON_DEPS / name).is_file() for name in needed):
        return False
    csv_dir = STORAGE_DIR / "csv"
    return csv_dir.is_dir() and any(csv_dir.glob("*.csv"))


def native_hft_tick_available():
    return any((STORAGE_DIR / "bin" / "ticks").glob("*_tick_*.dsb"))


def write_logcfg_template(directory, filename="logcfg_tpl.yaml"):
    path = pathlib.Path(directory) / filename
    path.write_text(LOGCFG_TEMPLATE, encoding="utf-8")
    return path


def _write_config(directory, text, cfgfile="configbt.yaml"):
    path = pathlib.Path(directory) / cfgfile
    path.write_text(text, encoding="utf-8")
    return path


def write_cta_backtest_config(directory, cfgfile="configbt.yaml"):
    text = """replayer:
    basefiles:
        commodity: {deps}/commodities.json
        contract: {deps}/contracts.json
        holiday: {deps}/holidays.json
        hot: {deps}/hots.json
        session: {deps}/sessions.json
    fees: {deps}/fees.json
    mode: csv
    path: {storage}
    stime: 201909100930
    etime: 201912011500
env:
    mocker: cta
""".format(deps=COMMON_DEPS.as_posix(), storage=STORAGE_DIR.as_posix())
    return _write_config(directory, text, cfgfile)


def write_hft_bin_backtest_config(directory, cfgfile="configbt.yaml"):
    text = """replayer:
    basefiles:
        commodity: {deps}/commodities.json
        contract: {deps}/contracts.json
        holiday: {deps}/holidays.json
        hot: {deps}/hots.json
        session: {deps}/sessions.json
    fees: {deps}/fees.json
    mode: bin
    path: {storage}
    stime: 202101040900
    etime: 202101061500
    tick: true
env:
    mocker: hft
""".format(deps=COMMON_DEPS.as_posix(), storage=STORAGE_DIR.as_posix())
    return _write_config(directory, text, cfgfile)


def group_worker(payload):
    """Stand-in for execute_task_group_payload.

    The generated strategy name selects the behaviour so one module-level
    function can be a fast failure, a slow success or a plain worker.
    """
    name = payload["params"][0]["name"]
    if "boom" in name:
        raise ValueError("group boom: %s" % (name,))
    if "slow" in name:
        time.sleep(float(payload["params"][0].get("sleep", 1.5)))
    return [param["name"] for param in payload["params"]]


def group_worker_writing_outputs(payload):
    """Group worker that also writes the summary.json files go() aggregates."""
    names = []
    for param in payload["params"]:
        name = param["name"]
        folder = pathlib.Path("outputs_bt") / name
        folder.mkdir(parents=True, exist_ok=True)
        summary = {"name": name, "总交易次数": 1, "胜率": 50.0}
        (folder / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
        names.append(name)
    return names


def write_synthetic_trades(output_root, strategy_name, trade_rows, fund_rows):
    folder = pathlib.Path(output_root) / strategy_name
    folder.mkdir(parents=True, exist_ok=True)
    lines = ["code,direct,opentime,openprice,closetime,closeprice,qty,profit,maxprofit,maxloss,totalprofit,entertag,exittag"]
    for index, (opentime, closetime, profit) in enumerate(trade_rows):
        lines.append(",".join(str(item) for item in (
            CTA_CODE, "LONG" if index % 2 == 0 else "SHORT", opentime, 3500.0 + index,
            closetime, 3500.5 + index, 1, profit, max(profit, 0.0), min(profit, 0.0),
            profit, "enterlong", "exitlong")))
    text = "\n".join(lines) + "\n"
    (folder / "closes.csv").write_text(text, encoding="gbk")
    funds = ["date,closeprofit,positionprofit,dynbalance,fee"]
    for row in fund_rows:
        funds.append(",".join(str(item) for item in row))
    text = "\n".join(funds) + "\n"
    (folder / "funds.csv").write_text(text, encoding="utf-8")
    return folder


# ---------------------------------------------------------------------------
# CTA strategies and a sentinel group worker for the review tests
# ---------------------------------------------------------------------------

class MiniCtaStrategy(_wtpy.BaseCtaStrategy):
    """Alternates one lot long / flat so a backtest closes real trades."""

    def __init__(self, name, code=CTA_CODE, **kwargs):
        _wtpy.BaseCtaStrategy.__init__(self, name)
        self.code = code

    def on_init(self, context):
        context.stra_get_bars(self.code, "m5", 50, isMain=True)

    def on_calculate(self, context):
        position = context.stra_get_position(self.code)
        if position == 0:
            context.stra_enter_long(self.code, 1, "enterlong")
        elif position > 0:
            context.stra_exit_long(self.code, 1, "exitlong")


class ExplodingCtaStrategy(_wtpy.BaseCtaStrategy):
    """Fails inside the worker process so the parent must propagate the error."""

    def __init__(self, name, **kwargs):
        raise ValueError("exploding strategy: %s" % (name,))


# ---------------------------------------------------------------------------
# independent real-tick replay helpers (his/ticks layout rebuilt from the dumps)
# ---------------------------------------------------------------------------
HFT_TICK_SOURCE = STORAGE_DIR / "bin" / "ticks"
HFT_TICK_DATES = ("20210104", "20210105", "20210106")
HFT_START = 202101040900
HFT_END = 202101061500

#: filled by ProbeTickStrategy inside whichever process runs the engine
PROBE_STATS = {"ticks": 0, "trades": []}


def native_real_tick_available():
    return all((HFT_TICK_SOURCE / ("CFFEX.IF.HOT_tick_%s.dsb" % date)).is_file() for date in HFT_TICK_DATES)


def write_his_tick_storage_for_review(root):
    """Rebuild <storage>/his/ticks/CFFEX/<date>/<code>.dsb from the shipped dumps."""
    storage = pathlib.Path(root) / "storage"
    for date in HFT_TICK_DATES:
        source = HFT_TICK_SOURCE / ("CFFEX.IF.HOT_tick_%s.dsb" % date)
        target_dir = storage / "his" / "ticks" / "CFFEX" / date
        target_dir.mkdir(parents=True, exist_ok=True)
        for alias in ("IF_HOT.dsb", "IF2101.dsb"):
            (target_dir / alias).write_bytes(source.read_bytes())
    return storage


def write_his_tick_backtest_config(directory, storage_path, cfgfile="configbt.yaml"):
    text = """replayer:
    basefiles:
        commodity: {deps}/commodities.json
        contract: {deps}/contracts.json
        holiday: {deps}/holidays.json
        hot: {deps}/hots.json
        session: {deps}/sessions.json
    fees: {deps}/fees.json
    mode: bin
    path: {storage}
    stime: 202101040900
    etime: 202101061500
    tick: true
env:
    mocker: hft
""".format(deps=COMMON_DEPS.as_posix(), storage=pathlib.Path(storage_path).as_posix())
    return _write_config(directory, text, cfgfile)


class ProbeTickStrategy(_wtpy.BaseHftStrategy):
    """Buy at the ask on tick 5, sell at the bid on tick 30, record every fill."""

    def __init__(self, name, code=CTA_CODE, **kwargs):
        _wtpy.BaseHftStrategy.__init__(self, name)
        self.code = code

    def on_init(self, context):
        context.stra_sub_ticks(self.code)

    def on_tick(self, context, stdCode, newTick):
        if stdCode != self.code:
            return
        PROBE_STATS["ticks"] += 1
        count = PROBE_STATS["ticks"]
        if count == 5:
            context.stra_buy(self.code, newTick.get("ask_price_0") or newTick.get("price"), 1, "probe_in")
        elif count == 30:
            context.stra_sell(self.code, newTick.get("bid_price_0") or newTick.get("price"), 1, "probe_out")

    def on_trade(self, context, localid, stdCode, isBuy, qty, price, userTag):
        PROBE_STATS["trades"].append(
            {"localid": localid, "isBuy": bool(isBuy), "qty": qty, "price": price, "tag": userTag}
        )


def hft_real_tick_payload(storage_path, name):
    return {
        "env_params": {"deps_dir": str(COMMON_DEPS), "cfgfile": "configbt.yaml",
                       "storage_type": "bin", "storage_path": str(storage_path), "storage": None},
        "strategy_type": ProbeTickStrategy,
        "cpp_stra_module": None,
        "cpp_stra_type": None,
        "params": {"name": name, "start_time": HFT_START, "end_time": HFT_END, "code": CTA_CODE},
        "logcfg_template": LOGCFG_TEMPLATE,
        "logcfg_is_yaml": True,
    }


def run_real_tick_task(payload):
    """Spawn-safe: run one real ET_HFT task and report ticks and fills."""
    import importlib
    import os

    hft = importlib.import_module("wtpy.apps.WtHftOptimizer")
    PROBE_STATS["ticks"] = 0
    PROBE_STATS["trades"] = []
    name = hft.execute_task_payload(payload)
    return {"name": name, "pid": os.getpid(), "ticks": PROBE_STATS["ticks"],
            "trades": list(PROBE_STATS["trades"])}


# ---------------------------------------------------------------------------
# helpers for the explicit _process_map tests (module level, spawn importable)
# ---------------------------------------------------------------------------

def echo_task(item):
    """Return the value after an optional sleep; used for ordering/concurrency."""
    time.sleep(float(item.get("sleep", 0.0)))
    return {"value": item.get("value"), "pid": os.getpid()}


def timed_task(item):
    """Append start/end markers with timestamps so the parent can measure overlap."""
    path = item["path"]
    pid = os.getpid()
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("start %.6f %d\n" % (time.time(), pid))
    time.sleep(float(item.get("sleep", 0.2)))
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("end %.6f %d\n" % (time.time(), pid))
    return pid


def fail_on_item(item):
    """Raise on demand so the parent can check exception propagation and notes."""
    if item.get("fail"):
        raise ValueError("map boom: %s" % (item.get("value"),))
    time.sleep(float(item.get("sleep", 0.0)))
    return item.get("value")


def unpicklable_error_task(item):
    """Raise an exception whose args cannot be pickled (diagnostics gap probe)."""
    raise ValueError("unpicklable boom", lambda: None)


def exit_task(item):
    """Die without sending a message (the parent must raise, not hang)."""
    os._exit(int(item.get("code", 3)))


def group_worker_sentinel(payload):
    """Slow sibling writes a sentinel; the failing sibling raises immediately."""
    name = payload["params"][0]["name"]
    if "boom" in name:
        raise ValueError("group boom: %s" % (name,))
    time.sleep(float(payload["params"][0].get("sleep", 1.5)))
    pathlib.Path("slow_sibling_finished.txt").write_text(name, encoding="utf-8")
    return [param["name"] for param in payload["params"]]


