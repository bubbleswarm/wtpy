import importlib.util
import json
import os
from pathlib import Path
import signal
import threading

from wtpy import EngineType, WtEngine


def load_strategy():
    strategy_file = Path(os.environ["WTPY_STRATEGY_FILE"])
    class_name = os.environ.get("WTPY_STRATEGY_CLASS", "MyStrategy")
    kwargs = json.loads(os.getenv("WTPY_STRATEGY_KWARGS", "{}"))
    if not isinstance(kwargs, dict):
        raise ValueError("WTPY_STRATEGY_KWARGS must be a JSON object")
    if not strategy_file.is_file():
        raise FileNotFoundError(f"strategy file not found: {strategy_file}")

    spec = importlib.util.spec_from_file_location("wtpy_user_strategy", strategy_file)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load strategy from {strategy_file}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    strategy_class = getattr(module, class_name)
    return strategy_class(**kwargs)


stop_event = threading.Event()


def request_stop(signum, _frame):
    print(f"received signal {signum}; releasing CTA engine", flush=True)
    stop_event.set()


signal.signal(signal.SIGTERM, request_stop)
signal.signal(signal.SIGINT, request_stop)

generated_dir = Path(os.getenv("WTPY_CTA_GENERATED_DIR", "/var/lib/wtpy/cta/generated"))
generated_dir.mkdir(parents=True, exist_ok=True)
engine = WtEngine(
    EngineType.ET_CTA,
    logCfg=os.getenv("WTPY_CTA_LOG_CONFIG", "/etc/wtpy/cta/logcfg.yaml"),
    genDir=str(generated_dir),
)
engine.init(
    os.getenv("WTPY_COMMON_DIR", "/etc/wtpy/common"),
    os.getenv("WTPY_CTA_CONFIG", "/etc/wtpy/cta/config.yaml"),
)
engine.add_cta_strategy(load_strategy())
engine.run(bAsync=True)
try:
    stop_event.wait()
finally:
    engine.release()
