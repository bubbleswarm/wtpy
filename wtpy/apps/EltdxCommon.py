"""eltdx 接入公共契约层。

本模块是 T01 冻结的公共契约实现：代码/市场映射、数量单位、日期时间、
五档槽位、uProcFlag、内容指纹、JSON/SHA-256 工具、健康指标与依赖版本校验。

约束（不得破坏）：

* 纯 Python 标准库，模块导入不 import eltdx、不联网、不读写磁盘；
* 不改变 WTSTickStruct/WTSBarStruct 或任何 WT 原生 ABI；
* 不猜测未知语义（涨跌停、交易日、数量单位），未知一律拒绝并计数；
* 所有错误带稳定的 code，供健康指标与日志分类统计。

字段口径来自上游固定提交 b6ed3ea30f4d4cb48535672f72102bae10429931
的 docs/methods/7709-增量刷新推送队列.md：QuoteRefreshRecord 的
total_hand/current_hand/QuoteLevel.volume 单位为「手」，amount 单位为「元」。
"""

from __future__ import annotations

import hashlib
import importlib
import json
import math
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Mapping, Sequence

__all__ = [
    "ELTDX_VERSION_PIN",
    "ELTDX_COMMIT_PIN",
    "ELTDX_REQUIREMENT",
    "SHANGHAI_TZ",
    "SOURCE_LEVEL_SLOTS",
    "WRITE_LEVEL_SLOTS",
    "DEFAULT_PROC_FLAG",
    "PROC_FLAG_RAW",
    "PROC_FLAG_SLICE",
    "PROC_FLAG_ACCUMULATE",
    "MARKET_TO_WT_EXCHANGE",
    "WT_EXCHANGE_TO_MARKET",
    "ENABLED_MARKETS",
    "DISABLED_MARKETS",
    "LOT_SIZE_RULES",
    "INSTRUMENT_TYPES",
    "ENABLED_INSTRUMENT_TYPES",
    "SESSION_TIME_MIN",
    "SESSION_TIME_MAX",
    "TICK_FIELDS",
    "BID_PRICE_FIELDS",
    "ASK_PRICE_FIELDS",
    "BID_QTY_FIELDS",
    "ASK_QTY_FIELDS",
    "LEVEL_FIELDS",
    "FINGERPRINT_FIELDS",
    "ERROR_CODES",
    "HEALTH_SCHEMA",
    "HEALTH_COUNTERS",
    "HEALTH_GAUGES",
    "HEALTH_STATUS_OK",
    "HEALTH_STATUS_DEGRADED",
    "HEALTH_STATUS_STALE",
    "HEALTH_STATUS_FAILED",
    "HEALTH_STALE_AFTER_SEC",
    "EltdxError",
    "EltdxConfigError",
    "EltdxDependencyError",
    "EltdxMarketError",
    "EltdxCodeError",
    "EltdxUnitError",
    "EltdxTimeError",
    "EltdxRecordError",
    "HealthMetrics",
    "normalize_market",
    "normalize_code",
    "split_full_code",
    "to_wt_exchange",
    "to_eltdx_full_code",
    "to_wt_full_code",
    "resolve_lot_size",
    "resolve_instrument_lot_size",
    "hand_to_shares",
    "pad_levels",
    "parse_hhmmss",
    "action_time_from_raw",
    "normalize_trade_date",
    "today_shanghai",
    "resolve_action_dates",
    "BAR_FIELDS",
    "BAR_PERIOD_MAP",
    "MINUTE_BAR_BASE_DATE",
    "ADJUSTMENT_MODES",
    "ADJUSTMENT_EVENT_FIELDS",
    "ADJUSTMENT_ZERO_TOLERANCE",
    "WT_ADJ_FACTOR_BASE_DATE",
    "EltdxAdjustmentError",
    "AdjustmentFactor",
    "parse_adjustment_factor",
    "load_adjustment_factors",
    "coefficients_for_bar",
    "adjusted_price",
    "adjusted_bar_fields",
    "is_wt_representable",
    "wt_multiplicative_series",
    "quote_fingerprint",
    "content_fingerprint",
    "quote_to_tick_fields",
    "bar_to_wt_fields",
    "canonical_json",
    "canonical_json_bytes",
    "sha256_hex",
    "sha256_file",
    "write_json_atomic",
    "read_json",
    "eltdx_installation",
    "require_eltdx",
]

# ---------------------------------------------------------------------------
# 固定上游版本
# ---------------------------------------------------------------------------

ELTDX_VERSION_PIN = "3.3.7"
ELTDX_COMMIT_PIN = "b6ed3ea30f4d4cb48535672f72102bae10429931"
ELTDX_REQUIREMENT = "eltdx==3.3.7"

# 中国不实行夏令时，固定 +08:00，避免依赖系统 tzdata。
SHANGHAI_TZ = timezone(timedelta(hours=8), "Asia/Shanghai")

#: 上游 QuoteRefreshRecord 提供的档位数（五档）。
SOURCE_LEVEL_SLOTS = 5
#: WTSTickStruct 的买卖档位槽位数，ABI 固定，不得修改。
WRITE_LEVEL_SLOTS = 10

#: 完整快照需要底层切片，映射 eltdx 刷新记录时固定使用 1。
DEFAULT_PROC_FLAG = 1
PROC_FLAG_RAW = 0
PROC_FLAG_SLICE = 1
PROC_FLAG_ACCUMULATE = 2

# ---------------------------------------------------------------------------
# 市场与代码
# ---------------------------------------------------------------------------

#: eltdx 市场前缀 -> WonderTrader 交易所代码。
MARKET_TO_WT_EXCHANGE = {"sh": "SSE", "sz": "SZSE", "bj": "BSE"}
WT_EXCHANGE_TO_MARKET = {v: k for k, v in MARKET_TO_WT_EXCHANGE.items()}

#: 首期只开放已确认代码与单位口径的沪深市场。
ENABLED_MARKETS = ("sh", "sz")
#: 北交所等未完成验收的市场，必须显式 allow_bj 才可映射，默认拒绝。
DISABLED_MARKETS = ("bj",)

#: 一手对应的证券数量单位（股/份/张）。未列出的品种一律拒绝，不做默认猜测。
LOT_SIZE_RULES = {
    "stock": 100.0,
    "etf": 100.0,
    "convertible_bond": 10.0,
}
INSTRUMENT_TYPES = tuple(sorted(LOT_SIZE_RULES))
#: 首期开放品种；可转债需显式 allow_convertible_bond，且仍属未验收范围。
ENABLED_INSTRUMENT_TYPES = ("stock", "etf")

#: A 股白盘时段（含集合竞价与收盘后固定价格交易余量），单位 HHMMSS。
SESSION_TIME_MIN = 90000
SESSION_TIME_MAX = 160000

