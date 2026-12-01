"""eltdx 实时行情扩展解析器（T02）。

职责边界
--------
只实现 wtpy.ExtModuleDefs.BaseExtParser 的扩展点，不修改 WonderTrader 核心、ABI 或
T01 冻结的公共契约（docs/plans/eltdx-interface-contract.md）。市场/代码/单位/时间/
五档/去重/健康指标全部复用 wtpy.apps.EltdxCommon，解析器只负责生命周期、后台 worker、
动态订阅与断线恢复。

线程模型
--------
* connect() 只启动一个守护线程 'eltdx-parser-worker'，网络阻塞只发生在这个线程里；
  原生回调线程永远不会阻塞在 run() 上。
* subscribe() / unsubscribe() 只加锁改目标集合，并记录一个去抖截止时间；worker 在去抖
  窗口结束后整体重建订阅，避免逐条增删造成的抖动与连接泄漏。
* 推送回调在 worker 线程内同步执行：一条记录一次
  push_quote_from_extended_parser，uProcFlag 固定 DEFAULT_PROC_FLAG（=1，完整快照）。
* disconnect() / release() 幂等：先置停止位并用 stop() 打断 run_once，再带超时 join，
  满足容器 25 秒内停止的要求。

去重与基线
----------
去重键是上游全码，值是 quote_fingerprint（内容指纹，不含本机时间与毫秒）。跨交易日
（Asia/Shanghai 会话日期变化）以及每次重建订阅（重连、动态重建）都会清空基线：重连后
上游会重发当前快照，若沿用旧基线，真实的新 tick 会被误判为重复而丢失。

订阅策略
--------
首期默认只订阅配置里显式给出的 codes；引擎（WtDtWrapper.on_parser_sub）会广播
stocks.json 的全市场代码，这些广播在未显式开启 extras.accept_engine_subscriptions=true
时一律安全忽略（计入 ignored_codes/ignored_total），不会新增上游连接。需要由引擎驱动
订阅的部署，在 eltdx.yaml 的 extras 里显式打开该开关；codes 为空且未开启时目标集合
保持 0，绝不会隐式订阅全市场。

原生边界
--------
subscribe/unsubscribe/connect/disconnect/release/init 以及推送回调与 on_error 回调都
可能由 ctypes/原生线程直接调用。这些入口一律吞掉异常（去重告警 + ignored 计数），
绝不能让异常穿过原生栈——ctypes 回调里逸出的异常会终止进程。引擎会广播 DCE/未知市场
等非目标代码，这类输入应被安全忽略，不影响已订阅的 SSE/SZSE 代码。
"""
from __future__ import annotations

import importlib
import logging
import threading
import time
from ctypes import byref
from datetime import datetime
from typing import Any, Callable, Iterable, Mapping

from ..ExtModuleDefs import BaseExtParser
from ..WtCoreDefs import WTSTickStruct
from .EltdxCommon import (
    DEFAULT_PROC_FLAG,
    INSTRUMENT_TYPES,
    SHANGHAI_TZ,
    EltdxCodeError,
    EltdxConfigError,
    EltdxError,
    EltdxRecordError,
    EltdxUnitError,
    HealthMetrics,
    quote_fingerprint,
    quote_to_tick_fields,
    require_eltdx,
    split_full_code,
    to_eltdx_full_code,
    to_wt_full_code,
    today_shanghai,
)
from .EltdxConfig import (
    DEFAULT_PARSER_ID,
    EltdxParserConfig,
    build_from_config,
    load_parser_config,
)

