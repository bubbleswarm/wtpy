"""eltdx 解析器集成测试的离线 mock。

全部为内存对象：不导入 eltdx、不访问网络、不依赖真实主站。异常类名与 eltdx 3.3.7
的传输层异常一致，便于验证解析器的错误分类。
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

SHANGHAI = timezone(timedelta(hours=8))
FIXTURE_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "eltdx"


class ConnectionClosedError(Exception):
    """与 eltdx.TransportError 子类同名，用于测试传输层重连。"""


class PushOverflowError(Exception):
    """与 eltdx PushOverflowError 同名，用于测试推送队列溢出。"""


class TransportError(Exception):
    """通用传输层异常。"""


class MockPage:
    """activate() 返回的首批快照页。"""

    def __init__(self, records: Iterable[dict] | None = None) -> None:
        self.records = list(records or [])


class MockSubscription:
    """模拟 QuoteSubscription：activate/run_once/stop/close。"""

    def __init__(
        self,
        client: "MockClient",
        codes: Iterable[str],
        callback: Callable[[Any], None],
        *,
        timeout: float,
        filter_codes: bool,
        on_error: Callable[[BaseException], None] | None,
        reactivate_interval: float,
    ) -> None:
        self.client = client
        self.codes = list(codes)
        self.callback = callback
        self.timeout = timeout
        self.filter_codes = filter_codes
        self.on_error = on_error
        self.reactivate_interval = reactivate_interval
        self.page = MockPage()
        self.pending: list[Any] = []
        self.fail_next: BaseException | None = None
        self.activate_calls = 0
        self.run_once_calls = 0
        self.last_run_timeout: float | None = None
        self.stopped = False
        self.closed = False

    def activate(self) -> MockPage:
        self.activate_calls += 1
        self.client.activated.append(self)
        return self.page

    def run_once(self, timeout: float | None = None) -> int:
        self.run_once_calls += 1
        self.last_run_timeout = timeout
        if self.fail_next is not None:
            exc, self.fail_next = self.fail_next, None
            raise exc
        records, self.pending = self.pending, []
        for record in records:
            self.callback(record)
        return len(records)

    def stop(self) -> None:
        self.stopped = True

    def close(self) -> None:
        self.closed = True
        self.stopped = True

    def push(self, record: Any) -> None:
        self.pending.append(record)

    def fail(self, exc: BaseException) -> None:
        self.fail_next = exc

    def emit_error(self, exc: BaseException) -> None:
        if self.on_error is not None:
            self.on_error(exc)


class MockQuotes:
    def __init__(self, client: "MockClient") -> None:
        self.client = client

    def subscribe(
        self,
        codes: Iterable[str],
        callback: Callable[[Any], None],
        *,
        timeout: float = 0.5,
        filter_codes: bool = True,
        on_error: Callable[[BaseException], None] | None = None,
        reactivate_interval: float = 7.0,
    ) -> MockSubscription:
        subscription = MockSubscription(
            self.client,
            codes,
            callback,
            timeout=timeout,
            filter_codes=filter_codes,
            on_error=on_error,
            reactivate_interval=reactivate_interval,
        )
        self.client.subscriptions.append(subscription)
        return subscription


class MockClient:
    """模拟 TdxClient：只有 quotes 与 close。"""

    def __init__(
        self,
        *,
        codes: Iterable[str] | None = None,
        pool_size: int | None = None,
        timeout: float | None = None,
    ) -> None:
        self.codes = list(codes or [])
        self.pool_size = pool_size
        self.timeout = timeout
        self.quotes = MockQuotes(self)
        self.subscriptions: list[MockSubscription] = []
        self.activated: list[MockSubscription] = []
        self.closed = False

    def close(self) -> None:
        self.closed = True


class MockFactory:
    """可注入的连接工厂，记录每次建连参数并支持前 N 次失败。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.clients: list[MockClient] = []
        self.fail_remaining = 0

    def __call__(self, *, codes: Iterable[str], pool_size: int, timeout: float) -> MockClient:
        self.calls.append({"codes": list(codes), "pool_size": pool_size, "timeout": timeout})
        if self.fail_remaining > 0:
            self.fail_remaining -= 1
            raise ConnectionClosedError("mock connect failure")
        client = MockClient(codes=codes, pool_size=pool_size, timeout=timeout)
        self.clients.append(client)
        return client

    @property
    def last_client(self) -> MockClient | None:
        return self.clients[-1] if self.clients else None


class MockEngine:
    """模拟 WonderTrader 引擎的扩展行情入口。

    原生 C 接口签名是 WTSTickStruct*，解析器必须传 ctypes.byref(...)；这里记录是否
    真的传了指针（is_pointer），并提供 tick() 解引用后供字段断言。
    """

    def __init__(self) -> None:
        self.pushes: list[dict[str, Any]] = []

    def push_quote_from_extended_parser(self, parser_id: str, tick: Any, proc_flag: int) -> bool:
        self.pushes.append(
            {
                "parser_id": parser_id,
                "tick": tick,
                "proc_flag": proc_flag,
                "is_pointer": hasattr(tick, "_obj"),
            }
        )
        return True

    def tick(self, index: int = -1) -> Any:
        """返回解引用后的 WTSTickStruct（byref 传参时取 _obj）。"""
        pointer = self.pushes[index]["tick"]
        return getattr(pointer, "_obj", pointer)


class MockClock:
    """可拨动的时钟：默认 2026-11-30 10:00 Asia/Shanghai。"""

    def __init__(self, moment: datetime | None = None) -> None:
        self.epoch = (moment or datetime(2026, 11, 30, 10, 0, 0, tzinfo=SHANGHAI)).timestamp()

    def __call__(self) -> float:
        return self.epoch

    def advance(self, seconds: float) -> None:
        self.epoch += float(seconds)

    def set_moment(
        self, year: int, month: int, day: int, hour: int = 10, minute: int = 0, second: int = 0
    ) -> None:
        self.epoch = datetime(year, month, day, hour, minute, second, tzinfo=SHANGHAI).timestamp()


def load_quote_records(path: str | Path | None = None) -> list[dict[str, Any]]:
    target = Path(path) if path is not None else FIXTURE_ROOT / "quote_refresh_sample.json"
    with open(target, "r", encoding="utf-8") as handle:
        return json.load(handle)["records"]


def wait_until(
    predicate: Callable[[], bool],
    timeout: float = 3.0,
    interval: float = 0.005,
    message: str = "条件未在超时内满足",
) -> None:
    deadline = time.monotonic() + float(timeout)
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval)
    raise AssertionError("%s（等待 %.1f 秒）" % (message, timeout))