# ---------------------------------------------------------------------------
# 错误码
# ---------------------------------------------------------------------------

ERROR_CODES = frozenset(
    {
        "eltdx.error",
        "eltdx.config",
        "eltdx.dependency",
        "eltdx.market",
        "eltdx.code",
        "eltdx.unit",
        "eltdx.time",
        "eltdx.record",
        "eltdx.storage",
        "eltdx.writer_busy",
        "eltdx.adj",
    }
)


class EltdxError(RuntimeError):
    """所有 eltdx 接入错误的基类，带稳定 code 与结构化 detail。"""

    code = "eltdx.error"

    def __init__(self, message: str, *, code: str | None = None, detail: Mapping[str, Any] | None = None):
        super().__init__(message)
        self.code = code or type(self).code
        self.detail = dict(detail or {})

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": str(self), "detail": dict(self.detail)}


class EltdxConfigError(EltdxError):
    code = "eltdx.config"


class EltdxDependencyError(EltdxError):
    code = "eltdx.dependency"


class EltdxMarketError(EltdxError):
    code = "eltdx.market"


class EltdxCodeError(EltdxError):
    code = "eltdx.code"


class EltdxUnitError(EltdxError):
    code = "eltdx.unit"


class EltdxTimeError(EltdxError):
    code = "eltdx.time"


class EltdxRecordError(EltdxError):
    code = "eltdx.record"


class EltdxAdjustmentError(EltdxError):
    """复权系数无法安全表示或无法应用。

    reason 取值：offset_missing、field_missing、invalid_mode、no_events、
    duplicate_event_date、offset_not_representable、invalid_scale、missing_bar_date。
    """

    code = "eltdx.adj"


# ---------------------------------------------------------------------------
# WTSTickStruct 字段名（与 wtpy.WtCoreDefs.WTSTickStruct 完全一致，ABI 只读契约）
# ---------------------------------------------------------------------------

BID_PRICE_FIELDS = tuple("bid_price_%d" % i for i in range(WRITE_LEVEL_SLOTS))
ASK_PRICE_FIELDS = tuple("ask_price_%d" % i for i in range(WRITE_LEVEL_SLOTS))
BID_QTY_FIELDS = tuple("bid_qty_%d" % i for i in range(WRITE_LEVEL_SLOTS))
ASK_QTY_FIELDS = tuple("ask_qty_%d" % i for i in range(WRITE_LEVEL_SLOTS))
LEVEL_FIELDS = BID_PRICE_FIELDS + ASK_PRICE_FIELDS + BID_QTY_FIELDS + ASK_QTY_FIELDS

TICK_FIELDS = (
    "exchg",
    "code",
    "price",
    "open",
    "high",
    "low",
    "settle_price",
    "upper_limit",
    "lower_limit",
    "total_volume",
    "volume",
    "total_turnover",
    "turn_over",
    "open_interest",
    "diff_interest",
    "trading_date",
    "action_date",
    "action_time",
    "reserve",
    "pre_close",
    "pre_settle",
    "pre_interest",
) + LEVEL_FIELDS

#: WTSBarStruct 字段名（与 wtpy.WtCoreDefs.WTSBarStruct 一致，ABI 只读契约）。
BAR_FIELDS = ("date", "reserve", "time", "open", "high", "low", "close", "settle", "money", "vol", "hold", "diff")

#: 上游 K 线周期 -> WT 周期。
BAR_PERIOD_MAP = {"1m": "m1", "5m": "m5", "day": "d"}
#: 分钟线在 WT 侧使用 1990-01-01 作为日期基准，time 为 HHMM。
MINUTE_BAR_BASE_DATE = 19900101

#: 精确重复识别的内容指纹字段（不用本机时间、不用毫秒）。
FINGERPRINT_FIELDS = (
    "full_code",
    "action_date",
    "update_time_raw",
    "active",
    "last_price",
    "total_hand",
    "amount",
)

# ---------------------------------------------------------------------------
# 取值工具（兼容 Mapping 与上游 PyO3 对象）
# ---------------------------------------------------------------------------

_MISSING = object()


def _record_time_raw(record: Any) -> Any:
    """行情时间的冻结取值顺序：推送记录用 update_time_raw，批量快照用 time_raw。"""
    value = _get(record, "update_time_raw", None)
    if value is None:
        value = _get(record, "time_raw", None)
    if value is None:
        raise EltdxRecordError(
            "缺少行情时间字段 update_time_raw/time_raw",
            detail={"fields": ["update_time_raw", "time_raw"]},
        )
    return value


def _get(obj: Any, key: str, default: Any = _MISSING) -> Any:
    if isinstance(obj, Mapping):
        value = obj.get(key, _MISSING)
    else:
        value = getattr(obj, key, _MISSING)
    if value is _MISSING or value is None:
        if default is not _MISSING:
            return default
        raise EltdxRecordError("缺少必需字段 %r" % (key,), detail={"field": key})
    return value


# ---------------------------------------------------------------------------
# 市场/代码
# ---------------------------------------------------------------------------


def normalize_market(value: Any) -> str:
    """把 sh/SH/SSE/sz/SZSE/bj/BSE 归一为小写市场前缀。"""
    if not isinstance(value, str) or not value.strip():
        raise EltdxMarketError("市场标识必须是非空字符串", detail={"value": value})
    text = value.strip()
    lowered = text.lower()
    if lowered in MARKET_TO_WT_EXCHANGE:
        return lowered
    upper = text.upper()
    if upper in WT_EXCHANGE_TO_MARKET:
        return WT_EXCHANGE_TO_MARKET[upper]
    raise EltdxMarketError("未知市场标识 %r" % (value,), detail={"value": value})


def normalize_code(value: Any) -> str:
    """校验并返回六位证券代码；不做任何市场推断。"""
    if isinstance(value, bool) or value is None:
        raise EltdxCodeError("证券代码必须是六位数字字符串", detail={"value": value})
    text = str(value).strip()
    if not text.isdigit() or len(text) != 6:
        raise EltdxCodeError("证券代码必须是六位数字：%r" % (value,), detail={"value": value})
    return text


def split_full_code(full_code: Any) -> tuple[str, str]:
    """解析 sh600000 / SZSE.600000 / 600000.SH，返回 (market, code)。

    只接受带市场信息的写法；裸六位代码直接拒绝，避免猜测市场。
    """
    if not isinstance(full_code, str) or not full_code.strip():
        raise EltdxCodeError("完整代码必须是非空字符串", detail={"value": full_code})
    text = full_code.strip()
    for sep in (".", "_", ":", "/"):
        if sep in text:
            left, _, right = text.partition(sep)
            if left.isdigit() and not right.isdigit():
                left, right = right, left
            try:
                market = normalize_market(left)
                code = normalize_code(right)
            except EltdxError as exc:
                raise EltdxCodeError(
                    "完整代码格式非法：%r" % (full_code,),
                    detail={"value": full_code, "cause": exc.code},
                ) from None
            return market, code
    lowered = text.lower()
    for prefix in ("sh", "sz", "bj"):
        if lowered.startswith(prefix) and lowered[len(prefix):].isdigit():
            return prefix, normalize_code(lowered[len(prefix):])
    for exchange, market in WT_EXCHANGE_TO_MARKET.items():
        if lowered.startswith(exchange.lower()) and lowered[len(exchange):].isdigit():
            return market, normalize_code(lowered[len(exchange):])
    raise EltdxCodeError(
        "完整代码必须包含市场信息，例如 SSE.600000 或 sh600000：%r" % (full_code,),
        detail={"value": full_code},
    )


