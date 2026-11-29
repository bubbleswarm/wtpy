import os
import signal
import threading

from wtpy import WtDtEngine


stop_event = threading.Event()


def request_stop(signum, _frame):
    print(f"received signal {signum}; stopping datakit", flush=True)
    stop_event.set()


signal.signal(signal.SIGTERM, request_stop)
signal.signal(signal.SIGINT, request_stop)

engine = WtDtEngine()
engine.initialize(
    cfgfile=os.getenv("WTPY_DATAKIT_CONFIG", "/etc/wtpy/datakit/dtcfg.yaml"),
    logprofile=os.getenv("WTPY_DATAKIT_LOG_CONFIG", "/etc/wtpy/datakit/logcfgdt.yaml"),
    bCfgFile=True,
    bLogCfgFile=True,
)
engine.run(bAsync=True)
stop_event.wait()
