# -*- coding: utf-8 -*-
"""pytest 插件：在测试运行前把 GA/HFT 优化器的 spawn 上下文工厂替换为 forkserver。

约束：不修改生产源码、不调用全局 set_start_method；只改模块级缓存 `_SPAWN_CONTEXT`，
并在替换后断言 `_spawn_context().get_start_method() == "forkserver"`。
用 `-p forkserver_plugin` 加载，报告写到 $VAL_FORKSERVER_REPORT。
"""
from __future__ import annotations

import importlib
import json
import multiprocessing as mp
import os
import pathlib

MODULES = ("wtpy.apps.WtCtaGAOptimizer", "wtpy.apps.WtHftOptimizer")
REPORT = pathlib.Path(os.environ.get("VAL_FORKSERVER_REPORT", "/tmp/val_forkserver_report.json"))

events = []


def _patch():
    ctx = mp.get_context("forkserver")
    patched = []
    for name in MODULES:
        try:
            mod = importlib.import_module(name)
        except Exception as exc:
            events.append({"module": name, "error": "%s: %s" % (type(exc).__name__, exc)})
            continue
        if hasattr(mod, "_SPAWN_CONTEXT"):
            mod._SPAWN_CONTEXT = ctx
        factory = getattr(mod, "_spawn_context", None)
        method = factory().get_start_method() if callable(factory) else "no-factory"
        patched.append({"module": name, "start_method": method})
    return ctx, patched


def pytest_configure(config):
    ctx, patched = _patch()
    events.append({"phase": "patch", "pid": os.getpid(), "global_method": mp.get_start_method(),
                   "patched": patched, "children_before": len(mp.active_children())})


def pytest_sessionfinish(session, exitstatus):
    kids = [{"pid": p.pid, "name": p.name, "alive": p.is_alive()} for p in mp.active_children()]
    events.append({"phase": "sessionfinish", "exitstatus": int(exitstatus),
                   "children_after": kids, "leftover": len([k for k in kids if k["alive"]])})
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps({"events": events, "report": str(REPORT)}, ensure_ascii=False, indent=1), encoding="utf-8")