def to_wt_exchange(market: Any, *, allow_bj: bool = False) -> str:
    """把市场前缀转成 WT 交易所代码；默认只开放已验收市场。"""
    normalized = normalize_market(market)
    if normalized in DISABLED_MARKETS and not allow_bj:
        raise EltdxMarketError(
            "市场 %r 尚未完成代码/单位验收，必须显式 allow_bj=True" % (normalized,),
            detail={"market": normalized},
        )
    if normalized not in ENABLED_MARKETS and normalized not in DISABLED_MARKETS:
        raise EltdxMarketError("未知市场 %r" % (normalized,), detail={"market": normalized})
    return MARKET_TO_WT_EXCHANGE[normalized]


def to_eltdx_full_code(market: Any, code: Any) -> str:
    """返回 eltdx 侧完整代码，例如 sh600000。"""
    return normalize_market(market) + normalize_code(code)


def to_wt_full_code(market: Any, code: Any, *, allow_bj: bool = False) -> str:
    """返回 WT 侧合约代码，例如 SSE.600000。"""
    return to_wt_exchange(market, allow_bj=allow_bj) + "." + normalize_code(code)


# ---------------------------------------------------------------------------
# 数量单位
# ---------------------------------------------------------------------------


def resolve_lot_size(
    sec_type: str | None = None,
    *,
    overrides: Mapping[str, Any] | None = None,
    full_code: str | None = None,
) -> float:
    """解析「一手对应多少股/份/张」。

    优先级：overrides[full_code] > overrides["*"] > LOT_SIZE_RULES[sec_type]。
    无法确定时抛 EltdxUnitError，绝不默认乘 100。
    """
    if overrides:
        candidates = []
        if full_code:
            candidates.append(full_code)
            try:
                market, code = split_full_code(full_code)
                candidates.append(to_eltdx_full_code(market, code))
                candidates.append(to_wt_full_code(market, code, allow_bj=True))
                candidates.extend([code, "%s.%s" % (market, code)])
            except EltdxError:
                pass
        candidates.append("*")
        for key in candidates:
            if key in overrides:
                return _positive_float(overrides[key], "lot_size override %r" % (key,))
    if sec_type is None:
        raise EltdxUnitError(
            "无法确定数量单位：必须提供 sec_type 或显式 lot_size 覆盖",
            detail={"full_code": full_code},
        )
    normalized = str(sec_type).strip().lower()
    if normalized not in LOT_SIZE_RULES:
        raise EltdxUnitError("未知品种类型 %r，不得默认套用 100" % (sec_type,), detail={"sec_type": sec_type})
    return LOT_SIZE_RULES[normalized]


def resolve_instrument_lot_size(
    sec_type: str | None = None,
    *,
    lot_size: float | None = None,
    overrides: Mapping[str, Any] | None = None,
    full_code: str | None = None,
    allow_convertible_bond: bool = False,
) -> float:
    """统一入口：显式 lot_size > 覆盖表 > 品种默认；未开放品种拒绝。"""
    normalized = None if sec_type is None else str(sec_type).strip().lower()
    if normalized == "convertible_bond" and not allow_convertible_bond:
        raise EltdxUnitError(
            "可转债未完成单位验收，必须显式 allow_convertible_bond=True",
            detail={"full_code": full_code},
        )
    if normalized is not None and normalized not in LOT_SIZE_RULES:
        raise EltdxUnitError("未知品种类型 %r" % (sec_type,), detail={"sec_type": sec_type})
    if lot_size is not None:
        return _positive_float(lot_size, "lot_size")
    return resolve_lot_size(normalized, overrides=overrides, full_code=full_code)


def hand_to_shares(hands: Any, lot_size: Any, *, field: str = "hand") -> float:
    """把上游「手」转换为 WT 使用的实际数量单位。"""
    return _non_negative_float(hands, field) * _positive_float(lot_size, "lot_size")


# ---------------------------------------------------------------------------
# 五档槽位
# ---------------------------------------------------------------------------


def _level_pair(levels: Any, *, side: str, lot_size: float) -> tuple[tuple[float, ...], tuple[float, ...]]:
    prices: list[float] = []
    quantities: list[float] = []
    if levels is None:
        items: Sequence[Any] = ()
    elif isinstance(levels, (str, bytes)) or not isinstance(levels, Iterable):
        raise EltdxRecordError("%s 必须是盘口序列" % (side,), detail={"side": side})
    else:
        items = list(levels)
    if len(items) > SOURCE_LEVEL_SLOTS:
        raise EltdxRecordError(
            "%s 档位数 %d 超过上游五档上限 %d" % (side, len(items), SOURCE_LEVEL_SLOTS),
            detail={"side": side, "count": len(items)},
        )
    for item in items:
        price = _non_negative_float(_get(item, "price", 0.0), "%s.price" % (side,))
        volume = _non_negative_float(_get(item, "volume", 0.0), "%s.volume" % (side,))
        prices.append(price)
        quantities.append(volume * lot_size)
    while len(prices) < SOURCE_LEVEL_SLOTS:
        prices.append(0.0)
        quantities.append(0.0)
    padded_prices = tuple(prices) + (0.0,) * (WRITE_LEVEL_SLOTS - SOURCE_LEVEL_SLOTS)
    padded_quantities = tuple(quantities) + (0.0,) * (WRITE_LEVEL_SLOTS - SOURCE_LEVEL_SLOTS)
    return padded_prices, padded_quantities


def pad_levels(
    bid_prices: Sequence[Any] | None = None,
    bid_quantities: Sequence[Any] | None = None,
    ask_prices: Sequence[Any] | None = None,
    ask_quantities: Sequence[Any] | None = None,
    *,
    slots: int = WRITE_LEVEL_SLOTS,
) -> dict[str, tuple[float, ...]]:
    """把不足的档位用 0.0 补齐到 ABI 固定槽位，不使用 NaN。"""

    def _pad(values: Sequence[Any] | None, name: str) -> tuple[float, ...]:
        items = list(values or ())
        if len(items) > slots:
            raise EltdxRecordError("%s 超过 %d 个槽位" % (name, slots))
        padded = [_non_negative_float(item, name) for item in items]
        padded.extend([0.0] * (slots - len(padded)))
        return tuple(padded)

    return {
        "bid_prices": _pad(bid_prices, "bid_prices"),
        "bid_quantities": _pad(bid_quantities, "bid_quantities"),
        "ask_prices": _pad(ask_prices, "ask_prices"),
        "ask_quantities": _pad(ask_quantities, "ask_quantities"),
    }