#: 后台 worker 线程名，便于运维与测试定位。
WORKER_THREAD_NAME = "eltdx-parser-worker"
#: 单轮 run_once 的阻塞上限（秒），决定 stop/subscribe 的响应速度。
DEFAULT_POLL_TIMEOUT = 0.2
MAX_POLL_TIMEOUT = 5.0
#: 目标集合为空时的空闲轮询间隔（秒）。
DEFAULT_IDLE_WAIT = 0.2
#: 默认去抖窗口（秒），可被配置 subscribe_debounce_ms 覆盖。
DEFAULT_DEBOUNCE_SEC = 0.2
#: disconnect 默认等待 worker 退出的超时（秒），远小于容器 25 秒要求。
DEFAULT_STOP_TIMEOUT = 5.0
MAX_STOP_TIMEOUT = 20.0
#: 上游每个连接承载的代码数，超过则需要更多连接。
CODES_PER_CONNECTION = 100
#: 订阅自动重新激活的间隔（秒），沿用上游默认值。
DEFAULT_REACTIVATE_INTERVAL = 7.0
#: 去重表的硬上限，防止长时间运行内存无界增长。
MAX_DEDUPE_ENTRIES = 50000
#: 被安全忽略的代码/入口键上限，避免引擎广播大量非目标代码时内存无界增长。
MAX_IGNORED_CODES = 4096
#: EltdxParserConfig.extras 中的引擎驱动订阅开关；默认关闭，只订阅显式 codes。
ENGINE_SUBSCRIPTION_KEY = "accept_engine_subscriptions"
#: 记录级错误码：这些错误计入 record_errors。
RECORD_ERROR_CODES = frozenset(
    {"eltdx.record", "eltdx.time", "eltdx.code", "eltdx.market", "eltdx.unit"}
)
#: 推送队列溢出（上游丢包）的错误类型名。
GAP_ERROR_NAMES = frozenset({"PushOverflowError"})
#: 需要重建连接的传输层错误类型名（不导入 eltdx，保持离线可测）。
TRANSPORT_ERROR_NAMES = frozenset(
    {
        "TransportError",
        "ConnectionClosedError",
        "ResponseTimeoutError",
        "PoolBusyError",
        "ProtocolError",
        "HandshakeError",
        "TransportCloseTimeoutError",
    }
)
#: WTSTickStruct 中需要按 ASCII 字节写入的字段。
TEXT_TICK_FIELDS = frozenset({"exchg", "code"})

_logger = logging.getLogger(__name__)

__all__ = ["EltdxParser", "WORKER_THREAD_NAME"]


def _as_positive_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or value is None:
        raise EltdxConfigError("%s 必须是数值" % (name,), detail={name: value})
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise EltdxConfigError("%s 必须是数值" % (name,), detail={name: value}) from None
    if number != number or number in (float("inf"), float("-inf")) or number <= 0.0:
        raise EltdxConfigError("%s 必须是正的有限数值" % (name,), detail={name: value})
    return number


def _as_positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or value is None:
        raise EltdxConfigError("%s 必须是正整数" % (name,), detail={name: value})
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise EltdxConfigError("%s 必须是正整数" % (name,), detail={name: value}) from None
    if number <= 0:
        raise EltdxConfigError("%s 必须是正整数" % (name,), detail={name: value})
    return number


def _classify_error(exc: BaseException) -> str:
    """按类型名把上游异常分为 gap / transport / callback 三类。

    不导入 eltdx 也能工作：mock 测试只需定义同名异常类。
    """
    name = type(exc).__name__
    if name in GAP_ERROR_NAMES:
        return "gap"
    if name in TRANSPORT_ERROR_NAMES:
        return "transport"
    module = getattr(type(exc), "__module__", "") or ""
    if module.split(".")[0] == "eltdx":
        return "transport"
    return "callback"


class _EngineSubscriptionDisabled(Exception):
    """内部标记：未开启引擎驱动订阅时忽略引擎广播。"""


def _coerce_switch(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "yes", "on", "1"):
            return True
        if text in ("false", "no", "off", "0", ""):
            return False
    raise EltdxConfigError("%s 必须是布尔值" % (name,), detail={name: value})


def _config_switch(config: Any, key: str, default: bool = False) -> bool:
    """读 extras 开关：既支持平铺未知键，也支持嵌套 extras: {...} 写法。"""
    if config is None:
        return default
    extras = getattr(config, "extras", None) or {}
    if key in extras:
        return _coerce_switch(extras[key], "extras.%s" % (key,))
    nested = extras.get("extras")
    if isinstance(nested, Mapping) and key in nested:
        return _coerce_switch(nested[key], "extras.%s" % (key,))
    return default


def _safe_text(value: Any, limit: int = 64) -> str:
    """把任意输入压成可安全记录的短文本（原生异常路径也可能收到怪对象）。"""
    try:
        text = value if isinstance(value, str) else str(value)
    except BaseException:
        return "<unprintable>"
    return text[:limit]


