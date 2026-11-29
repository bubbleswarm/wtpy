# -*- coding: utf-8 -*-
"""Spawn-importable helpers for the WtCtaGAOptimizer / WtHftOptimizer tests.

Every function and strategy class below is defined at module level so a
multiprocessing spawn child can unpickle it by reference
(ga_hft_helpers.<name>).  Nothing here keeps a reference to an optimizer
instance, which is exactly the contract the refactored optimizers rely on.
"""

import pathlib
import time

import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]

CTA_DEPS_DIR = REPO_ROOT / "demos" / "common"
CTA_STORAGE_DIR = REPO_ROOT / "demos" / "storage"
CTA_CODE = "CFFEX.IF.HOT"
CTA_START = 201909100930
CTA_END = 201912011500

#: Copied from demos/cta_optimizer/logcfg_tpl.yaml (identical file in
#: demos/hft_optimizer); the optimizers only require the $NAME$ placeholder.
LOGCFG_TEMPLATE = """dyn_pattern:
    strategy:
        async: false
        level: debug
        sinks:
        -   filename: BtLogs/Strategy/%s.log
            pattern: '[%Y.%m.%d %H:%M:%S - %-5l] %v'
            truncate: true
            type: basic_file_sink
root:
    async: false
    level: debug
    sinks:
    -   filename: BtLogs/Runner_$NAME$.log
        pattern: '[%Y.%m.%d %H:%M:%S - %-5l] %v'
        truncate: true
        type: basic_file_sink
"""


def native_data_available():
    """True when the demo dependency files and csv bars are present."""
    needed = [
        CTA_DEPS_DIR / "commodities.json",
        CTA_DEPS_DIR / "contracts.json",
        CTA_DEPS_DIR / "holidays.json",
        CTA_DEPS_DIR / "hots.json",
        CTA_DEPS_DIR / "sessions.json",
        CTA_DEPS_DIR / "fees.json",
    ]
    if not all(path.is_file() for path in needed):
        return False
    csv_dir = CTA_STORAGE_DIR / "csv"
    return csv_dir.is_dir() and any(csv_dir.iterdir())


def write_logcfg_template(directory, filename="logcfg_tpl.yaml"):
    path = pathlib.Path(directory) / filename
    path.write_text(LOGCFG_TEMPLATE, encoding="utf-8")
    return path


def write_cta_backtest_config(directory, cfgfile="configbt.yaml", mode="csv"):
    """Write the minimal CTA backtest config pointing at the demo data."""
    config = {
        "env": {"mocker": "cta"},
        "replayer": {
            "basefiles": {
                "commodity": str(CTA_DEPS_DIR / "commodities.json"),
                "contract": str(CTA_DEPS_DIR / "contracts.json"),
                "holiday": str(CTA_DEPS_DIR / "holidays.json"),
                "hot": str(CTA_DEPS_DIR / "hots.json"),
                "session": str(CTA_DEPS_DIR / "sessions.json"),
            },
            "fees": str(CTA_DEPS_DIR / "fees.json"),
            "mode": mode,
            "path": str(CTA_STORAGE_DIR),
            "stime": CTA_START,
            "etime": CTA_END,
        },
    }
    path = pathlib.Path(directory) / cfgfile
    path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# strategies: importable by module path so a spawn child can rebuild them
# ---------------------------------------------------------------------------

from wtpy import BaseCtaStrategy, BaseHftStrategy  # noqa: E402


class MiniCtaStrategy(BaseCtaStrategy):
    """Alternates one lot long / flat so every backtest closes real trades."""

    def __init__(self, name, code=CTA_CODE, k1=0.1, k2=0.1, **kwargs):
        BaseCtaStrategy.__init__(self, name)
        self.code = code
        self.k1 = k1
        self.k2 = k2
        self.extra = kwargs
        self.calls = 0

    def on_init(self, context):
        # 订阅K线，回测引擎才会每个bar回调on_calculate并路由委托
        context.stra_get_bars(self.code, "m5", 50, isMain=True)

    def on_calculate(self, context):
        self.calls += 1
        position = context.stra_get_position(self.code)
        if position == 0:
            context.stra_enter_long(self.code, 1, "enterlong")
        elif position > 0:
            context.stra_exit_long(self.code, 1, "exitlong")