# ---------------------------------------------------------------------------
# 数值校验
# ---------------------------------------------------------------------------


def _positive_float(value: Any, field: str) -> float:
    number = _as_float(value, field)
    if number <= 0:
        raise EltdxRecordError("%s 必须大于 0：%r" % (field, value), detail={"field": field, "value": value})
    return number


def _non_negative_float(value: Any, field: str) -> float:
    number = _as_float(value, field)
    if number < 0:
        raise EltdxRecordError("%s 不得为负数：%r" % (field, value), detail={"field": field, "value": value})
    return number


def _as_float(value: Any, field: str) -> float:
    if isinstance(value, bool) or value is None:
        raise EltdxRecordError("%s 必须是数值：%r" % (field, value), detail={"field": field, "value": value})
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise EltdxRecordError("%s 必须是数值：%r" % (field, value), detail={"field": field, "value": value}) from None
    if math.isnan(number) or math.isinf(number):
        raise EltdxRecordError("%s 不得为 NaN/Inf：%r" % (field, value), detail={"field": field, "value": value})
    return number


# ---------------------------------------------------------------------------
# 时间与日期
# ---------------------------------------------------------------------------


def parse_hhmmss(raw: Any) -> tuple[int, int, int]:
    """解析 HHMMSS 形式的日内时间，接受整数、"150545" 与 "15:05:45"。"""
    if isinstance(raw, bool) or raw is None:
        raise EltdxTimeError("行情时间缺失或类型非法：%r" % (raw,), detail={"value": raw})
    if isinstance(raw, (int, float)):
        if isinstance(raw, float) and not raw.is_integer():
            raise EltdxTimeError("行情时间必须是整数 HHMMSS：%r" % (raw,), detail={"value": raw})
        if int(raw) < 0:
            raise EltdxTimeError("行情时间不得为负数：%r" % (raw,), detail={"value": raw})
        text = "%06d" % int(raw)
    elif isinstance(raw, str):
        text = raw.strip().replace(":", "")
        if not text.isdigit():
            raise EltdxTimeError("行情时间必须是 HHMMSS：%r" % (raw,), detail={"value": raw})
        if len(text) not in (5, 6):
            raise EltdxTimeError("行情时间必须是 5-6 位 HHMMSS：%r" % (raw,), detail={"value": raw})
        text = text.zfill(6)
    else:
        raise EltdxTimeError("行情时间类型非法：%r" % (raw,), detail={"value": raw})
    if len(text) != 6:
        raise EltdxTimeError("行情时间必须是 HHMMSS：%r" % (raw,), detail={"value": raw})
    hour, minute, second = int(text[0:2]), int(text[2:4]), int(text[4:6])
    if hour > 23 or minute > 59 or second > 59:
        raise EltdxTimeError("行情时间越界：%r" % (raw,), detail={"value": raw})
    return hour, minute, second


def action_time_from_raw(raw: Any) -> int:
    """把上游 update_time_raw 转为 WT 的 HHMMSSmmm 整数。

    上游只到秒，因此毫秒固定补 000，不得编造毫秒。
    """
    hour, minute, second = parse_hhmmss(raw)
    return hour * 10_000_000 + minute * 100_000 + second * 1_000


def normalize_trade_date(value: Any) -> int:
    """归一为 YYYYMMDD 整数，接受 int/str/date/datetime。"""
    if isinstance(value, datetime):
        return int(value.strftime("%Y%m%d"))
    if isinstance(value, date):
        return int(value.strftime("%Y%m%d"))
    if isinstance(value, bool) or value is None:
        raise EltdxTimeError("交易日非法：%r" % (value,), detail={"value": value})
    if isinstance(value, int):
        text = "%d" % value
    elif isinstance(value, str):
        text = value.strip().replace("-", "").replace("/", "")
    else:
        raise EltdxTimeError("交易日类型非法：%r" % (value,), detail={"value": value})
    if len(text) != 8 or not text.isdigit():
        raise EltdxTimeError("交易日必须是 YYYYMMDD：%r" % (value,), detail={"value": value})
    year, month, day = int(text[0:4]), int(text[4:6]), int(text[6:8])
    try:
        date(year, month, day)
    except ValueError:
        raise EltdxTimeError("交易日不存在：%r" % (value,), detail={"value": value}) from None
    return int(text)


def today_shanghai(now: datetime | None = None) -> int:
    """返回 Asia/Shanghai 当天的 YYYYMMDD。"""
    moment = now or datetime.now(SHANGHAI_TZ)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=SHANGHAI_TZ)
    return int(moment.astimezone(SHANGHAI_TZ).strftime("%Y%m%d"))


def resolve_action_dates(
    update_time_raw: Any,
    session_date: Any,
    *,
    allow_off_session: bool = False,
) -> tuple[int, int]:
    """返回 (action_date, trading_date)。

    首期只覆盖沪深 A 股/ETF 白盘：action_date 与 trading_date 都取调用方
    提供的会话交易日（来自握手/会话日历），而不是本机时间；行情时间必须落在
    09:00:00-16:00:00。跨日重置与重连基线由 Parser 负责。
    """
    hour, minute, second = parse_hhmmss(update_time_raw)
    hhmmss = hour * 10000 + minute * 100 + second
    if not allow_off_session and not (SESSION_TIME_MIN <= hhmmss <= SESSION_TIME_MAX):
        raise EltdxTimeError(
            "行情时间 %06d 不在 A 股白盘时段内" % (hhmmss,),
            detail={"update_time_raw": update_time_raw, "session_date": session_date},
        )
    trade_date = normalize_trade_date(session_date)
    return trade_date, trade_date


# ---------------------------------------------------------------------------
# 指纹与转换
# ---------------------------------------------------------------------------