def _record_full_code(record: Any) -> str:
    """取出记录的上游全码；优先 full_code，退回 exchange+code。"""
    if isinstance(record, Mapping):
        full_code = record.get("full_code")
        exchange = record.get("exchange")
        code = record.get("code")
    else:
        full_code = getattr(record, "full_code", None)
        exchange = getattr(record, "exchange", None)
        code = getattr(record, "code", None)
    if full_code is not None:
        market, normalized = split_full_code(full_code)
        return to_eltdx_full_code(market, normalized)
    if exchange is None or code is None:
        raise EltdxCodeError(
            "记录缺少 full_code 或 exchange/code", detail={"record": repr(record)[:200]}
        )
    return to_eltdx_full_code(exchange, code)


def _build_tick(fields: Mapping[str, Any]) -> WTSTickStruct:
    """把字段字典写入 WTSTickStruct；ABI 槽位与类型由 T01 冻结，不改动。"""
    tick = WTSTickStruct()
    for name, value in fields.items():
        if not hasattr(tick, name):
            raise EltdxRecordError("WTSTickStruct 缺少字段 %r" % (name,), detail={"field": name})
        if name in TEXT_TICK_FIELDS:
            setattr(tick, name, str(value).encode("ascii"))
        else:
            setattr(tick, name, value)
    return tick


class _SubscriptionRound:
    """一次订阅会话的运行时状态，只由 worker 线程读写。"""

    __slots__ = ("client", "subscription", "codes", "failed", "error")

    def __init__(self, client: Any, subscription: Any, codes: Iterable[str]) -> None:
        self.client = client
        self.subscription = subscription
        self.codes = frozenset(codes)
        self.failed = False
        self.error: BaseException | None = None


