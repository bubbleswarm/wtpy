"""eltdx 公共契约单元测试的共享夹具。

测试全部离线：不安装 eltdx、不访问真实主站、不依赖网络。
"""

from __future__ import annotations

import json
import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))
FIXTURES_DIR = os.path.join(REPO_ROOT, "tests", "fixtures", "eltdx")

if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

#: 夹具统一使用的会话交易日，避免测试依赖系统当天日期。
SESSION_DATE = 20261127


def _load(name: str):
    with open(os.path.join(FIXTURES_DIR, name), "r", encoding="utf-8") as handle:
        return json.load(handle)


@pytest.fixture(scope="session")
def fixtures_dir() -> str:
    return FIXTURES_DIR


@pytest.fixture(scope="session")
def manifest() -> dict:
    return _load("manifest.json")


@pytest.fixture(scope="session")
def quote_refresh() -> dict:
    return _load("quote_refresh_sample.json")


@pytest.fixture(scope="session")
def quote_snapshot() -> dict:
    return _load("quote_snapshot_sample.json")


@pytest.fixture(scope="session")
def bars_blocks() -> dict:
    return _load("bars_sample.json")


@pytest.fixture(scope="session")
def adj_events() -> dict:
    return _load("adj_factor_event_sample.json")


@pytest.fixture(scope="session")
def session_date() -> int:
    return SESSION_DATE