def quote_fingerprint(record: Any, *, session_date: Any) -> str:
    """按 FINGERPRINT_FIELDS 生成内容指纹，用于精确去重。

    同一秒内的真实变化（价格/累计量额/active 不同）必须产生不同指纹。
    """
    exchange = _get(record, "exchange", None)
    code = _get(record, "code", None)
    if exchange is None or code is None:
        market, normalized_code = split_full_code(_get(record, "full_code"))
    else:
        market, normalized_code = normalize_market(exchange), normalize_code(code)
        full_code = _get(record, "full_code", None)
        if full_code is not None:
            other_market, other_code = split_full_code(full_code)
            if (other_market, other_code) != (market, normalized_code):
                raise EltdxCodeError(
                    "full_code 与 exchange/code 不一致",
                    detail={"full_code": full_code, "exchange": exchange, "code": code},
                )
    payload = {
        "full_code": to_eltdx_full_code(market, normalized_code),
        "action_date": normalize_trade_date(session_date),
        "update_time_raw": int(_record_time_raw(record)),
        "active": _fingerprint_number(_get(record, "active", 0)),
        "last_price": _fingerprint_number(_get(record, "last_price", 0.0)),
        "total_hand": _fingerprint_number(_get(record, "total_hand", 0.0)),
        "amount": _fingerprint_number(_get(record, "amount", 0.0)),
    }
    return content_fingerprint(payload)


def _fingerprint_number(value: Any) -> float | int:
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, int):
        return value
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    if math.isnan(number) or math.isinf(number):
        return 0
    return round(number, 6)


def content_fingerprint(payload: Any, *, fields: Sequence[str] | None = None) -> str:
    """对规范化 JSON 计算 SHA-256；fields 指定时只取这些键。"""
    if fields is not None:
        if not isinstance(payload, Mapping):
            raise EltdxRecordError("fields 只适用于映射载荷")
        payload = {name: payload.get(name) for name in fields}
    return sha256_hex(canonical_json_bytes(payload))


def quote_to_tick_fields(
    record: Any,
    *,
    session_date: Any = None,
    lot_size: float | None = None,
    lot_size_overrides: Mapping[str, Any] | None = None,
    sec_type: str | None = "stock",
    allow_bj: bool = False,
    allow_convertible_bond: bool = False,
) -> dict[str, Any]:
    """把上游刷新/快照记录转换为 WTSTickStruct 的字段字典。

    返回的键与 TICK_FIELDS 完全一致，可直接赋给 WTSTickStruct。
    未知语义（涨跌停、结算价、持仓）一律置 0；缺失档位补 0；uProcFlag 由调用方
    固定使用 DEFAULT_PROC_FLAG。
    """
    exchange = _get(record, "exchange", None)
    code_value = _get(record, "code", None)
    if exchange is None or code_value is None:
        market, code = split_full_code(_get(record, "full_code"))
        full_code = to_eltdx_full_code(market, code)
    else:
        market, code = normalize_market(exchange), normalize_code(code_value)
        raw_full_code = _get(record, "full_code", None)
        full_code = to_eltdx_full_code(market, code)
        if raw_full_code is not None:
            other_market, other_code = split_full_code(raw_full_code)
            if (other_market, other_code) != (market, code):
                raise EltdxCodeError(
                    "full_code 与 exchange/code 不一致",
                    detail={"full_code": raw_full_code, "exchange": exchange, "code": code_value},
                )
    resolved_lot = resolve_instrument_lot_size(
        sec_type,
        lot_size=lot_size,
        overrides=lot_size_overrides,
        full_code=full_code,
        allow_convertible_bond=allow_convertible_bond,
    )
    trade_date = today_shanghai() if session_date is None else normalize_trade_date(session_date)
    raw_time = _record_time_raw(record)
    action_date, trading_date = resolve_action_dates(raw_time, trade_date)
    action_time = action_time_from_raw(raw_time)

    last_close = _get(record, "last_close_price", None)
    if last_close is None:
        last_close = _get(record, "pre_close_price", None)
    if last_close is None:
        raise EltdxRecordError(
            "缺少昨收字段 last_close_price/pre_close_price",
            detail={"full_code": full_code},
        )

    fields: dict[str, Any] = {
        "exchg": to_wt_exchange(market, allow_bj=allow_bj),
        "code": code,
        "price": _non_negative_float(_get(record, "last_price"), "last_price"),
        "open": _non_negative_float(_get(record, "open_price", 0.0), "open_price"),
        "high": _non_negative_float(_get(record, "high_price", 0.0), "high_price"),
        "low": _non_negative_float(_get(record, "low_price", 0.0), "low_price"),
        "settle_price": 0.0,
        "upper_limit": 0.0,
        "lower_limit": 0.0,
        "total_volume": hand_to_shares(_get(record, "total_hand"), resolved_lot, field="total_hand"),
        "volume": hand_to_shares(_get(record, "current_hand"), resolved_lot, field="current_hand"),
        "total_turnover": _non_negative_float(_get(record, "amount"), "amount"),
        "turn_over": 0.0,
        "open_interest": 0.0,
        "diff_interest": 0.0,
        "trading_date": trading_date,
        "action_date": action_date,
        "action_time": action_time,
        "reserve": 0,
        "pre_close": _non_negative_float(last_close, "last_close_price"),
        "pre_settle": 0.0,
        "pre_interest": 0.0,
    }

    bid_prices, bid_quantities = _level_pair(_get(record, "buy_levels", None), side="buy_levels", lot_size=resolved_lot)
    ask_prices, ask_quantities = _level_pair(_get(record, "sell_levels", None), side="sell_levels", lot_size=resolved_lot)
    for index in range(WRITE_LEVEL_SLOTS):
        fields[BID_PRICE_FIELDS[index]] = bid_prices[index]
        fields[BID_QTY_FIELDS[index]] = bid_quantities[index]
        fields[ASK_PRICE_FIELDS[index]] = ask_prices[index]
        fields[ASK_QTY_FIELDS[index]] = ask_quantities[index]
    return fields


def bar_to_wt_fields(period: Any, bar: Any, *, lot_size: float | None = 100.0) -> dict[str, Any]:
    """把上游 K 线映射为 WTSBarStruct 的字段字典。

    冻结规则：分钟线 date=19900101、time=bar_time//100（bar_time 秒位必须为 0，
    不得四舍五入或加一分钟）；日线 date=YYYYMMDD、time=0；vol=volume_hand*lot_size；
    money=amount（元）；settle/hold/diff/reserve 置 0。
    """
    key = str(period).strip().lower()
    wt_period = BAR_PERIOD_MAP.get(key) or (key if key in ("m1", "m5", "d") else None)
    if wt_period is None:
        raise EltdxRecordError("未知 K 线周期 %r" % (period,), detail={"period": period})
    trade_date = normalize_trade_date(_get(bar, "trade_date"))
    resolved_lot = _positive_float(lot_size, "lot_size") if lot_size is not None else 100.0
    if wt_period == "d":
        bar_date = trade_date
        bar_time = 0
    else:
        raw_bar_time = _get(bar, "bar_time", None)
        if raw_bar_time is None:
            raise EltdxRecordError(
                "分钟线缺少 bar_time",
                detail={"period": period, "trade_date": trade_date},
            )
        raw_value = int(_as_float(raw_bar_time, "bar_time"))
        if raw_value < 0 or raw_value % 100 != 0:
            raise EltdxRecordError(
                "分钟线 bar_time 必须是非负且秒位为 0 的 HHMMSS：%r" % (raw_bar_time,),
                detail={"bar_time": raw_bar_time},
            )
        hhmmss = raw_value // 100
        if hhmmss // 100 > 23 or hhmmss % 100 > 59:
            raise EltdxTimeError("分钟线 bar_time 越界：%r" % (raw_bar_time,), detail={"bar_time": raw_bar_time})
        bar_date = MINUTE_BAR_BASE_DATE
        bar_time = hhmmss
    return {
        "date": bar_date,
        "reserve": 0,
        "time": bar_time,
        "open": _non_negative_float(_get(bar, "open"), "open"),
        "high": _non_negative_float(_get(bar, "high"), "high"),
        "low": _non_negative_float(_get(bar, "low"), "low"),
        "close": _non_negative_float(_get(bar, "close"), "close"),
        "settle": 0.0,
        "money": _non_negative_float(_get(bar, "amount"), "amount"),
        "vol": hand_to_shares(_get(bar, "volume_hand"), resolved_lot, field="volume_hand"),
        "hold": 0.0,
        "diff": 0.0,
    }


