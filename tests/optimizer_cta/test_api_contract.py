"""Guard rails: the refactor must not change the public optimizer API."""

from __future__ import annotations

import importlib
import inspect

_MODULE_NAME = "wtpy.apps.WtCtaOptimizer"


def _module():
    return importlib.import_module(_MODULE_NAME)


def test_optimizer_constructor_and_configuration_signatures():
    optimizer = _module().WtCtaOptimizer

    assert list(inspect.signature(optimizer.__init__).parameters) == ["self", "worker_num", "notifier"]
    assert list(inspect.signature(optimizer.set_strategy).parameters) == ["self", "typeName", "name_prefix"]
    assert list(inspect.signature(optimizer.add_mutable_param).parameters) == [
        "self", "name", "start_val", "end_val", "step_val", "ndigits",
    ]
    assert list(inspect.signature(optimizer.add_listed_param).parameters) == ["self", "name", "val_list"]
    assert list(inspect.signature(optimizer.add_fixed_param).parameters) == ["self", "name", "val"]


def test_go_and_backtest_configuration_signatures():
    optimizer = _module().WtCtaOptimizer

    assert list(inspect.signature(optimizer.go).parameters) == [
        "self", "order_by_field", "out_marker_file", "out_summary_file", "capital", "rf", "period",
    ]
    assert list(inspect.signature(optimizer.config_backtest_env).parameters) == [
        "self", "deps_dir", "cfgfile", "storage_type", "storage_path", "storage",
        "commfile", "contractfile", "sessionfile", "holidayfile", "hotfile", "secondfile", "iscfgfile",
    ]
    assert list(inspect.signature(optimizer.config_backtest_time).parameters) == [
        "self", "start_time", "end_time",
    ]