class EltdxParser(BaseExtParser):
    """eltdx 实时行情扩展解析器：后台 worker + 动态订阅 + 断线恢复。"""

    def __init__(
        self,
        id: str = DEFAULT_PARSER_ID,
        *,
        codes: Iterable[str] | None = None,
        timeout: float = 3.0,
        pool_size: int = 2,
        lot_size: float = 100.0,
        sec_type: str = "stock",
        allow_bj: bool = False,
        allow_convertible_bond: bool = False,
        config: EltdxParserConfig | None = None,
        accept_engine_subscriptions: bool | None = None,
        client_factory: Callable[..., Any] | None = None,
        clock: Callable[[], float] | None = None,
        poll_timeout: float = DEFAULT_POLL_TIMEOUT,
        debounce_seconds: float | None = None,
        backoff_initial: float | None = None,
        backoff_max: float | None = None,
        max_attempts: int | None = None,
        stop_timeout: float = DEFAULT_STOP_TIMEOUT,
        reactivate_interval: float = DEFAULT_REACTIVATE_INTERVAL,
    ) -> None:
        super().__init__(id)
        if config is not None and not isinstance(config, EltdxParserConfig):
            raise EltdxConfigError(
                "config 必须是 EltdxParserConfig", detail={"config": type(config).__name__}
            )
        self._config = config
        self._timeout = _as_positive_float(timeout, "timeout")
        self._pool_size = _as_positive_int(pool_size, "pool_size")
        self._lot_size = _as_positive_float(lot_size, "lot_size")
        normalized_sec_type = str(sec_type).strip().lower() if sec_type is not None else "stock"
        if normalized_sec_type not in INSTRUMENT_TYPES:
            raise EltdxConfigError("未知品种类型 %r" % (sec_type,), detail={"sec_type": sec_type})
        self._sec_type = normalized_sec_type
        if accept_engine_subscriptions is None:
            accept_engine_subscriptions = _config_switch(config, ENGINE_SUBSCRIPTION_KEY)
        self._accept_engine_subscriptions = _coerce_switch(
            accept_engine_subscriptions, ENGINE_SUBSCRIPTION_KEY
        )
        self._allow_bj = bool(allow_bj)
        self._allow_convertible_bond = bool(allow_convertible_bond)
        if self._sec_type == "convertible_bond" and not self._allow_convertible_bond:
            raise EltdxUnitError(
                "可转债未完成单位验收，必须显式 allow_convertible_bond=True",
                detail={"sec_type": sec_type},
            )
        if config is not None:
            debounce = config.subscribe_debounce_ms / 1000.0
            backoff_init = config.reconnect_backoff_initial
            backoff_ceiling = config.reconnect_backoff_max
            max_rounds = config.reconnect_max_attempts
            enabled = config.enabled
        else:
            debounce = DEFAULT_DEBOUNCE_SEC
            backoff_init = 1.0
            backoff_ceiling = 30.0
            max_rounds = 0
            enabled = True
        self._debounce_seconds = max(
            0.0, float(debounce if debounce_seconds is None else debounce_seconds)
        )
        self._backoff_initial = max(
            0.0, float(backoff_init if backoff_initial is None else backoff_initial)
        )
        self._backoff_max = max(
            self._backoff_initial, float(backoff_ceiling if backoff_max is None else backoff_max)
        )
        self._max_attempts = int(max_rounds if max_attempts is None else max_attempts)
        if self._max_attempts < 0:
            raise EltdxConfigError("max_attempts 不能为负", detail={"max_attempts": max_attempts})
        self._poll_timeout = min(max(float(poll_timeout), 0.005), MAX_POLL_TIMEOUT)
        self._stop_timeout = min(max(float(stop_timeout), 0.05), MAX_STOP_TIMEOUT)
        self._reactivate_interval = float(reactivate_interval)
        self._client_factory = client_factory
        self._clock = clock if clock is not None else time.time

        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._worker: threading.Thread | None = None
        self._round: _SubscriptionRound | None = None
        self._round_seq = 0
        self._targets: dict[str, str] = {}
        self._dedupe: dict[str, str] = {}
        self._ignored_codes: dict[str, int] = {}
        self._ignored_overflow = 0
        self._engine_broadcast_warned = False
        self._session_date = 0
        self._rebuild_after = time.monotonic()
        self._last_error: BaseException | None = None
        self._engine: Any = None
        self._metrics = HealthMetrics(enabled=enabled, clock=self._clock)

        for code in codes or ():
            key, wt_code = self._normalize(code)
            self._targets[key] = wt_code
        if not self._accept_engine_subscriptions:
            _logger.info(
                "eltdx 引擎驱动订阅关闭：只订阅显式 codes（%d 只），引擎广播将被忽略",
                len(self._targets),
            )
        self._metrics.set_gauge("subscribed_codes", float(len(self._targets)))
        self._metrics.set_gauge("dedupe_entries", 0.0)

    # -- 基类扩展点（原生调用边界：任何异常都不得逸出）-------------------
    def init(self, engine: Any) -> None:
        """注入引擎；不建立任何网络连接。原生入口不抛异常。"""
        self._guard("init", lambda: self._apply_engine(engine))

    def _apply_engine(self, engine: Any) -> None:
        super().init(engine)
        self._engine = engine

    @classmethod
    def from_config(cls, path: Any, parser_id: str = DEFAULT_PARSER_ID) -> "EltdxParser":
        """按冻结契约从 YAML 构造实例；enabled=false 时抛 EltdxConfigError。"""
        config = load_parser_config(path, parser_id=parser_id)
        return build_from_config(cls, config)

    def connect(self) -> None:
        """幂等启动后台 worker（守护线程），不在调用线程里联网。原生入口不抛异常。"""
        self._guard("connect", self._start_worker)

    def _start_worker(self) -> None:
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._stop.clear()
            self._wake.clear()
            self._rebuild_after = time.monotonic()
            worker = threading.Thread(
                target=self._run_worker, name=WORKER_THREAD_NAME, daemon=True
            )
            self._worker = worker
        self._metrics.mark_running(True)
        worker.start()

    def disconnect(self) -> None:
        """幂等停止 worker：置停止位、打断 run_once、带超时 join。原生入口不抛异常。"""
        self._guard("disconnect", self._stop_worker)

    def _stop_worker(self) -> None:
        with self._lock:
            worker = self._worker
            current = self._round
            self._stop.set()
        self._wake.set()
        if current is not None:
            self._stop_subscription(current)
        if worker is not None and worker is not threading.current_thread():
            worker.join(self._stop_timeout)
        with self._lock:
            alive = worker is not None and worker.is_alive()
            if not alive:
                if self._worker is worker:
                    self._worker = None
                self._stop.clear()
        if alive:
            _logger.warning("eltdx worker 未在 %.1f 秒内退出，等待其自行收尾", self._stop_timeout)
        else:
            self._metrics.set_gauge("connections", 0.0)
            self._metrics.mark_running(False)

    def release(self) -> None:
        """释放：停止 worker 并清空目标集合与基线，可重复调用。原生入口不抛异常。"""
        self._guard("release", self._release_resources)

    def _release_resources(self) -> None:
        self._stop_worker()
        with self._lock:
            self._targets.clear()
            self._dedupe.clear()
            self._engine = None
        self._metrics.set_gauge("subscribed_codes", 0.0)
        self._metrics.set_gauge("dedupe_entries", 0.0)
        self._metrics.set_gauge("connections", 0.0)
        self._metrics.mark_running(False)

    def subscribe(self, fullCode: str) -> None:
        """加入订阅目标；默认只接受显式配置的 codes，引擎广播安全忽略、不抛异常。"""
        if not self._accept_engine_subscriptions:
            try:
                self._record_ignored(
                    "subscribe", fullCode, _EngineSubscriptionDisabled(), expected=True
                )
            except BaseException:
                pass
            return
        self._guard("subscribe", lambda: self._add_target(fullCode), fullCode)

    def _add_target(self, fullCode: Any) -> None:
        key, wt_code = self._normalize(fullCode)
        with self._lock:
            if key in self._targets:
                return
            self._targets[key] = wt_code
            self._rebuild_after = time.monotonic() + self._debounce_seconds
            count = len(self._targets)
        self._metrics.set_gauge("subscribed_codes", float(count))
        self._wake.set()

    def unsubscribe(self, fullCode: str) -> None:
        """移除订阅目标；非法代码安全忽略，原生入口不抛异常。"""
        self._guard("unsubscribe", lambda: self._remove_target(fullCode), fullCode)

    def _remove_target(self, fullCode: Any) -> None:
        key, _ = self._normalize(fullCode)
        with self._lock:
            if key not in self._targets:
                return
            self._targets.pop(key, None)
            self._rebuild_after = time.monotonic() + self._debounce_seconds
            count = len(self._targets)
        self._metrics.set_gauge("subscribed_codes", float(count))
        self._wake.set()

    # -- 诊断接口 -------------------------------------------------------
    def health(self) -> dict[str, Any]:
        """返回冻结契约的健康输出：schema/status/counters/gauges。"""
        return self._metrics.health(now=self._clock())

    def status(self) -> str:
        """返回 ok/degraded/stale/failed 结论。"""
        return self._metrics.status(now=self._clock())

    @property
    def metrics(self) -> HealthMetrics:
        """健康指标容器（只读用途）。"""
        return self._metrics

    @property
    def accept_engine_subscriptions(self) -> bool:
        """是否接受引擎广播订阅（extras.accept_engine_subscriptions，默认 False）。"""
        return self._accept_engine_subscriptions

    def active_subscription(self) -> Any:
        """当前订阅对象；无连接时返回 None（只读诊断用）。"""
        with self._lock:
            current = self._round
        return None if current is None else current.subscription

    def __repr__(self) -> str:
        worker = self._worker
        return "<EltdxParser id=%r targets=%d running=%s>" % (
            self.id(),
            len(self._targets),
            bool(worker is not None and worker.is_alive()),
        )

    # -- 原生边界保护与忽略指标 -----------------------------------------
    def _guard(self, action: str, func: Callable[[], None], code: Any = None) -> None:
        """执行原生回调入口；异常只记录不外抛（ctypes 回调抛异常会终止进程）。"""
        try:
            func()
        except BaseException as exc:  # noqa: BLE001 - 原生边界必须吞掉所有异常
            try:
                self._record_ignored(action, code, exc)
            except BaseException:  # 记录失败也不能让异常逸出原生栈
                _logger.debug("eltdx 忽略记录失败", exc_info=True)

    def _record_ignored(
        self, action: str, code: Any, exc: BaseException, *, expected: bool = False
    ) -> None:
        """去重记录被忽略的代码/入口：同一键只计数；告警按类型去重。

        expected=True 表示「按订阅策略本就该忽略」的引擎广播：只计数 + debug，
        并发一条汇总 WARNING，避免 stocks.json 全市场广播刷屏。
        """
        key = _safe_text(code) if code is not None else "<%s>" % (action,)
        first = False
        warn_broadcast = False
        try:
            with self._lock:
                if key in self._ignored_codes:
                    self._ignored_codes[key] += 1
                elif len(self._ignored_codes) < MAX_IGNORED_CODES:
                    self._ignored_codes[key] = 1
                    first = True
                else:
                    self._ignored_overflow += 1
                if expected and not self._engine_broadcast_warned:
                    self._engine_broadcast_warned = True
                    warn_broadcast = True
        except BaseException:
            return
        if expected:
            if warn_broadcast:
                _logger.warning(
                    "eltdx 忽略引擎广播订阅（首个代码 %r）：仅订阅显式 codes；"
                    "如需引擎驱动订阅请设置 extras.accept_engine_subscriptions=true",
                    key,
                )
            else:
                _logger.debug("eltdx 再次忽略引擎广播 %r", key)
            return
        if first:
            _logger.warning("eltdx 忽略 %s 的非法输入 %r：%s", action, key, exc)
        else:
            _logger.debug("eltdx 再次忽略 %s 的非法输入 %r：%s", action, key, exc)

    def ignored_codes(self) -> dict[str, int]:
        """被安全忽略的代码/入口及次数（不在冻结健康 schema 内，供诊断）。"""
        with self._lock:
            return dict(self._ignored_codes)

    def ignored_total(self) -> int:
        """被安全忽略的总次数（含超出键上限的溢出计数）。"""
        with self._lock:
            return sum(self._ignored_codes.values()) + self._ignored_overflow

    # -- 内部：代码规范化 -----------------------------------------------
    def _normalize(self, fullCode: Any) -> tuple[str, str]:
        market, code = split_full_code(fullCode)
        wt_code = to_wt_full_code(market, code, allow_bj=self._allow_bj)
        return to_eltdx_full_code(market, code), wt_code

    def _target_codes(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._targets)

    def _current_round(self) -> _SubscriptionRound | None:
        with self._lock:
            return self._round

    def _pool_size_for(self, count: int) -> int:
        required = max(1, (int(count) + CODES_PER_CONNECTION - 1) // CODES_PER_CONNECTION)
        return max(required, self._pool_size)

    # -- 内部：worker ---------------------------------------------------
    def _run_worker(self) -> None:
        self._metrics.mark_running(True)
        self._metrics.set_gauge("connections", 0.0)
        backoff = self._backoff_initial
        recovering = False
        attempts = 0
        try:
            while not self._stop.is_set():
                self._roll_session()
                targets = self._target_codes()
                current = self._current_round()
                if current is not None and frozenset(targets) != current.codes:
                    if not targets or time.monotonic() >= self._rebuild_after:
                        self._close_round("rebuild")
                        self._metrics.incr("subscribe_rebuilds")
                    else:
                        # 去抖窗口内继续消费旧订阅，避免行情空窗
                        if not self._pump():
                            recovering = True
                        continue
                if not targets:
                    self._close_round("idle")
                    self._sleep(DEFAULT_IDLE_WAIT)
                    continue
                if self._current_round() is None and time.monotonic() < self._rebuild_after:
                    # 初次订阅也走同一个去抖窗口，避免启动瞬间的订阅风暴
                    self._sleep(min(self._debounce_seconds, DEFAULT_IDLE_WAIT))
                    continue
                if self._current_round() is None:
                    if self._open_round(targets):
                        if recovering:
                            self._metrics.incr("reconnects")
                            recovering = False
                        attempts = 0
                        backoff = self._backoff_initial
                    else:
                        recovering = True
                        attempts += 1
                        if self._max_attempts > 0 and attempts >= self._max_attempts:
                            _logger.error("eltdx 连续重连 %d 次失败，worker 退出", attempts)
                            break
                        self._sleep(backoff)
                        backoff = min(
                            max(backoff * 2.0, self._backoff_initial), self._backoff_max
                        )
                    continue
                if not self._pump():
                    recovering = True
                    attempts += 1
                    if self._max_attempts > 0 and attempts >= self._max_attempts:
                        _logger.error("eltdx 推送连续失败 %d 次，worker 退出", attempts)
                        break
                    self._sleep(backoff)
                    backoff = min(max(backoff * 2.0, self._backoff_initial), self._backoff_max)
                else:
                    attempts = 0
                    backoff = self._backoff_initial
        except BaseException:
            _logger.exception("eltdx worker 异常退出")
        finally:
            self._close_round("shutdown")
            self._metrics.set_gauge("connections", 0.0)
            self._metrics.mark_running(False)
            with self._lock:
                if self._worker is threading.current_thread():
                    self._worker = None

    def _open_round(self, codes: tuple[str, ...]) -> bool:
        pool_size = self._pool_size_for(len(codes))
        client: Any = None
        try:
            client = self._create_client(codes, pool_size)
            subscription = client.quotes.subscribe(
                list(codes),
                self._handle_record,
                timeout=self._timeout,
                filter_codes=True,
                on_error=self._on_subscription_error,
                reactivate_interval=self._reactivate_interval,
            )
            page = subscription.activate()
        except BaseException as exc:
            self._last_error = exc
            _logger.warning("eltdx 建立订阅失败：%s", exc)
            if client is not None:
                self._close_client(client)
            return False
        round_state = _SubscriptionRound(client, subscription, codes)
        with self._lock:
            self._round = round_state
        restarted = self._round_seq > 0
        self._round_seq += 1
        if restarted:
            # 重连/重建后上游会重发快照，必须重建基线，否则真实 tick 会被误判为重复
            self._reset_baseline()
            self._metrics.incr("snapshots_resynced")
        self._metrics.set_gauge("connections", 1.0)
        _logger.info(
            "eltdx 订阅已建立：%d 只代码，连接池 %d，第 %d 次会话",
            len(codes),
            pool_size,
            self._round_seq,
        )
        self._dispatch_page(page)
        return True

    def _create_client(self, codes: tuple[str, ...], pool_size: int) -> Any:
        if self._client_factory is not None:
            return self._client_factory(
                codes=list(codes), pool_size=pool_size, timeout=self._timeout
            )
        require_eltdx()
        module = importlib.import_module("eltdx")
        client_cls = getattr(module, "TdxClient", None)
        if client_cls is None:
            raise EltdxError("eltdx 未导出 TdxClient", code="eltdx.dependency")
        return client_cls(timeout=self._timeout, pool_size=pool_size)

    def _pump(self) -> bool:
        current = self._current_round()
        if current is None:
            return True
        if current.failed or current.error is not None:
            self._close_round("error")
            return False
        try:
            current.subscription.run_once(timeout=self._poll_timeout)
        except BaseException as exc:
            self._record_round_error(exc)
            self._close_round("error")
            return False
        return True

    def _close_round(self, reason: str) -> None:
        with self._lock:
            current = self._round
            self._round = None
        self._metrics.set_gauge("connections", 0.0)
        if current is None:
            return
        self._stop_subscription(current)
        self._close_client(current.client)
        _logger.info("eltdx 订阅已关闭：%s", reason)

    def _stop_subscription(self, current: _SubscriptionRound) -> None:
        subscription = current.subscription
        for action in ("stop", "close"):
            method = getattr(subscription, action, None)
            if callable(method):
                try:
                    method()
                except BaseException:
                    _logger.debug("eltdx subscription.%s 失败", action, exc_info=True)

    def _close_client(self, client: Any) -> None:
        method = getattr(client, "close", None)
        if callable(method):
            try:
                method()
            except BaseException:
                _logger.debug("eltdx client.close 失败", exc_info=True)

    def _dispatch_page(self, page: Any) -> None:
        records = getattr(page, "records", None)
        if records is None and isinstance(page, (list, tuple)):
            records = page
        if not records:
            return
        for record in records:
            self._handle_record(record)

    def _sleep(self, seconds: float) -> None:
        deadline = time.monotonic() + max(0.0, float(seconds))
        while True:
            if self._stop.is_set():
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                return
            self._wake.wait(min(remaining, 0.2))
            self._wake.clear()

    # -- 内部：回调与映射 -----------------------------------------------
    def _on_subscription_error(self, exc: BaseException) -> None:
        """上游 on_error 回调（原生线程）：只记录并标记失败，绝不外抛。"""
        try:
            self._handle_round_error(exc)
        except BaseException:
            _logger.exception("eltdx on_error 回调自身异常（已吞掉，避免终止进程）")

    def _handle_round_error(self, exc: BaseException) -> None:
        self._record_round_error(exc)
        current = self._current_round()
        if current is not None:
            current.failed = True
            current.error = exc
        self._wake.set()

    def _record_round_error(self, exc: BaseException) -> None:
        self._last_error = exc
        kind = _classify_error(exc)
        if kind == "gap":
            self._metrics.incr("push_gaps")
            _logger.warning("eltdx 推送队列溢出，快照基线将重建：%s", exc)
        elif kind == "callback":
            self._metrics.incr("callback_errors")
            _logger.warning("eltdx 推送回调异常：%s", exc)
        else:
            _logger.warning("eltdx 连接异常，准备重连：%s", exc)

    def _handle_record(self, record: Any) -> None:
        """单条上游记录：映射、去重、推送；原生回调线程内绝不抛出异常。"""
        try:
            self._process_record(record)
        except BaseException:
            self._safe_incr("callback_errors")
            _logger.exception("eltdx 推送回调异常（已吞掉，避免终止进程）")

    def _process_record(self, record: Any) -> None:
        engine = self._engine
        if engine is None:
            self._safe_incr("callback_errors")
            _logger.warning("eltdx 回调触发时尚未 init(engine)，记录被丢弃")
            return
        self._safe_incr("ticks_received")
        try:
            self._roll_session()
            key = _record_full_code(record)
            with self._lock:
                subscribed = key in self._targets
            if not subscribed:
                # 已退订或不在目标集合内的代码：直接丢弃，不计入任何异常
                return
            fingerprint = quote_fingerprint(record, session_date=self._session_date)
            if self._dedupe.get(key) == fingerprint:
                self._metrics.incr("ticks_dropped_duplicate")
                return
            fields = quote_to_tick_fields(
                record,
                session_date=self._session_date,
                lot_size=self._lot_size,
                sec_type=self._sec_type,
                allow_bj=self._allow_bj,
                allow_convertible_bond=self._allow_convertible_bond,
            )
            tick = _build_tick(fields)
            # 原生签名是 WTSTickStruct*（POINTER），WtDtWrapper.parser_push_quote 没有
            # 设置 argtypes：直接传结构体实例会按值编组，C 端把结构体首字节当指针解引用
            # 而 SIGSEGV（D-2）。必须显式 byref，与 demos/* 的既有写法一致。
            engine.push_quote_from_extended_parser(self.id(), byref(tick), DEFAULT_PROC_FLAG)
        except EltdxError as exc:
            self._metrics.incr("ticks_dropped_invalid")
            if exc.code in RECORD_ERROR_CODES:
                self._metrics.incr("record_errors")
            _logger.warning("eltdx 记录被拒绝（%s）：%s", exc.code, exc)
            return
        except BaseException:
            self._metrics.incr("callback_errors")
            _logger.exception("eltdx 推送回调异常")
            return
        self._remember(key, fingerprint)
        self._metrics.incr("ticks_pushed")
        self._metrics.mark_tick(
            action_date=fields["action_date"], action_time=fields["action_time"]
        )

    def _safe_incr(self, name: str) -> None:
        """计数异常不得影响原生回调；指标名是冻结的，正常不会失败。"""
        try:
            self._metrics.incr(name)
        except BaseException:
            pass

    def _remember(self, key: str, fingerprint: str) -> None:
        dedupe = self._dedupe
        dedupe[key] = fingerprint
        if len(dedupe) > MAX_DEDUPE_ENTRIES:
            overflow = len(dedupe) - MAX_DEDUPE_ENTRIES
            for stale in list(dedupe)[:overflow]:
                dedupe.pop(stale, None)
        self._metrics.set_gauge("dedupe_entries", float(len(dedupe)))

    def _reset_baseline(self) -> None:
        self._dedupe.clear()
        self._metrics.set_gauge("dedupe_entries", 0.0)

    def _roll_session(self) -> None:
        """按 Asia/Shanghai 会话日期滚动；跨日清空去重基线。"""
        current = today_shanghai(datetime.fromtimestamp(self._clock(), SHANGHAI_TZ))
        if current == self._session_date:
            return
        previous = self._session_date
        self._session_date = current
        self._reset_baseline()
        if previous:
            _logger.info("eltdx 跨交易日 %s -> %s，已重置去重基线", previous, current)