# ---------------------------------------------------------------------------
# 复权系数（仿射对，不可简化为单一因子）
# ---------------------------------------------------------------------------

#: 上游复权模式。
ADJUSTMENT_MODES = ("qfq", "hfq")
#: 复权事件字段（每个除权事件日期一行，不是每个交易日一行）。
ADJUSTMENT_EVENT_FIELDS = ("event_date", "event_time", "qfq_scale", "qfq_offset", "hfq_scale", "hfq_offset")

#: 判断 offset 是否可视为 0 的容差；超过即判定 WT 乘法因子通道无法表达。
ADJUSTMENT_ZERO_TOLERANCE = 1e-12

#: WT 的权因子阶梯基准日期（WtDataReader 在 feed 回调中强制注入 19900101 -> 1.0）。
WT_ADJ_FACTOR_BASE_DATE = 19900101


@dataclass(frozen=True)
class AdjustmentFactor:
    """单个除权事件日期的前复权/后复权仿射系数。

    上游公式：adjusted = round(raw * scale + offset, 2)。
    四种系数必须同时保存；只取 scale 会丢失现金分红/配股产生的 offset。
    """

    event_date: int
    qfq_scale: float
    qfq_offset: float
    hfq_scale: float
    hfq_offset: float
    event_time: int = 150000

    def __post_init__(self) -> None:
        event_date = normalize_trade_date(self.event_date)
        event_time = _hhmmss_int(self.event_time, "event_time")
        qfq_scale = _positive_scale(self.qfq_scale, "qfq_scale")
        hfq_scale = _positive_scale(self.hfq_scale, "hfq_scale")
        qfq_offset = _signed_float(self.qfq_offset, "qfq_offset")
        hfq_offset = _signed_float(self.hfq_offset, "hfq_offset")
        object.__setattr__(self, "event_date", event_date)
        object.__setattr__(self, "event_time", event_time)
        object.__setattr__(self, "qfq_scale", qfq_scale)
        object.__setattr__(self, "hfq_scale", hfq_scale)
        object.__setattr__(self, "qfq_offset", qfq_offset)
        object.__setattr__(self, "hfq_offset", hfq_offset)

    def as_dict(self) -> dict[str, Any]:
        return {
            "event_date": self.event_date,
            "event_time": self.event_time,
            "qfq_scale": self.qfq_scale,
            "qfq_offset": self.qfq_offset,
            "hfq_scale": self.hfq_scale,
            "hfq_offset": self.hfq_offset,
        }

    def coefficients(self, mode: str) -> tuple[float, float]:
        if mode == "qfq":
            return self.qfq_scale, self.qfq_offset
        if mode == "hfq":
            return self.hfq_scale, self.hfq_offset
        raise EltdxAdjustmentError(
            "复权模式必须是 qfq 或 hfq：%r" % (mode,),
            code="eltdx.adj",
            detail={"reason": "invalid_mode", "mode": mode},
        )

    @classmethod
    def from_record(cls, record: Any) -> 'AdjustmentFactor':
        fields = {
            "event_date": _get(record, "event_date", None),
            "event_time": _get(record, "event_time", None),
            "qfq_scale": _get(record, "qfq_scale", None),
            "qfq_offset": _get(record, "qfq_offset", None),
            "hfq_scale": _get(record, "hfq_scale", None),
            "hfq_offset": _get(record, "hfq_offset", None),
        }
        if fields["event_date"] is None:
            fields["event_date"] = _get(record, "date", None)
        if fields["event_date"] is None:
            fields["event_date"] = _get(record, "trade_date", None)
        if fields["event_date"] is None:
            raise EltdxAdjustmentError(
                "复权事件缺少日期（date/event_date）",
                code="eltdx.adj",
                detail={"reason": "field_missing", "field": "event_date"},
            )
        if fields["event_time"] is None:
            fields["event_time"] = 150000
        for name in ("qfq_scale", "qfq_offset", "hfq_scale", "hfq_offset"):
            if fields[name] is None:
                raise EltdxAdjustmentError(
                    "复权事件缺少 %s；禁止把缺失 offset 当作 0" % (name,),
                    code="eltdx.adj",
                    detail={
                        "reason": "offset_missing" if name.endswith("_offset") else "field_missing",
                        "field": name,
                        "event_date": fields["event_date"],
                    },
                )
        return cls(**fields)


def _hhmmss_int(value: Any, field: str) -> int:
    hour, minute, second = parse_hhmmss(value)
    return hour * 10000 + minute * 100 + second


def _positive_scale(value: Any, field: str) -> float:
    number = _signed_float(value, field)
    if number <= 0:
        raise EltdxAdjustmentError(
            "%s 必须是有限正数：%r" % (field, value),
            code="eltdx.adj",
            detail={"reason": "invalid_scale", "field": field, "value": value},
        )
    return number


def _signed_float(value: Any, field: str) -> float:
    if isinstance(value, bool) or value is None:
        raise EltdxAdjustmentError(
            "%s 必须是数值：%r" % (field, value),
            code="eltdx.adj",
            detail={"reason": "field_missing", "field": field, "value": value},
        )
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise EltdxAdjustmentError(
            "%s 必须是数值：%r" % (field, value),
            code="eltdx.adj",
            detail={"reason": "field_missing", "field": field, "value": value},
        ) from None
    if math.isnan(number) or math.isinf(number):
        raise EltdxAdjustmentError(
            "%s 必须是有限数值：%r" % (field, value),
            code="eltdx.adj",
            detail={"reason": "field_missing", "field": field, "value": value},
        )
    return number


def parse_adjustment_factor(record: Any) -> AdjustmentFactor:
    """解析单条复权事件；Mapping 与上游 PyO3 对象都支持。"""
    return AdjustmentFactor.from_record(record)


