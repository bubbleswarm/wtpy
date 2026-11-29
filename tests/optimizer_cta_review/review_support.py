"""Support code for the independent CTA-optimizer review suite.

Module import must stay cheap and side-effect free: spawn workers re-import
this module by name to resolve the replacement worker entry
(logging_task_group), so nothing here may start a native engine, touch the
filesystem or import wtpy at import time.
"""

from __future__ import annotations

import json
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

MODULE_NAME = "wtpy.apps.WtCtaOptimizer"

BACKTEST_CODE = "CFFEX.IF.HOT"
BACKTEST_START = 201909100930
BACKTEST_END = 201909181500
REPLAY_START = 201909100900
REPLAY_END = 201909201500


def optimizer_module():
    """Return the optimizer module (wtpy.apps shadows the name with the class)."""
    import importlib

    return importlib.import_module(MODULE_NAME)


def native_backtest_available():
    """Probe whether the native backtest library can be loaded at all."""
    try:
        import ctypes

        import wtpy
        from wtpy.wrapper.PlatformHelper import PlatformHelper as ph

        module_name = ph.getModule("WtBtPorter")
        library = os.path.join(os.path.dirname(wtpy.__file__), "wrapper", module_name)
        if not os.path.exists(library):
            return False, library + " does not exist"
        ctypes.cdll.LoadLibrary(library)
    except Exception as exc:  # pragma: no cover - host dependent
        return False, type(exc).__name__ + ": " + str(exc)
    return True, ""


def load_demo_strategy():
    from DualThrust import StraDualThrust

    return StraDualThrust


class RecordingNotifier:
    """Notifier double that records lifecycle callbacks and call order."""

    def __init__(self, fail_on_start=False, fail_on_state=False, fail_on_stop=False):
        self.fail_on_start = fail_on_start
        self.fail_on_state = fail_on_state
        self.fail_on_stop = fail_on_stop
        self.order = []
        self.started = None
        self.states = []
        self.stopped = None

    def on_start(self, pgroups: int):
        self.order.append("start")
        self.started = pgroups
        if self.fail_on_start:
            raise RuntimeError("notifier on_start boom")

    def on_state(self, pgroups: int, done: int, progress: float, elapse: float):
        self.order.append("state")
        self.states.append((pgroups, done, progress, elapse))
        if self.fail_on_state:
            raise RuntimeError("notifier on_state boom")

    def on_stop(self, pgroups: int, elapse: float):
        self.order.append("stop")
        self.stopped = (pgroups, elapse)
        if self.fail_on_stop:
            raise RuntimeError("notifier on_stop boom")


def _append_json_line(path, record):
    """Append one JSON record; O_APPEND keeps concurrent workers from mixing."""
    if not path:
        return
    payload = (json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, payload)
    finally:
        os.close(fd)


def read_json_lines(path):
    path = Path(path)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def logging_task_group(payload):
    """Module-level spawn target standing in for run_task_group.

    It records what the payload actually contains, reports the start method it
    was really launched with, and then imitates one of the failure or success
    behaviours requested by the parent through payload["review"].
    """
    import multiprocessing

    review = dict(payload.get("review") or {})
    overrides = review.pop("plans", None) or {}
    review.update(overrides.get(payload.get("group_name"), {}))
    behaviour = review.get("behaviour", "ok")

    record = {
        "group": payload.get("group_name"),
        "names": [str(param.get("name")) for param in payload.get("params") or []],
        "pid": os.getpid(),
        "start_method": multiprocessing.get_start_method(),
        "strategy_ref": payload.get("strategy_ref"),
        "cpp_stra_module": payload.get("cpp_stra_module"),
        "counter_is_proxy": type(payload.get("counter")).__name__,
        "behaviour": behaviour,
    }
    try:
        from wtpy.apps.WtCtaOptimizer import load_strategy

        if payload.get("strategy_ref") is not None:
            record["loaded_strategy"] = load_strategy(payload["strategy_ref"]).__qualname__
    except Exception as exc:  # pragma: no cover - reported as a record
        record["load_error"] = type(exc).__name__ + ": " + str(exc)

    _append_json_line(review.get("log"), record)

    if behaviour == "exit_nonzero":
        os._exit(int(review.get("code", 3)))

    if behaviour == "raise":
        message = review.get("message", "review boom")
        try:
            raise RuntimeError(message)
        except BaseException:
            errors = payload.get("errors")
            if errors is not None:
                try:
                    errors.append(record["group"] + ": RuntimeError: " + message)
                except Exception:
                    pass
            raise

    if behaviour == "sleep":
        time.sleep(float(review.get("sleep", 1.0)))

    counter = payload.get("counter")
    if counter is not None:
        for _ in payload.get("params") or []:
            counter.value += 1


def install_stubs(monkeypatch, log_path, behaviour="ok", plans=None, **review):
    """Point the optimizer at the recording worker entry.

    Only parent-side module attributes are replaced: go() resolves
    run_task_group and build_task_group_payload through module globals, and the
    replacement entry is itself a module-level function so spawn can pickle it
    by reference.
    """
    module = optimizer_module()
    real_build = module.build_task_group_payload

    def build(env_params, gpName, params, counter, **kwargs):
        payload = real_build(env_params, gpName, params, counter, **kwargs)
        payload["review"] = dict(review, log=str(log_path), behaviour=behaviour, plans=plans or {})
        return payload

    monkeypatch.setattr(module, "build_task_group_payload", build)
    monkeypatch.setattr(module, "run_task_group", logging_task_group)
    return module


def build_env_cfg():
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
    from pathlib import Path as _Path

    import yaml

    target = _Path(target_dir)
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


def make_optimizer(strategy_type=None, worker_num=1, notifier=None, prefix="RV_",
                   single_group=False, k1_list=None, iscfgfile=False, cfgfile="configbt.yaml"):
    """Build an optimizer over the bundled demo data (two groups by default)."""
    module = optimizer_module()
    if strategy_type is None:
        strategy_type = load_demo_strategy()

    optimizer = module.WtCtaOptimizer(worker_num=worker_num, notifier=notifier)
    optimizer.set_strategy(strategy_type, prefix)

    for name, value in (("barCnt", 50), ("period", "m5"), ("days", 30), ("code", BACKTEST_CODE), ("k2", 0.4)):
        optimizer.add_fixed_param(name, value)

    if k1_list is not None:
        optimizer.add_listed_param("k1", k1_list)
    elif single_group:
        optimizer.add_listed_param("k1", [0.3])
    else:
        optimizer.add_mutable_param("k1", 0.3, 0.4, 0.1, ndigits=2)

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


def worker_children():
    """Live Worker[x] and SyncManager children of this process."""
    import multiprocessing

    return [
        child.name
        for child in multiprocessing.active_children()
        if child.name.startswith("Worker[") or child.name.startswith("SyncManager")
    ]


def wait_for_no_worker_children(timeout=20.0):
    deadline = time.time() + timeout
    leftovers = worker_children()
    while leftovers and time.time() < deadline:
        time.sleep(0.1)
        leftovers = worker_children()
    return leftovers


def read_summary_rows(path):
    import csv

    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def read_csv_header(path):
    import csv

    with open(path, encoding="utf-8-sig", newline="") as handle:
        return next(csv.reader(handle), [])