class ExplodingCtaStrategy(BaseCtaStrategy):
    """Fails inside the worker process, so the parent must propagate the error."""

    def __init__(self, name, **kwargs):
        raise ValueError("exploding strategy: %s" % (name,))


class MiniHftStrategy(BaseHftStrategy):
    """Minimal HFT strategy; only used to build payloads in these tests."""

    def __init__(self, name, code=CTA_CODE, k1=0.1, **kwargs):
        BaseHftStrategy.__init__(self, name)
        self.code = code
        self.k1 = k1

    def on_init(self, context):
        return


# ---------------------------------------------------------------------------
# module-level worker callables (never bound methods)
# ---------------------------------------------------------------------------

def payload_probe(payload):
    import os

    return {"pid": os.getpid(), "value": payload.get("value", 0) + 1, "cwd": os.getcwd()}


def payload_sleep(payload):
    import os

    time.sleep(float(payload.get("seconds", 0.05)))
    return {"pid": os.getpid(), "marker": payload.get("marker")}


def raise_payload_error(payload):
    raise ValueError(payload.get("message", "boom"))


# ---------------------------------------------------------------------------
# synthetic closes.csv / funds.csv writers for the analyzer regressions
# ---------------------------------------------------------------------------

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
    "totalprofit",
    "entertag",
    "exittag",
]

FUNDS_COLUMNS = ["date", "closeprofit", "positionprofit", "dynbalance", "fee"]

#: (opentime, closetime, profit) -- HFT engine timestamp layout
#: (YYYYMMDDHHMMSS plus microseconds).
HFT_TRADE_ROWS = [
    ("20240102093000000", "20240102093200000", 100.0),
    ("20240102093500000", "20240102093800000", 200.0),
    ("20240103093000000", "20240103093100000", -50.0),
    ("20240103094000000", "20240103094500000", -100.0),
]

#: Same trades with the CTA engine timestamp layout (YYYYMMDDHHMM).  The
#: WtHftOptimizer group path runs a CTA engine, so the analyzer must read both.
CTA_TRADE_ROWS = [
    ("202401020930", "202401020932", 100.0),
    ("202401020935", "202401020938", 200.0),
    ("202401030930", "202401030931", -50.0),
    ("202401030940", "202401030945", -100.0),
]

#: (date, closeprofit, positionprofit, dynbalance, fee); dynbalance drops on the
#: second day so the maximum drawdown is 50000 (the analyzer adds 0.1).
FUND_ROWS = [
    ("20240102", 10.0, 0.0, 1000000.0, 10.0),
    ("20240103", 5.0, 0.0, 950000.0, 12.0),
]


def write_closes_csv(directory, rows, encoding="gbk", columns=None):
    columns = list(columns or CLOSES_COLUMNS)
    path = pathlib.Path(directory) / "closes.csv"
    lines = [",".join(columns)]
    for index, (opentime, closetime, profit) in enumerate(rows):
        record = {
            "code": CTA_CODE,
            "direct": "LONG" if index % 2 == 0 else "SHORT",
            "opentime": opentime,
            "openprice": 3500.0 + index,
            "closetime": closetime,
            "closeprice": 3500.5 + index,
            "qty": 1,
            "profit": profit,
            "maxprofit": max(profit, 0.0),
            "maxloss": min(profit, 0.0),
            "totalprofit": profit,
            "entertag": "enterlong",
            "exittag": "exitlong",
        }
        lines.append(",".join(str(record[column]) for column in columns))
    path.write_text("\n".join(lines) + "\n", encoding=encoding)
    return path


