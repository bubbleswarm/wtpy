"""The log config handed to the native engine must always have a root logger.

On Linux the bundled engine throws std::runtime_error("root logger can not be
null, please check the config file") and aborts (SIGABRT / exitcode 6) when the
optimizer falls back to an empty log config, so the fallback is asserted here
and the real path is exercised by the integration tests.
"""

from __future__ import annotations

import importlib
import json
import types

import pytest

MODULE_NAME = "wtpy.apps.WtCtaOptimizer"


def _module():
    return importlib.import_module(MODULE_NAME)


def test_default_log_cfg_is_a_valid_root_logger_config():
    cfg = _module().build_default_log_cfg()

    assert isinstance(cfg, dict)
    root = cfg["root"]
    assert isinstance(root, dict), "原生引擎要求配置中存在root logger"
    assert isinstance(root["sinks"], list)
    assert isinstance(root["level"], str) and root["level"]
    assert json.loads(json.dumps(cfg)) == cfg, "必须能作为JSON字符串传给isFile=False"


def test_missing_template_falls_back_to_default_root_logger(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    module = _module()
    captured = {}

    class FakeEngine:
        def __init__(self, eType=None, logCfg=None, isFile=None, **kwargs):
            captured["logCfg"] = logCfg
            raise RuntimeError("stop before native init")

    monkeypatch.setattr(module, "WtBtEngine", FakeEngine)

    env = {"iscfgfile": False, "deps_dir": "", "deps_files": {}}
    with pytest.raises(RuntimeError, match="stop before native init"):
        module.start_task_group(env, "Worker[1]", [], types.SimpleNamespace(value=0))

    assert captured["logCfg"] == json.dumps(module.build_default_log_cfg())
    parsed = json.loads(captured["logCfg"])
    assert parsed["root"]["sinks"] == []


def test_existing_template_still_wins_and_expands_name(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "logcfg_tpl.yaml").write_text(
        "root:\n"
        "    level: info\n"
        "    sinks:\n"
        "    -   filename: BtLogs/Runner_$NAME$.log\n"
        "        pattern: '[%Y.%m.%d %H:%M:%S - %-5l] %v'\n"
        "        truncate: true\n"
        "        type: basic_file_sink\n",
        encoding="utf-8",
    )
    module = _module()
    captured = {}

    class FakeEngine:
        def __init__(self, eType=None, logCfg=None, isFile=None, **kwargs):
            captured["logCfg"] = logCfg
            raise RuntimeError("stop before native init")

    monkeypatch.setattr(module, "WtBtEngine", FakeEngine)
    env = {"iscfgfile": False, "deps_dir": "", "deps_files": {}}
    with pytest.raises(RuntimeError, match="stop before native init"):
        module.start_task_group(env, "Worker[7]", [], types.SimpleNamespace(value=0))

    parsed = json.loads(captured["logCfg"])
    assert parsed["root"]["sinks"][0]["filename"] == "BtLogs/Runner_Worker[7].log"