def load_adjustment_factors(payload: Any) -> tuple[AdjustmentFactor, ...]:
    """解析上游 AdjustmentFactorResponse.items 或事件列表，返回按日期升序的元组。

    同一事件日期只允许一行（上游已在服务端复合）；重复日期视为数据错误，
    不做静默合并，避免把不同来源的事件混在一起。
    """
    if isinstance(payload, Mapping) and "items" in payload:
        items = payload.get("items")
    else:
        items = payload
    if items is None:
        raise EltdxAdjustmentError(
            "复权响应缺少 items",
            code="eltdx.adj",
            detail={"reason": "no_events"},
        )
    if isinstance(items, (str, bytes)) or not isinstance(items, Iterable):
        raise EltdxAdjustmentError(
            "复权事件必须是序列",
            code="eltdx.adj",
            detail={"reason": "field_missing", "field": "items"},
        )
    parsed = [parse_adjustment_factor(item) for item in items]
    seen: dict[int, None] = {}
    duplicates = []
    for factor in parsed:
        if factor.event_date in seen:
            duplicates.append(factor.event_date)
        seen[factor.event_date] = None
    if duplicates:
        raise EltdxAdjustmentError(
            "复权事件日期重复：%r" % (duplicates,),
            code="eltdx.adj",
            detail={"reason": "duplicate_event_date", "event_dates": duplicates},
        )
    return tuple(sorted(parsed, key=lambda item: item.event_date))


def _sorted_factors(factors: Any) -> tuple[AdjustmentFactor, ...]:
    if factors is None:
        raise EltdxAdjustmentError("复权系数为空", code="eltdx.adj", detail={"reason": "no_events"})
    items = []
    for item in factors:
        if isinstance(item, AdjustmentFactor):
            items.append(item)
        else:
            items.append(parse_adjustment_factor(item))
    return tuple(sorted(items, key=lambda entry: entry.event_date))


def coefficients_for_bar(factors: Any, bar_date: Any, mode: str) -> tuple[float, float]:
    """按上游文档的选择规则返回某根 K 线适用的 (scale, offset)。

    前复权：第一条 event_date > bar_date 的行；没有则 (1.0, 0.0)。
    后复权：最后一条 event_date <= bar_date 的行；没有则 (1.0, 0.0)。
    """
    if mode not in ADJUSTMENT_MODES:
        raise EltdxAdjustmentError(
            "复权模式必须是 qfq 或 hfq：%r" % (mode,),
            code="eltdx.adj",
            detail={"reason": "invalid_mode", "mode": mode},
        )
    target = normalize_trade_date(bar_date)
    ordered = _sorted_factors(factors)
    if mode == "qfq":
        for item in ordered:
            if item.event_date > target:
                return item.qfq_scale, item.qfq_offset
        return 1.0, 0.0
    selected = None
    for item in ordered:
        if item.event_date <= target:
            selected = item
        else:
            break
    if selected is None:
        return 1.0, 0.0
    return selected.hfq_scale, selected.hfq_offset


def adjusted_price(raw_price: Any, scale: Any, offset: Any) -> float:
    """按上游公式计算复权价：round(raw * scale + offset, 2)。"""
    raw = _non_negative_float(raw_price, "raw_price")
    scale_value = _positive_float(scale, "scale")
    offset_value = _signed_float(offset, "offset")
    return round(raw * scale_value + offset_value, 2)


def adjusted_bar_fields(
    bar: Any,
    factors: Any,
    *,
    mode: str,
    trade_date: Any,
) -> dict[str, Any]:
    """返回复权后的 bar 字段副本：只改 OHLC，成交量/成交额/日期时间保持不变。

    分钟线自身的 date 是 19900101 基准，复权选行必须用 trade_date（真实交易日）。
    """
    if not isinstance(bar, Mapping):
        raise EltdxAdjustmentError(
            "bar 必须是字段映射",
            code="eltdx.adj",
            detail={"reason": "field_missing", "field": "bar"},
        )
    scale, offset = coefficients_for_bar(factors, trade_date, mode)
    adjusted = dict(bar)
    for name in ("open", "high", "low", "close"):
        adjusted[name] = adjusted_price(_get(bar, name), scale, offset)
    return adjusted


def is_wt_representable(factors: Any) -> bool:
    """判断事件集能否用 WT 的单一乘法后复权因子通道表达。"""
    try:
        ordered = _sorted_factors(factors)
    except EltdxAdjustmentError:
        return False
    if not ordered:
        return False
    return all(abs(item.hfq_offset) <= ADJUSTMENT_ZERO_TOLERANCE for item in ordered)


def wt_multiplicative_series(factors: Any, *, security: str | None = None) -> tuple[list[int], list[float]]:
    """返回 WT load_adj_factors 可安全使用的 (dates, factors)。

    WT 的权因子通道（WtDataReader::getAdjFactorByDate）是按日期阶梯、单值乘法：
    对 date >= 事件日的 K 线应用 raw * factor。因此只有全部 hfq_offset 为 0 的
    后复权事件集才能精确表达；任何非零 offset、空事件集都必须显式拒绝，
    不得降级为 scale-only，也不得返回未复权数据冒充复权。
    """
    ordered = _sorted_factors(factors)
    if not ordered:
        raise EltdxAdjustmentError(
            "没有复权事件，不能用 WT 乘法因子通道表达",
            code="eltdx.adj",
            detail={"reason": "no_events", "security": security},
        )
    offenders = [
        item.event_date
        for item in ordered
        if abs(item.hfq_offset) > ADJUSTMENT_ZERO_TOLERANCE
    ]
    if offenders:
        raise EltdxAdjustmentError(
            "复权事件含非零 hfq_offset，WT 单一乘法因子无法表达：%r" % (offenders,),
            code="eltdx.adj",
            detail={
                "reason": "offset_not_representable",
                "security": security,
                "event_dates": offenders,
                "tolerance": ADJUSTMENT_ZERO_TOLERANCE,
            },
        )
    dates = [item.event_date for item in ordered]
    values = [item.hfq_scale for item in ordered]
    return dates, values


# ---------------------------------------------------------------------------
# JSON / SHA-256
# ---------------------------------------------------------------------------


def canonical_json(payload: Any) -> str:
    """确定性 JSON：键排序、紧凑分隔、不允许 NaN。"""
    try:
        return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise EltdxRecordError("载荷无法序列化为确定性 JSON：%s" % (exc,)) from None


def canonical_json_bytes(payload: Any) -> bytes:
    return canonical_json(payload).encode("utf-8")