def write_funds_csv(directory, rows=None, encoding="utf-8", columns=None):
    columns = list(columns or FUNDS_COLUMNS)
    rows = FUND_ROWS if rows is None else rows
    path = pathlib.Path(directory) / "funds.csv"
    lines = [",".join(columns)]
    for row in rows:
        record = dict(zip(columns, row))
        lines.append(",".join(str(record[column]) for column in columns))
    path.write_text("\n".join(lines) + "\n", encoding=encoding)
    return path


def write_synthetic_trade_outputs(output_root, strategy_name, trade_rows=None, fund_rows=None):
    """Create <output_root>/<strategy_name>/{closes,funds}.csv and return it."""
    folder = pathlib.Path(output_root) / strategy_name
    folder.mkdir(parents=True, exist_ok=True)
    write_closes_csv(folder, HFT_TRADE_ROWS if trade_rows is None else trade_rows)
    write_funds_csv(folder, fund_rows)
    return folder
# ---------------------------------------------------------------------------
# real ET_HFT tick replay helpers
#
# The bt replayer reads bin-mode ticks from
#   <storage>/his/ticks/<EXCHANGE>/<YYYYMMDD>/<code>.dsb
# while the demo data ships the raw dumps under <storage>/bin/ticks.  The helper
# below rebuilds the his/ticks layout in a temp storage root so a real ET_HFT
# backtest can replay the shipped 20210104-06 IF ticks.
# ---------------------------------------------------------------------------

HFT_CODE = CTA_CODE
HFT_START = 202101040900
HFT_END = 202101061500
HFT_TICK_DATES = ("20210104", "20210105", "20210106")
HFT_TICK_SOURCE = CTA_STORAGE_DIR / "bin" / "ticks"

#: filled by TickHftStrategy; reset with reset_tick_stats()
TICK_STATS = {"ticks": 0, "trades": []}


def reset_tick_stats():
    TICK_STATS["ticks"] = 0
    TICK_STATS["trades"] = []


def native_hft_tick_available():
    if not HFT_TICK_SOURCE.is_dir():
        return False
    return all((HFT_TICK_SOURCE / ("CFFEX.IF.HOT_tick_%s.dsb" % date)).is_file() for date in HFT_TICK_DATES)


def write_his_tick_storage(root):
    """Copy the demo tick dumps into the his/ticks layout the replayer reads."""
    storage = pathlib.Path(root) / "storage"
    target_root = storage / "his" / "ticks" / "CFFEX"
    for date in HFT_TICK_DATES:
        source = HFT_TICK_SOURCE / ("CFFEX.IF.HOT_tick_%s.dsb" % date)
        target_dir = target_root / date
        target_dir.mkdir(parents=True, exist_ok=True)
        # the replayer probes both the HOT alias and the raw contract code
        for name in ("IF_HOT.dsb", "IF2101.dsb"):
            target = target_dir / name
            if not target.is_file():
                target.write_bytes(source.read_bytes())
    return storage


def write_hft_tick_config(directory, storage_path, cfgfile="configbt.yaml"):
    config = {
        "replayer": {
            "basefiles": {
                "commodity": str(CTA_DEPS_DIR / "commodities.json"),
                "contract": str(CTA_DEPS_DIR / "contracts.json"),
                "holiday": str(CTA_DEPS_DIR / "holidays.json"),
                "hot": str(CTA_DEPS_DIR / "hots.json"),
                "session": str(CTA_DEPS_DIR / "sessions.json"),
            },
            "fees": str(CTA_DEPS_DIR / "fees.json"),
            "mode": "bin",
            "path": str(storage_path),
            "stime": HFT_START,
            "etime": HFT_END,
            "tick": True,
        },
        "env": {"mocker": "hft"},
    }
    path = pathlib.Path(directory) / cfgfile
    path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
    return path


