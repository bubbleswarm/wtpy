"""pytest plugin: run the CTA optimizer suite with a non-default start method.

The production code reads WORKER_START_METHOD at call time, so replacing that
module attribute is enough to exercise the same payload/worker paths under
forkserver (Python 3.14's Linux default) without touching production code or
calling the global set_start_method.

Usage:
    WT_CTA_START_METHOD=forkserver python -m pytest tests/optimizer_cta -p cta_forkserver_plugin
"""

from __future__ import annotations

import importlib
import os

METHOD = os.environ.get("WT_CTA_START_METHOD", "forkserver")


def pytest_configure(config):
    module = importlib.import_module("wtpy.apps.WtCtaOptimizer")
    module.WORKER_START_METHOD = METHOD
