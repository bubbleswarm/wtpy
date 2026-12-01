"""eltdx 历史 K 线回补（T03）集成测试的共享夹具。

全部离线：不安装 eltdx、不访问真实主站、不联网。DSB 往返用真实 WtDataHelper
（标记 native_dsb，缺原生库时 skip）；其余用文件背书的 MemoryStore（走真实
临时文件 + os.replace，但不依赖原生库）与注入 fake source。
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

from wtpy.apps.EltdxCommon import split_full_code, to_wt_full_code  # noqa: E402
from wtpy.apps.EltdxHistory import (  # noqa: E402
    BarPage,
    EltdxHistoryError,
    EltdxHistoryImporter,
    WtDataHelperStore,
)


def pytest_configure(config):
    for marker, description in (
        ("eltdx_history", "eltdx 历史 K 线回补：离线、注入 fake source"),
        ("native_dsb", "需要本机 WtDataHelper 原生库（缺库时 skip）"),
    ):
        config.addinivalue_line("markers", "%s: %s" % (marker, description))
    # WtDtHelper.on_log_output 按 UTF-8 解码 GBK 日志会抛异常，异常落在 ctypes 回调里，
    # 属于既有原生封装的缺陷；本套件忽略该 unraisable 警告，不掩盖测试断言。
    config.addinivalue_line("filterwarnings", "ignore::pytest.PytestUnraisableExceptionWarning")


def _load(name: str):
    with open(os.path.join(FIXTURES_DIR, name), "r", encoding="utf-8") as handle:
        return json.load(handle)


class BarFactory:
    """构造上游风格（未映射）的原始 K 线记录。"""

    @staticmethod
    def day(trade_date: int, **overrides) -> dict:
        bar = {
            "trade_date": trade_date,
            "bar_time": 0,
            "open": 10.0,
            "high": 10.5,
            "low": 9.9,
            "close": 10.2,
            "volume_hand": 100,
            "amount": 102000.0,
        }
        bar.update(overrides)
        return bar

    @staticmethod
    def minute(trade_date: int, bar_time: int, **overrides) -> dict:
        bar = {
            "trade_date": trade_date,
            "bar_time": bar_time,
            "open": 10.0,
            "high": 10.1,
            "low": 9.9,
            "close": 10.0,
            "volume_hand": 10,
            "amount": 10000.0,
        }
        bar.update(overrides)
        return bar


class FakeBarSource:
    """离线数据源：按 trade_date 窗口过滤、按 page/page_size 分页，可注入失败与 has_more。"""

    def __init__(
        self,
        blocks=None,
        *,
        source_version: str = "fake-eltdx-3.3.7",
        has_more: bool | None = None,
        fail_on_page: int | None = None,
    ):
        self.source_version = source_version
        self.calls = []
        self.fail_on_page = fail_on_page
        self._has_more = has_more
        self._data = {}
        for block in blocks or ():
            key = (block["security"], str(block["period"]).lower())
            self._data.setdefault(key, []).extend(dict(row) for row in block["bars"])

    def add(self, security: str, period: str, bars) -> None:
        self._data.setdefault((security, str(period).lower()), []).extend(dict(bar) for bar in bars)

    def fetch(self, full_code, period, start_date, end_date, page, page_size):
        self.calls.append(
            {
                "full_code": full_code,
                "period": period,
                "start": start_date,
                "end": end_date,
                "page": page,
                "page_size": page_size,
            }
        )
        if self.fail_on_page is not None and page == self.fail_on_page:
            raise RuntimeError("injected upstream failure at page %d" % page)
        security = _to_wt(full_code)
        rows = [
            row
            for row in self._data.get((security, str(period).lower()), ())
            if start_date <= int(row["trade_date"]) <= end_date
        ]
        chunk = rows[page * page_size : (page + 1) * page_size]
        if self._has_more is None:
            has_more = (page + 1) * page_size < len(rows)
        else:
            has_more = bool(self._has_more)
        return BarPage(bars=[dict(row) for row in chunk], has_more=has_more)

    @property
    def pages_requested(self):
        return [call["page"] for call in self.calls]


class MemoryStore:
    """不依赖原生库的 DSB 替身：把 K 线以 JSON 落到真实路径。

    仍走 commit_bars 的临时文件 + 读回校验 + os.replace 路径，因此原子替换语义
    依然被真实文件系统检验；只是编码不是原生 DSB（原生往返由 native_dsb 用例覆盖）。
    """

    def __init__(self, *, fail_write: bool = False, corrupt_verify: bool = False):
        self.reads = []
        self.writes = []
        self.fail_write = fail_write
        self.corrupt_verify = corrupt_verify

    def read(self, path):
        self.reads.append(path)
        if not os.path.isfile(path):
            return []
        with open(path, "r", encoding="utf-8") as handle:
            rows = json.load(handle)
        rows = [dict(row) for row in rows]
        if self.corrupt_verify and ".tmp.dsb" in path and rows:
            rows[0]["close"] = -1.0
        return rows

    def write(self, path, bars, wt_period):
        if self.fail_write:
            raise EltdxHistoryError("injected store failure", detail={"path": path})
        self.writes.append((path, len(bars), wt_period))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump([dict(bar) for bar in bars], handle)

    def bars(self, path):
        return self.read(path)

    @property
    def write_count(self):
        return len(self.writes)


def _to_wt(full_code: str) -> str:
    exchange, digits = split_full_code(full_code)
    return to_wt_full_code(exchange, digits)


@pytest.fixture(scope="session")
def bars_blocks():
    return _load("bars_sample.json")


@pytest.fixture(scope="session")
def bars():
    return BarFactory()


@pytest.fixture(scope="session")
def FakeBarSourceClass():
    return FakeBarSource


@pytest.fixture
def memory_store():
    return MemoryStore()


@pytest.fixture
def make_importer(tmp_path, memory_store):
    """构造以 tmp_path 为 DSB 根目录、MemoryStore 为存储的导入器。"""

    def _make(source, **kwargs):
        kwargs.setdefault("store", memory_store)
        kwargs.setdefault("max_rps", 0)
        kwargs.setdefault("dsb_root", str(tmp_path))
        return EltdxHistoryImporter(source, **kwargs)

    return _make


@pytest.fixture(scope="session")
def native_store():
    store = WtDataHelperStore()
    try:
        store.helper  # 触发原生库加载
    except Exception as exc:  # pragma: no cover - 无原生库环境
        pytest.skip("WtDataHelper 原生库不可用：%s" % (exc,))
    return store
