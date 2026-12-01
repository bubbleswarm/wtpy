"""eltdx 全链路集成测试夹具（T06，全部离线 mock）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from e2e_support import load_launcher, write_parser_config  # noqa: E402

#: 与 T05 启动器测试一致的清理集合：宿主 shell 里的同名变量不得影响断言。
ELTDX_ENV_VARS = (
    "WTPY_ELTDX_CONFIG",
    "WTPY_ELTDX_ENABLED",
    "WTPY_ELTDX_PARSER_ID",
    "WTPY_ELTDX_DATA_ROOT",
    "WTPY_ELTDX_HISTORY_ROOT",
    "WTPY_DATAKIT_CONFIG",
    "WTPY_DATAKIT_LOG_CONFIG",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ELTDX_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture()
def launcher():
    """真实启动器模块（deploy/docker/run_datakit.py），不执行 main()。"""
    return load_launcher()


@pytest.fixture()
def enabled_document(tmp_path, monkeypatch):
    """启用状态的 eltdx.yaml，并通过 WTPY_ELTDX_CONFIG 指给启动器。"""
    document = write_parser_config(tmp_path / "eltdx.yaml", enabled=True)
    monkeypatch.setenv("WTPY_ELTDX_CONFIG", str(document))
    return document
