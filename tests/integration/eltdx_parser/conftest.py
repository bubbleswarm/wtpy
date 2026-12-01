"""eltdx 解析器集成测试的共用夹具（全部离线 mock）。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from mock_eltdx import MockClock, MockEngine, MockFactory, load_quote_records  # noqa: E402
from wtpy.apps.EltdxParser import EltdxParser  # noqa: E402


@pytest.fixture()
def quote_records():
    return load_quote_records()


@pytest.fixture()
def engine():
    return MockEngine()


@pytest.fixture()
def factory():
    return MockFactory()


@pytest.fixture()
def clock():
    return MockClock()


@pytest.fixture()
def make_parser(engine, factory, clock):
    """构造解析器的工厂；默认注入 mock 客户端、可拨动时钟与极短超时。"""
    created = []

    def _make(*, codes=None, init=True, **kwargs):
        kwargs.setdefault("client_factory", factory)
        kwargs.setdefault("clock", clock)
        kwargs.setdefault("poll_timeout", 0.01)
        kwargs.setdefault("debounce_seconds", 0.02)
        kwargs.setdefault("backoff_initial", 0.01)
        kwargs.setdefault("backoff_max", 0.05)
        # 既有用例用 subscribe() 模拟引擎驱动动态订阅，因此默认 opt-in；
        # 产品默认值（False）由 test_parser_engine_subscriptions.py 单独覆盖。
        kwargs.setdefault("accept_engine_subscriptions", True)
        parser = EltdxParser("eltdx", codes=codes, **kwargs)
        if init:
            parser.init(engine)
        created.append(parser)
        return parser

    yield _make
    for parser in created:
        parser.release()
