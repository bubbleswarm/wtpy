"""Utilities shared by the offline CTA optimizer regression suite.

spawn workers start a fresh interpreter and re-import this module by name, so
every strategy class that may cross a process boundary has to live at module
level here (or in another importable module such as DualThrust).
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEMOS_DIR = REPO_ROOT / "demos"
DEMO_COMMON_DIR = DEMOS_DIR / "common"
DEMO_STORAGE_DIR = DEMOS_DIR / "storage"
DEMO_STRATEGIES_DIR = DEMOS_DIR / "Strategies"

for _path in (str(DEMO_STRATEGIES_DIR), str(REPO_ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from wtpy import BaseCtaStrategy

BACKTEST_CODE = "CFFEX.IF.HOT"
BACKTEST_START = 201909100930
BACKTEST_END = 201909181500
REPLAY_START = 201909100900
REPLAY_END = 201909201500


def native_backtest_available():
    """Probe whether the native backtest library can be loaded at all.

    Returns (available, reason); the reason is only meaningful when the library
    is missing, which happens on platforms the wheel was not built for.
    """
    try:
        import wtpy
        from wtpy.wrapper.PlatformHelper import PlatformHelper as ph

        module_name = ph.getModule("WtBtPorter")
        library = os.path.join(os.path.dirname(wtpy.__file__), "wrapper", module_name)
        if not os.path.exists(library):
            return False, f"{library} does not exist"
        ctypes.cdll.LoadLibrary(library)
    except Exception as exc:  # pragma: no cover - depends on the host build
        return False, f"{type(exc).__name__}: {exc}"
    return True, ""


def load_demo_strategy():
    """Import the module-level demo CTA strategy used by the real runs."""
    from DualThrust import StraDualThrust

    return StraDualThrust


class StraBoom(BaseCtaStrategy):
    """Module-level strategy that always fails during construction."""

    def __init__(self, name: str, **kwargs):
        super().__init__(name)
        raise RuntimeError("boom: strategy init failed")


class StraFailFast(BaseCtaStrategy):
    """Fails for one parameter group and keeps sibling workers busy.

    Used to prove a crashing worker immediately terminates workers that are
    still inside the native engine instead of waiting for them.
    """

    SLOW_SECONDS = 30.0

    def __init__(self, name: str, code: str = None, barCnt: int = 50, period: str = "m5",
                 days: int = 30, k1: float = 0.0, k2: float = 0.0, **kwargs):
        super().__init__(name)
        if k1 < 0.35:
            raise RuntimeError("boom: 快速失败的参数组")
        self._busy = True

    def on_init(self):
        if self._busy:
            time.sleep(self.SLOW_SECONDS)


class RecordingNotifier:
    """Notifier double: records lifecycle callbacks and can raise on demand."""

    def __init__(self, fail_on_state: bool = False):
        self.fail_on_state = fail_on_state
        self.started = None
        self.states = []
        self.stopped = None

    def on_start(self, pgroups: int):
        self.started = pgroups

    def on_state(self, pgroups: int, done: int, progress: float, elapse: float):
        self.states.append((pgroups, done, progress, elapse))
        if self.fail_on_state:
            raise RuntimeError("notifier boom")

    def on_stop(self, pgroups: int, elapse: float):
        self.stopped = (pgroups, elapse)


def build_env_cfg():
    """Replayer config equivalent to demos/cta_optimizer/configbt.yaml."""
    return {
        "replayer": {
            "mode": "csv",
            "path": str(DEMO_STORAGE_DIR) + os.sep,
            "basefiles": {},
            "stime": REPLAY_START,
            "etime": REPLAY_END,
        },
        "env": {"mocker": "cta"},
    }


def write_demo_config_files(target_dir):
    """Write demo-style configbt.yaml + logcfg_tpl.yaml with absolute paths.

    Mirrors demos/cta_optimizer but points the replayer at the bundled data with
    absolute paths so the files can live in a temporary working directory.
    """
    from pathlib import Path

    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)

    config = {
        "replayer": {
            "basefiles": {
                "commodity": str(DEMO_COMMON_DIR / "commodities.json"),
                "contract": str(DEMO_COMMON_DIR / "contracts.json"),
                "holiday": str(DEMO_COMMON_DIR / "holidays.json"),
                "hot": str(DEMO_COMMON_DIR / "hots.json"),
                "session": str(DEMO_COMMON_DIR / "sessions.json"),
                "utf-8": True,
            },
            "mode": "csv",
            "path": str(DEMO_STORAGE_DIR) + os.sep,
            "stime": REPLAY_START,
            "etime": REPLAY_END,
        },
        "env": {"mocker": "cta"},
    }
    import yaml

    (target / "configbt.yaml").write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
    (target / "logcfg_tpl.yaml").write_text(
        "root:\n"
        "    async: false\n"
        "    level: info\n"
        "    sinks:\n"
        "    -   filename: BtLogs/Runner_$NAME$.log\n"
        "        pattern: '[%Y.%m.%d %H:%M:%S - %-5l] %v'\n"
        "        truncate: true\n"
        "        type: basic_file_sink\n",
        encoding="utf-8",
    )


def make_optimizer(strategy_type=None, worker_num: int = 1, notifier=None,
                   prefix: str = "SA4_", params=None, single_group: bool = False,
                   iscfgfile: bool = False, cfgfile: str = "configbt.yaml", k1_list=None):
    """Build an optimizer over the demo data; k1 yields two groups by default."""
    from wtpy.apps import WtCtaOptimizer

    if strategy_type is None:
        strategy_type = load_demo_strategy()

    optimizer = WtCtaOptimizer(worker_num=worker_num, notifier=notifier)
    optimizer.set_strategy(strategy_type, prefix)

    fixed = {
        "barCnt": 50,
        "period": "m5",
        "days": 30,
        "code": BACKTEST_CODE,
        "k2": 0.4,
    }
    for name, value in fixed.items():
        optimizer.add_fixed_param(name, value)

    if params is None:
        if k1_list is not None:
            optimizer.add_listed_param("k1", k1_list)
        elif single_group:
            optimizer.add_listed_param("k1", [0.3])
        else:
            optimizer.add_mutable_param("k1", 0.3, 0.4, 0.1, ndigits=2)
    else:
        for name, value in params.items():
            optimizer.add_fixed_param(name, value)

    optimizer.config_backtest_env(
        deps_dir=str(DEMO_COMMON_DIR),
        cfgfile=cfgfile if iscfgfile else build_env_cfg(),
        storage_type="csv",
        storage_path=str(DEMO_STORAGE_DIR) + os.sep,
        storage=None,
        commfile="commodities.json",
        contractfile="contracts.json",
        sessionfile="sessions.json",
        holidayfile="holidays.json",
        hotfile="hots.json",
        iscfgfile=iscfgfile,
    )
    optimizer.config_backtest_time(BACKTEST_START, BACKTEST_END)
    return optimizer


def spawn_child_probe(strategy_ref, queue) -> None:
    """Module-level spawn target: load a strategy by reference in a fresh process."""
    import multiprocessing

    from wtpy.apps.WtCtaOptimizer import load_strategy

    try:
        strategy = load_strategy(strategy_ref)
        queue.put({
            "pid": os.getpid(),
            "module": strategy.__module__,
            "qualname": strategy.__qualname__,
            "start_method": multiprocessing.get_start_method(),
        })
    except Exception as exc:  # pragma: no cover - reported through the queue
        queue.put({"error": f"{type(exc).__name__}: {exc}"})


def failing_child(exit_code: int = 3):
    """Spawn target that exits non-zero shortly after it starts."""
    time.sleep(0.5)
    raise SystemExit(exit_code)


def long_running_child(seconds: float = 30.0):
    """Spawn target that would keep running far longer than fail-fast allows."""
    time.sleep(seconds)


def recording_task_group(payload):
    """Module-level spawn target for wiring tests: records group -> parameters."""
    names = [param.get("name") for param in payload.get("params") or []]
    records = payload.get("records")
    if records is not None:
        records.append({"group": payload.get("group_name"), "names": names})

    counter = payload.get("counter")
    if counter is not None:
        for _ in names:
            counter.value += 1


def worker_children():
    """Names of live Worker[x] / manager children of this process."""
    import multiprocessing

    return [
        child.name
        for child in multiprocessing.active_children()
        if child.name.startswith("Worker[") or child.name.startswith("SyncManager")
    ]


def wait_for_no_worker_children(timeout: float = 20.0):
    """Poll until no worker/manager child is left; returns the leftovers."""
    deadline = time.time() + timeout
    leftovers = worker_children()
    while leftovers and time.time() < deadline:
        time.sleep(0.1)
        leftovers = worker_children()
    return leftovers


def read_summary_rows(path):
    """Read the optimizer summary CSV as dict rows (it is written as utf-8-sig)."""
    import csv

    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))
