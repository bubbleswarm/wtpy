import os
import signal
import sys
import threading
import time

#: eltdx config document location (contract section 10) and its parser id.
ELTDX_CONFIG_ENV = "WTPY_ELTDX_CONFIG"
DEFAULT_ELTDX_CONFIG_PATH = "/etc/wtpy/datakit/eltdx.yaml"
ELTDX_PARSER_ID_ENV = "WTPY_ELTDX_PARSER_ID"
DEFAULT_ELTDX_PARSER_ID = "eltdx"
#: Tri-state override: "0"/"false" forces eltdx off, "1"/"true" makes a missing
#: document an error instead of a silent skip, anything else is a config error.
ELTDX_ENABLED_ENV = "WTPY_ELTDX_ENABLED"
#: Per-step budget for disconnect()/release(). The container stops with a 25 s
#: grace period (compose.eltdx.yaml), so both steps must fit inside it.
ELTDX_RELEASE_TIMEOUT = 10.0
STOP_DEADLINE = 25.0

_TRUTHY = frozenset({"1", "true", "yes", "on"})
_FALSY = frozenset({"0", "false", "no", "off"})

stop_event = threading.Event()


def log(message):
    print("[datakit] %s" % (message,), flush=True)


def request_stop(signum, _frame):
    log("received signal %s; stopping datakit" % (signum,))
    stop_event.set()


def install_signal_handlers():
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, request_stop)


def eltdx_config_path():
    """Config document path: WTPY_ELTDX_CONFIG, else the contract default."""
    return os.getenv(ELTDX_CONFIG_ENV) or DEFAULT_ELTDX_CONFIG_PATH


def eltdx_parser_id():
    return (os.getenv(ELTDX_PARSER_ID_ENV) or DEFAULT_ELTDX_PARSER_ID).strip()


def eltdx_switch():
    """WTPY_ELTDX_ENABLED as a tri-state switch (None means "read the document")."""
    raw = os.getenv(ELTDX_ENABLED_ENV)
    if raw is None or not raw.strip():
        return None
    value = raw.strip().lower()
    if value in _TRUTHY:
        return True
    if value in _FALSY:
        return False
    raise ValueError(
        "%s must be one of %s, got %r"
        % (ELTDX_ENABLED_ENV, sorted(_TRUTHY | _FALSY), raw)
    )


def _config_module():
    return __import__("importlib").import_module("wtpy.apps.EltdxConfig")


def _parser_class():
    """Import EltdxParser lazily; a missing eltdx package fails with a fix hint."""
    try:
        module = __import__("importlib").import_module("wtpy.apps.EltdxParser")
    except ModuleNotFoundError as exc:
        missing = getattr(exc, "name", "") or ""
        if missing == "eltdx" or missing.startswith("eltdx."):
            raise RuntimeError(
                "eltdx is enabled but the eltdx package is not installed "
                "(import of %r failed). Install the pinned wheel and retry: "
                "python -m pip install --only-binary=:all: eltdx==3.3.7 "
                "[eltdx.dependency]" % (missing,)
            ) from exc
        raise
    parser_cls = getattr(module, "EltdxParser", None)
    if parser_cls is None:
        raise RuntimeError(
            "wtpy.apps.EltdxParser does not export EltdxParser; the runtime does "
            "not match the frozen parser contract [eltdx.dependency]"
        )
    return parser_cls


def attach_eltdx_parser(engine):
    """Register the eltdx parser when the document enables it.

    Returns the parser instance, or None while eltdx stays disabled (the default).
    A disabled document is never used to build a parser: contract section 9 rule 3
    forces from_config()/build_from_config() to fail for enabled=false, and the
    baseline image must not import anything eltdx related at all.
    """
    path = eltdx_config_path()
    switch = eltdx_switch()
    if switch is False:
        log("eltdx disabled by %s=0; no parser is registered" % ELTDX_ENABLED_ENV)
        return None
    if not os.path.isfile(path):
        if switch is True:
            raise RuntimeError(
                "%s=1 but the eltdx config document %s does not exist "
                "[eltdx.config]" % (ELTDX_ENABLED_ENV, path)
            )
        log("eltdx config %s is absent; eltdx stays disabled" % path)
        return None

    config_module = _config_module()
    config = config_module.load_parser_config(path, parser_id=eltdx_parser_id())
    if not config.enabled:
        log(
            "eltdx stays disabled: %s sets enabled=false (no TdxClient is created)"
            % path
        )
        return None

    parser = config_module.build_from_config(_parser_class(), config)
    init = getattr(parser, "init", None)
    if callable(init):
        # BaseExtParser.init(engine) only stores the engine; calling it before the
        # native EVENT_PARSER_INIT callback keeps push_quote_* usable from the
        # first tick.
        init(engine)
    engine.add_exetended_parser(parser)
    log(
        "eltdx parser %r registered: codes=%d pool_size=%d sec_type=%s"
        % (config.parser_id, len(config.codes), config.pool_size, config.sec_type)
    )
    return parser


def _bounded_call(label, function, timeout):
    """Run one release step on a worker thread and enforce a wall-clock budget."""
    outcome = {"error": None}

    def worker():
        try:
            function()
        except BaseException as exc:
            outcome["error"] = exc

    thread = threading.Thread(target=worker, name="eltdx-%s" % label, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        log("eltdx %s did not return within %.1f s" % (label, timeout))
        return False
    if outcome["error"] is not None:
        log("eltdx %s raised %r" % (label, outcome["error"]))
        return False
    return True


def release_eltdx_parser(parser):
    """Disconnect then release a registered parser; True when both finished in time."""
    if parser is None:
        return True
    started = time.monotonic()
    ok = True
    for name in ("disconnect", "release"):
        method = getattr(parser, name, None)
        if callable(method):
            ok = _bounded_call(name, method, ELTDX_RELEASE_TIMEOUT) and ok
    elapsed = time.monotonic() - started
    if elapsed > STOP_DEADLINE:
        log(
            "eltdx release took %.1f s, beyond the %.0f s stop budget"
            % (elapsed, STOP_DEADLINE)
        )
        ok = False
    if ok:
        log("eltdx parser released in %.2f s" % elapsed)
    return ok


def main():
    install_signal_handlers()
    # Imported here so this module stays importable without the native porters
    # (the offline review suite loads it with a stub wtpy).
    from wtpy import WtDtEngine

    engine = WtDtEngine()
    engine.initialize(
        cfgfile=os.getenv("WTPY_DATAKIT_CONFIG", "/etc/wtpy/datakit/dtcfg.yaml"),
        logprofile=os.getenv("WTPY_DATAKIT_LOG_CONFIG", "/etc/wtpy/datakit/logcfgdt.yaml"),
        bCfgFile=True,
        bLogCfgFile=True,
    )

    parser = attach_eltdx_parser(engine)
    try:
        engine.run(bAsync=True)
        stop_event.wait()
    finally:
        if not release_eltdx_parser(parser):
            log("eltdx did not shut down cleanly; exiting hard to honour the stop budget")
            sys.stdout.flush()
            os._exit(1)
    log("datakit stopped")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException as error:
        log("datakit failed to start: %s" % (error,))
        raise SystemExit(1)
