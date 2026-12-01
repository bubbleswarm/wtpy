"""启动器 → 真实 EltdxConfig/EltdxParser → mock 客户端 → 引擎入口的全链路。

覆盖点（T06 契约核对项）：

* `attach_eltdx_parser` 用 `load_parser_config` + `build_from_config` 构造解析器
  （与 `EltdxParser.from_config` 等价，契约第九节要求经 build_from_config 实例化）；
* 注册前调用 `init(engine)`，注册走原生拼写的 `add_exetended_parser`；
* 解析器真的能建订阅、把上游记录变成 tick 并 `push_quote_from_extended_parser`
  （uProcFlag 固定 1）；
* 退出路径 `release_eltdx_parser` 幂等、有墙钟上限，超时返回 False（main() 据此硬退出）。
"""

from __future__ import annotations

import threading
import time

from e2e_support import MockFactory, RecordingEngine, load_quote_records, wait_until, write_parser_config

from wtpy.apps.EltdxConfig import load_parser_config
from wtpy.apps.EltdxParser import WORKER_THREAD_NAME, EltdxParser


class MockFactoryProxy:
    """适配 `MockFactory` 的关键字签名，让解析器的调用点保持原样。

    启动器按契约用 `build_from_config` 构造解析器，构造参数里没有 client_factory，
    因此 T06 在类级别替换 `_create_client`：被测代码路径（含 timeout 传参）保持真实。
    """

    def __init__(self) -> None:
        self._factory = MockFactory()
        self.calls = self._factory.calls
        self.clients = self._factory.clients

    def __call__(self, codes, pool_size):
        # 类属性被设成已绑定方法，这里收到的就是解析器实际传入的 (codes, pool_size)。
        return self._factory(codes=codes, pool_size=pool_size, timeout=None)


def test_attach_registers_parser_and_pushes_tick(monkeypatch, enabled_document, launcher):
    proxy = MockFactoryProxy()
    monkeypatch.setattr(EltdxParser, "_create_client", proxy.__call__)
    engine = RecordingEngine()

    parser = launcher.attach_eltdx_parser(engine)
    assert isinstance(parser, EltdxParser)
    assert parser.id() == "eltdx"
    assert engine.parsers == [parser]
    # init(engine) 的效果由下面「tick 能直达引擎」验证，不再断言私有引用。

    try:
        parser.connect()
        wait_until(
            lambda: bool(proxy.clients) and bool(proxy.clients[-1].subscriptions),
            message="mock 订阅未建立",
        )
        subscription = proxy.clients[-1].subscriptions[-1]
        assert python_codes(subscription.codes) == ["sh600000"]

        subscription.push(load_quote_records()[0])
        wait_until(lambda: bool(engine.pushes), message="引擎未收到 tick")

        push = engine.pushes[0]
        assert push["parser_id"] == "eltdx"
        assert push["proc_flag"] == 1, "uProcFlag 必须固定为 1（完整快照）"
        # 原生签名是 WTSTickStruct*：必须 byref 传指针，按值传结构体会在真实引擎里踩栈。
        assert push["is_pointer"] is True, "必须传 WTSTickStruct 指针（byref），不能按值传结构体"
        assert push["pointer_null"] is False, "推送的指针不得为 NULL"
        assert all(item["is_pointer"] for item in engine.pushes), "每次 push 都必须是指针"
        tick = engine.tick(0)
        assert tick.exchg == b"SSE"
        assert tick.code == b"600000"
    finally:
        assert launcher.release_eltdx_parser(parser) is True

    assert not [
        thread for thread in threading.enumerate() if thread.name == WORKER_THREAD_NAME and thread.is_alive()
    ], "release 后不得残留 worker 线程"
    # release 幂等：重复释放（含 None）不得抛错。
    assert launcher.release_eltdx_parser(parser) is True
    assert launcher.release_eltdx_parser(None) is True


def python_codes(codes):
    return [str(code) for code in codes]


def test_attach_uses_same_config_as_from_config(enabled_document):
    """启动器与 `from_config` 必须得到同一份校验后的配置（防止两套解析分叉）。"""
    expected = load_parser_config(enabled_document)
    parser = EltdxParser.from_config(enabled_document)
    try:
        assert parser.id() == expected.parser_id == "eltdx"
        assert parser._config is not None and parser._config.to_dict() == expected.to_dict()
    finally:
        parser.release()


def test_disabled_document_registers_nothing(monkeypatch, tmp_path, launcher):
    document = write_parser_config(tmp_path / "eltdx.yaml", enabled=False)
    monkeypatch.setenv("WTPY_ELTDX_CONFIG", str(document))
    proxy = MockFactoryProxy()
    monkeypatch.setattr(EltdxParser, "_create_client", proxy.__call__)
    engine = RecordingEngine()

    assert launcher.attach_eltdx_parser(engine) is None
    assert engine.parsers == []
    assert proxy.calls == [], "enabled=false 不得建连"


def test_switch_off_beats_enabled_document(monkeypatch, enabled_document, launcher):
    monkeypatch.setenv("WTPY_ELTDX_ENABLED", "0")
    proxy = MockFactoryProxy()
    monkeypatch.setattr(EltdxParser, "_create_client", proxy.__call__)
    engine = RecordingEngine()

    assert launcher.attach_eltdx_parser(engine) is None
    assert engine.parsers == []
    assert proxy.calls == []


def test_release_reports_timeout_without_hanging(monkeypatch, launcher):
    """release 必须有墙钟上限：超时返回 False，main() 才敢硬退出。"""

    class HangingParser:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def disconnect(self) -> None:
            self.calls.append("disconnect")
            time.sleep(1.0)

        def release(self) -> None:
            self.calls.append("release")

    monkeypatch.setattr(launcher, "ELTDX_RELEASE_TIMEOUT", 0.05)
    monkeypatch.setattr(launcher, "STOP_DEADLINE", 0.5)
    parser = HangingParser()

    started = time.monotonic()
    assert launcher.release_eltdx_parser(parser) is False
    elapsed = time.monotonic() - started
    assert elapsed < 0.9, "release 不得被卡死的解析器拖住"
    assert parser.calls == ["disconnect", "release"], "两步都要尝试，不能因超时短路"