def sha256_hex(data: bytes | bytearray | memoryview | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(bytes(data)).hexdigest()


def sha256_file(path: str | os.PathLike[str], *, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def write_json_atomic(path: str | os.PathLike[str], payload: Any) -> str:
    """原子写入确定性 JSON（同目录临时文件 + os.replace），返回内容 SHA-256。"""
    target = os.fspath(path)
    directory = os.path.dirname(os.path.abspath(target))
    os.makedirs(directory, exist_ok=True)
    data = canonical_json_bytes(payload)
    handle = tempfile.NamedTemporaryFile(
        mode="wb",
        dir=directory,
        prefix=".tmp-",
        suffix=".json",
        delete=False,
    )
    temp_path = handle.name
    try:
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, target)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise
    return sha256_hex(data)


def read_json(path: str | os.PathLike[str]) -> Any:
    with open(os.fspath(path), "r", encoding="utf-8") as handle:
        return json.load(handle)


# ---------------------------------------------------------------------------
# 依赖版本
# ---------------------------------------------------------------------------


def eltdx_installation(module: Any = None) -> dict[str, Any]:
    """检查 eltdx 安装情况，不发起任何网络连接。"""
    try:
        mod = module if module is not None else importlib.import_module("eltdx")
    except ImportError:
        return {
            "installed": False,
            "version": None,
            "file": None,
            "version_pin": ELTDX_VERSION_PIN,
            "commit_pin": ELTDX_COMMIT_PIN,
            "ok": False,
        }
    version = getattr(mod, "__version__", None)
    return {
        "installed": True,
        "version": version,
        "file": getattr(mod, "__file__", None),
        "version_pin": ELTDX_VERSION_PIN,
        "commit_pin": ELTDX_COMMIT_PIN,
        "ok": version == ELTDX_VERSION_PIN,
    }


def require_eltdx(module: Any = None) -> str:
    """导入并校验 eltdx 版本，返回版本号；不匹配时抛 EltdxDependencyError。"""
    info = eltdx_installation(module)
    if not info["installed"]:
        raise EltdxDependencyError(
            "未安装 eltdx，请执行 pip install --only-binary=:all: %s" % (ELTDX_REQUIREMENT,),
            code="eltdx.dependency",
            detail=info,
        )
    if not info["ok"]:
        raise EltdxDependencyError(
            "eltdx 版本不匹配：安装 %r，要求 %r" % (info["version"], ELTDX_VERSION_PIN),
            code="eltdx.dependency",
            detail=info,
        )
    return info["version"]


# ---------------------------------------------------------------------------
# 健康指标
# ---------------------------------------------------------------------------

HEALTH_SCHEMA = "eltdx.health.v1"

HEALTH_COUNTERS = (
    "ticks_received",
    "ticks_pushed",
    "ticks_dropped_duplicate",
    "ticks_dropped_invalid",
    "push_gaps",
    "snapshots_resynced",
    "reconnects",
    "callback_errors",
    "record_errors",
    "subscribe_rebuilds",
)

HEALTH_GAUGES = (
    "worker_running",
    "last_tick_wall_ts",
    "last_push_wall_ts",
    "last_quote_action_date",
    "last_quote_action_time",
    "subscribed_codes",
    "connections",
    "dedupe_entries",
)

HEALTH_STATUS_OK = "ok"
HEALTH_STATUS_DEGRADED = "degraded"
HEALTH_STATUS_STALE = "stale"
HEALTH_STATUS_FAILED = "failed"

#: 超过该秒数没有有效 tick 即判定 stale。
HEALTH_STALE_AFTER_SEC = 60.0


class HealthMetrics:
    """线程安全的健康指标容器；指标名是冻结契约，不得改名。"""

    def __init__(self, *, enabled: bool = True, clock: Any = time.time):
        self._clock = clock
        self._enabled = bool(enabled)
        self._lock = threading.Lock()
        self._counters = dict.fromkeys(HEALTH_COUNTERS, 0)
        self._gauges = dict.fromkeys(HEALTH_GAUGES, 0.0)

    # -- 写入 ---------------------------------------------------------
    def incr(self, name: str, amount: int = 1) -> int:
        if name not in self._counters:
            raise EltdxRecordError("未知健康指标计数器 %r" % (name,), detail={"metric": name})
        with self._lock:
            self._counters[name] += int(amount)
            return self._counters[name]

    def set_gauge(self, name: str, value: float) -> float:
        if name not in self._gauges:
            raise EltdxRecordError("未知健康指标度量 %r" % (name,), detail={"metric": name})
        with self._lock:
            self._gauges[name] = float(value)
            return self._gauges[name]

    def mark_running(self, running: bool) -> None:
        self.set_gauge("worker_running", 1.0 if running else 0.0)

    def mark_tick(self, *, action_date: int | None = None, action_time: int | None = None) -> None:
        now = float(self._clock())
        self.set_gauge("last_tick_wall_ts", now)
        self.set_gauge("last_push_wall_ts", now)
        if action_date is not None:
            self.set_gauge("last_quote_action_date", float(action_date))
        if action_time is not None:
            self.set_gauge("last_quote_action_time", float(action_time))

    # -- 读取 ---------------------------------------------------------
    def counter(self, name: str) -> int:
        with self._lock:
            return self._counters[name]

    def gauge(self, name: str) -> float:
        with self._lock:
            return self._gauges[name]

    def counters(self) -> dict[str, int]:
        with self._lock:
            return dict(self._counters)

    def gauges(self) -> dict[str, float]:
        with self._lock:
            return dict(self._gauges)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            counters = dict(self._counters)
            gauges = dict(self._gauges)
        return {"schema": HEALTH_SCHEMA, "counters": counters, "gauges": gauges}

    def status(self, *, now: float | None = None, stale_after_sec: float = HEALTH_STALE_AFTER_SEC) -> str:
        """返回冻结点状态的健康结论。"""
        if not self._enabled:
            return HEALTH_STATUS_FAILED
        with self._lock:
            counters = dict(self._counters)
            gauges = dict(self._gauges)
        if gauges["worker_running"] <= 0:
            return HEALTH_STATUS_FAILED
        last_tick = gauges["last_tick_wall_ts"]
        if last_tick <= 0:
            return HEALTH_STATUS_STALE
        moment = float(now) if now is not None else float(self._clock())
        if moment - last_tick > float(stale_after_sec):
            return HEALTH_STATUS_STALE
        unstable = (
            counters["reconnects"]
            + counters["push_gaps"]
            + counters["ticks_dropped_invalid"]
            + counters["callback_errors"]
            + counters["record_errors"]
        )
        if unstable > 0:
            return HEALTH_STATUS_DEGRADED
        return HEALTH_STATUS_OK

    def health(self, *, now: float | None = None, stale_after_sec: float = HEALTH_STALE_AFTER_SEC) -> dict[str, Any]:
        """完整健康输出：schema/status/counters/gauges。"""
        payload = self.snapshot()
        payload["status"] = self.status(now=now, stale_after_sec=stale_after_sec)
        return payload