class TickHftStrategy(BaseHftStrategy):
    """Real tick strategy: buy at the ask on tick 5, sell at the bid on tick 30."""

    def __init__(self, name, code=HFT_CODE, **kwargs):
        BaseHftStrategy.__init__(self, name)
        self.code = code

    def on_init(self, context):
        context.stra_sub_ticks(self.code)

    def on_tick(self, context, stdCode, newTick):
        if stdCode != self.code:
            return
        TICK_STATS["ticks"] += 1
        count = TICK_STATS["ticks"]
        if count == 5:
            context.stra_buy(self.code, newTick.get("ask_price_0") or newTick.get("price"), 1, "tick_in")
        elif count == 30:
            context.stra_sell(self.code, newTick.get("bid_price_0") or newTick.get("price"), 1, "tick_out")

    def on_trade(self, context, localid, stdCode, isBuy, qty, price, userTag):
        TICK_STATS["trades"].append(
            {"localid": localid, "isBuy": isBuy, "qty": qty, "price": price, "tag": userTag}
        )


def hft_task_payload(name="hft_tick_probe", storage_path=None, code=HFT_CODE):
    """Build the payload execute_task_payload expects for the real tick run."""
    return {
        "env_params": {
            "deps_dir": str(CTA_DEPS_DIR),
            "cfgfile": "configbt.yaml",
            "storage_type": "bin",
            "storage_path": str(storage_path),
            "storage": None,
        },
        "strategy_type": TickHftStrategy,
        "cpp_stra_module": None,
        "cpp_stra_type": None,
        "params": {"name": name, "start_time": HFT_START, "end_time": HFT_END, "code": code},
        "logcfg_template": LOGCFG_TEMPLATE,
        "logcfg_is_yaml": True,
    }


def execute_tick_payload_and_report(payload):
    """Spawn-safe wrapper: run the real HFT task and report tick/fill counts."""
    import importlib

    import os

    hft = importlib.import_module("wtpy.apps.WtHftOptimizer")
    reset_tick_stats()
    name = hft.execute_task_payload(payload)
    return {
        "name": name,
        "pid": os.getpid(),
        "ticks": TICK_STATS["ticks"],
        "trades": list(TICK_STATS["trades"]),
    }


# ---------------------------------------------------------------------------
# worker stand-ins for the fail-fast / large-result / engine-type tests
# ---------------------------------------------------------------------------

def big_result(payload):
    size = int(payload.get("size", 1024 * 1024))
    return {"blob": "x" * size, "size": size}


def group_worker_boom(payload):
    raise ValueError("group boom: %s" % (payload["params"][0]["name"],))


def group_worker_slow_sentinel(payload):
    """Slow sibling writes a sentinel; the failing sibling raises immediately."""
    name = payload["params"][0]["name"]
    if "boom" in name:
        raise ValueError("group boom: %s" % (name,))
    time.sleep(float(payload["params"][0].get("sleep", 3.0)))
    pathlib.Path("slow_sibling_finished.txt").write_text(name, encoding="utf-8")
    return [param["name"] for param in payload["params"]]


#: recorded by RecordedBtEngine; inspect after calling a worker directly
ENGINE_RECORDS = []


class RecordedBtEngine:
    """In-process stand-in for WtBtEngine that records the engine type and calls."""

    def __init__(self, eType=None, logCfg=None, isFile=False, outDir=None):
        self.eType = eType
        self.calls = []
        self.released = 0
        ENGINE_RECORDS.append(self)

    def init(self, *args, **kwargs):
        self.calls.append(("init",))

    def configBacktest(self, *args, **kwargs):
        self.calls.append(("configBacktest",))

    def configBTStorage(self, *args, **kwargs):
        self.calls.append(("configBTStorage",))

    def set_cta_strategy(self, stra):
        self.calls.append(("set_cta_strategy", type(stra).__name__))

    def set_hft_strategy(self, stra):
        self.calls.append(("set_hft_strategy", type(stra).__name__))

    def setExternalCtaStrategy(self, *args, **kwargs):
        self.calls.append(("setExternalCtaStrategy",))

    def setExternalHftStrategy(self, *args, **kwargs):
        self.calls.append(("setExternalHftStrategy",))

    def commitBTConfig(self):
        self.calls.append(("commitBTConfig",))

    def run_backtest(self, *args, **kwargs):
        self.calls.append(("run_backtest",))

    def release_backtest(self):
        self.released += 1
        self.calls.append(("release_backtest",))
