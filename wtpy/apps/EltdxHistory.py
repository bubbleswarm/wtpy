"""eltdx 历史 K 线回补到 DSB（T03 实现）。

契约依据
========
- docs/plans/eltdx-interface-contract.md 第 7.1 节：WTSBarStruct 映射（bar_to_wt_fields）、
  BAR_PERIOD_MAP、MINUTE_BAR_BASE_DATE=19900101；第 12 节：错误码；第 14 节：历史 CLI 常量、
  报告 schema 与退出码 0/2/3；第 17 节：真实主站与真实 API 联调边界。
- T10 真实证据（outputs/eltdx/data/probe_bars_api.json，eltdx 3.3.7）：bars.get 是
  (code, period, start, count, adjust, ...) 的 keyword-only 接口，count<=800，start 从
  最新向历史偏移，没有 has_more/日期窗口，空页即末尾；KlineBar 字段是
  time(tz-aware datetime)/open/high/low/close/volume_lots/amount。
- docs/plans/eltdx-integration-implementation-plan.md T03（分页/批量/限速、周期与时间映射、
  量额单位与未复权基准、旧 DSB 合并排序去重、临时文件校验替换、断点续传、CLI 与报告）。

设计边界
========
1. 周期、时间、量额只经 EltdxCommon 的冻结实现（bar_to_wt_fields / BAR_PERIOD_MAP /
   resolve_instrument_lot_size），本模块不自建第二份映射。
2. DSB 只经 WtDataHelper.store_bars / read_dsb_bars，不另造 K 线存储。
3. 写盘顺序固定为：读旧 DSB、按 (date, time) 合并、排序、去重、同目录临时文件、
   read_dsb_bars 读回逐条校验、os.replace 原子替换。任何异常只清理临时文件，
   正式文件保持不变；合并后无新增/更新/清理时不重写，重复执行幂等。
4. 未复权基准：上游历史 K 线是未复权价，本模块不做任何复权或因子换算；报告固定记录
   adjustment=none。上游记录若携带复权字段一律忽略并记日志（未复权基准）。
5. 依赖边界：eltdx 只在真正创建 client/source 时延迟导入并校验版本；生产 CLI 默认创建
   真实 client（可选 --source-factory 覆盖），离线测试通过注入的 BarSource 驱动。
6. 单页映射失败会中止该代码的导入，已完成页保持有效（每页原子提交），
   不会用不完整数据覆盖正式文件。
"""

from __future__ import annotations

import argparse
import dataclasses
import importlib
import importlib.util
import json
import logging
import os
import sys
import tempfile
import time
from ctypes import POINTER
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Iterator, Mapping, Protocol, Sequence, runtime_checkable

import numpy as np

from wtpy.WtCoreDefs import WTSBarStruct
from wtpy.WtDataDefs import NpTypeBar
from wtpy.apps.EltdxCommon import (
    BAR_FIELDS,
    BAR_PERIOD_MAP,
    EltdxCodeError,
    EltdxConfigError,
    EltdxError,
    EltdxRecordError,
    EltdxTimeError,
    bar_to_wt_fields,
    normalize_trade_date,
    read_json,
    require_eltdx,
    resolve_instrument_lot_size,
    sha256_file,
    split_full_code,
    to_eltdx_full_code,
    to_wt_full_code,
    write_json_atomic,
)
from wtpy.apps.EltdxConfig import (
    CLI_EXIT_FAILURE,
    CLI_EXIT_OK,
    CLI_EXIT_USAGE,
    HISTORY_REPORT_SCHEMA,
)

LOG = logging.getLogger("wtpy.apps.EltdxHistory")

__all__ = [
    "HISTORY_STATE_SCHEMA",
    "HISTORY_ADJUSTMENT",
    "HISTORY_PERIOD_DIRS",
    "HISTORY_ROOT_ENV",
    "ELTDX_HISTORY_MODULE",
    "EltdxHistoryError",
    "BarPage",
    "BarSource",
    "DsbStore",
    "WtDataHelperStore",
    "EltdxClientBarSource",
    "MAX_BARS_PAGE_SIZE",
    "MAX_BARS_START",
    "BARS_ADJUST_MODE",
    "HISTORY_TIMEZONE",
    "build_eltdx_client",
    "close_eltdx_client",
    "RateLimiter",
    "MergeResult",
    "HistoryCheckpoint",
    "EltdxHistoryImporter",
    "batch_codes",
    "commit_bars",
    "checkpoint_filename",
    "dsb_path_for",
    "load_source_factory",
    "merge_bars",
    "parse_cli_date",
    "period_dir_of",
    "resolve_dsb_root",
    "run_cli",
    "wt_period_of",
    "main",
]

#: 断点续传状态文件的 schema，供 QA 解析。
HISTORY_STATE_SCHEMA = "eltdx.history.state.v1"
#: 未复权基准：本模块不写任何复权因子，报告固定声明该值。
HISTORY_ADJUSTMENT = "none"
#: WT 侧历史目录约定 <root>/his/<dir>/<EXCHG>/<EXCHG>.<code>.dsb（见 demos/test_datahelper）。
HISTORY_PERIOD_DIRS = {"m1": "min1", "m5": "min5", "d": "day"}
#: DSB 根目录的环境变量；未设置时用 <cwd>/storage。
HISTORY_ROOT_ENV = "WTPY_ELTDX_HISTORY_ROOT"
#: CLI 模块名，与 EltdxConfig.HISTORY_CLI_MODULE 保持一致。
ELTDX_HISTORY_MODULE = "wtpy.apps.EltdxHistory"
DEFAULT_DSB_ROOTNAME = "storage"
DEFAULT_PAGE_SIZE = 500
DEFAULT_BATCH_SIZE = 50
DEFAULT_MAX_RPS = 5.0
DEFAULT_MAX_PAGES = 4096
DEFAULT_CLIENT_TIMEOUT = 10.0
#: 上游 bars.get 的 count 上限（T10 真实测量：max_kline_page_size=800）。
MAX_BARS_PAGE_SIZE = 800
#: 上游 start 是 u16（真实返回 ValueError: start must be between 0 and 65535）。
MAX_BARS_START = 65535
#: 历史回补固定未复权；真实调用显式传 adjust="none"。
BARS_ADJUST_MODE = "none"
#: 上游 time 是 tz-aware datetime（+08:00）；归一化统一到东八区。
HISTORY_TIMEZONE = timezone(timedelta(hours=8))
_DSB_TMP_SUFFIX = ".tmp.dsb"

#: 上游记录中一旦出现即说明可能带复权信息；本模块忽略它们并记录（未复权基准）。
_ADJUSTMENT_FIELDS = (
    "adj_factor",
    "adjust",
    "adjust_factor",
    "adjustment",
    "price_adjusted",
    "forward_factor",
    "backward_factor",
)

_REPORT_LIMITATIONS = (
    "bars.get 已按 T10 真实证据（eltdx 3.3.7：start/count、count<=800、最新向历史、空页终止）适配；"
    "上游没有 has_more 与日期窗口参数，窗口由适配层按 trade_date 过滤",
    "分钟线 bar_time 取上游 time 的 HHMMSS（秒位必须为 0，公共映射会拒绝非 0 秒）；"
    "真实分钟线时间口径由 T10 复测",
    "本报告未做任何复权换算：真实调用显式 adjust=none，DSB 中的价格是上游未复权价",
    "断点续传按 start 偏移记录页号（page*count），要求重跑期间没有追加新的最新 K 线",
)


class EltdxHistoryError(EltdxError):
    """DSB 读写、临时文件校验或历史回补执行失败（契约第 12 节归入 eltdx.storage）。"""

    code = "eltdx.storage"


# ---------------------------------------------------------------------------
# 周期、日期、DSB 路径
# ---------------------------------------------------------------------------


def wt_period_of(period: Any) -> str:
    """上游周期映射为 WT 周期；只认契约冻结的 BAR_PERIOD_MAP。"""
    key = str(period).strip().lower()
    mapped = BAR_PERIOD_MAP.get(key)
    if mapped is None and key in ("m1", "m5", "d"):
        mapped = key
    if mapped is None:
        raise EltdxRecordError(
            "未知历史 K 线周期 %r，只接受 1m/5m/day" % (period,),
            detail={"period": period, "accepted": sorted(BAR_PERIOD_MAP)},
        )
    return mapped


def period_dir_of(wt_period: str, period_dirs: Mapping[str, str] | None = None) -> str:
    """WT 周期映射为 DSB 子目录名；允许调用方覆盖（WT 日线目录在不同部署下可能不同）。"""
    table = dict(HISTORY_PERIOD_DIRS)
    if period_dirs:
        table.update({str(key).strip().lower(): str(value) for key, value in period_dirs.items()})
    if wt_period not in table:
        raise EltdxConfigError(
            "缺少 WT 周期 %r 的 DSB 目录映射" % (wt_period,), detail={"wt_period": wt_period}
        )
    return table[wt_period]


def dsb_path_for(
    root: str | os.PathLike[str],
    wt_period: str,
    wt_full_code: str,
    *,
    period_dirs: Mapping[str, str] | None = None,
) -> str:
    """拼出 <root>/his/<period_dir>/<EXCHG>/<EXCHG>.<code>.dsb（与现有 WT 存储布局一致）。"""
    exchange, _, code = str(wt_full_code).partition(".")
    if not exchange or not code:
        raise EltdxCodeError("WT 合约代码必须是 EXCHG.code：%r" % (wt_full_code,))
    return os.path.join(
        os.path.abspath(os.fspath(root)),
        "his",
        period_dir_of(wt_period, period_dirs),
        exchange,
        "%s.%s.dsb" % (exchange, code),
    )


def resolve_dsb_root(root: str | os.PathLike[str] | None = None) -> str:
    """显式参数优先，其次 WTPY_ELTDX_HISTORY_ROOT，最后 <cwd>/storage；必须是绝对路径。"""
    candidate = os.fspath(root) if root is not None else os.environ.get(HISTORY_ROOT_ENV)
    if not candidate:
        candidate = os.path.join(os.getcwd(), DEFAULT_DSB_ROOTNAME)
    resolved = os.path.abspath(os.fspath(candidate))
    if not os.path.isabs(resolved):  # pragma: no cover - abspath 后必然绝对
        raise EltdxConfigError("DSB 根目录必须是绝对路径：%r" % (candidate,))
    return resolved


def parse_cli_date(value: Any, *, name: str = "date") -> int:
    """CLI 日期 YYYY-MM-DD（也接受 YYYYMMDD）转成真实存在的 YYYYMMDD 整数。"""
    text = str(value).strip()
    if len(text) == 10 and text[4] == "-" and text[7] == "-" and text.replace("-", "").isdigit():
        digits = text.replace("-", "")
    elif len(text) == 8 and text.isdigit():
        digits = text
    else:
        raise EltdxTimeError("%s 必须是 YYYY-MM-DD：%r" % (name, value), detail={name: value})
    return normalize_trade_date(int(digits))


def _format_date(value: int) -> str:
    return "%04d-%02d-%02d" % (value // 10000, (value // 100) % 100, value % 100)


# ---------------------------------------------------------------------------
# 分页结果与数据源
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class BarPage:
    """一页上游 K 线；bars 保持上游原始记录（未经映射）。"""

    bars: list[Any] = dataclasses.field(default_factory=list)
    has_more: bool = False
    source_version: str | None = None

    def __post_init__(self) -> None:
        self.bars = list(self.bars)

    def __len__(self) -> int:
        return len(self.bars)


@runtime_checkable
class BarSource(Protocol):
    """历史 K 线数据源协议（生产实现包 eltdx client，测试用 fake）。"""

    def fetch(
        self,
        full_code: str,
        period: str,
        start_date: int,
        end_date: int,
        page: int,
        page_size: int,
    ) -> BarPage:
        ...


class EltdxClientBarSource:
    """把真实 eltdx client.bars.get 归一化成本模块的 BarSource。

    T10 真实证据（eltdx 3.3.7，outputs/eltdx/data/probe_bars_api.json）：
    - 签名（keyword-only）：bars.get(code, *, period="day", start=0, count=800,
      adjust=None, ..., all_pages=False, page_size=800, ...)；count 上限 800。
    - 返回 KlineSeries，.bars 是 KlineBar 列表：time（tz-aware datetime）、
      open/high/low/close、volume_lots、amount；没有 trade_date/bar_time/volume_hand。
    - start/count 是「最新向历史」的偏移分页：start=0 取最近 count 根；没有 has_more，
      也没有日期窗口参数；空页就是历史末尾。

    适配职责（不改 T01 公共契约）：把 KlineBar 归一成 bar_to_wt_fields 认识的记录
    （trade_date/bar_time/open/high/low/close/amount/volume_hand），把 page 映射成
    start 偏移、把 page_size 截到 800 以内，并只用「本页原始记录是否为空 + 是否已越过
    start_date」判断还有没有下一页，不按 len >= page_size 猜测。显式 adjust="none"
    保持未复权基准；start 越过上游 u16 上限（65535）时按空页处理，不发非法请求。
    """

    def __init__(
        self,
        client: Any,
        *,
        adjust: str = BARS_ADJUST_MODE,
        source_version: str | None = None,
        max_page_size: int = MAX_BARS_PAGE_SIZE,
    ):
        if client is None:
            raise EltdxConfigError("EltdxClientBarSource 需要非空 client")
        self.client = client
        self.adjust = str(adjust if adjust is not None else BARS_ADJUST_MODE).strip().lower()
        if self.adjust != BARS_ADJUST_MODE:
            raise EltdxConfigError(
                "历史回补固定未复权（adjust=none），不接受 adjust=%r" % (adjust,),
                detail={"adjust": adjust},
            )
        self.max_page_size = int(max_page_size)
        if not 0 < self.max_page_size <= MAX_BARS_PAGE_SIZE:
            raise EltdxConfigError(
                "max_page_size 必须在 1..%d 之间（上游 count 上限）：%r"
                % (MAX_BARS_PAGE_SIZE, max_page_size)
            )
        self._source_version = source_version

    @property
    def source_version(self) -> str:
        if self._source_version:
            return self._source_version
        return _eltdx_source_version()

    def _bars_api(self) -> Any:
        bars = getattr(self.client, "bars", None)
        if bars is None:
            raise EltdxConfigError("client 缺少 bars 接口，无法拉取历史 K 线")
        getter = getattr(bars, "get", None)
        if not callable(getter):
            raise EltdxConfigError("client.bars 缺少可调用的 get 接口")
        return getter

    def page_geometry(self, page: int, page_size: int) -> tuple[int, int]:
        """page/page_size 映射成上游 (start, count)：count 截到 800，start = page*count。"""
        page_value = int(page)
        size_value = int(page_size)
        if page_value < 0:
            raise EltdxConfigError("page 不能为负：%r" % (page,))
        if size_value <= 0:
            raise EltdxConfigError("page_size 必须 >= 1：%r" % (page_size,))
        count = min(size_value, self.max_page_size)
        return page_value * count, count

    def fetch(
        self,
        full_code: str,
        period: str,
        start_date: int,
        end_date: int,
        page: int,
        page_size: int,
    ) -> BarPage:
        start, count = self.page_geometry(page, page_size)
        if start > MAX_BARS_START:
            # 上游 start 是 u16：越界会抛 ValueError，这里等价成空页结束历史。
            return BarPage(bars=[], has_more=False, source_version=self.source_version)
        series = self._request(full_code, period, start, count)
        records = [self._bar_record(bar) for bar in self._extract_bars(series)]
        self._check_adjust_mode(series)
        oldest = min((record["trade_date"] for record in records), default=None)
        # 用 >= 而不是 >：分钟线同一天还有更早的 bar，trade_date 相等时必须继续翻页；
        # 日线在 oldest==start_date 时多取一页（下一页全被窗口过滤）后自然终止。
        has_more = bool(records) and oldest is not None and oldest >= int(start_date)
        window_start = int(start_date)
        window_end = int(end_date)
        rows = [
            record for record in records if window_start <= record["trade_date"] <= window_end
        ]
        return BarPage(bars=rows, has_more=has_more, source_version=self.source_version)

    def _request(self, full_code: str, period: str, start: int, count: int) -> Any:
        getter = self._bars_api()
        try:
            return getter(
                str(full_code),
                period=str(period),
                start=int(start),
                count=int(count),
                adjust=self.adjust,
                all_pages=False,
            )
        except TypeError as exc:
            raise EltdxConfigError(
                "client.bars.get 签名与 eltdx 3.3.7 适配层不匹配：%s" % (exc,),
                detail={"full_code": full_code, "period": period, "start": start, "count": count},
            ) from None

    @staticmethod
    def _extract_bars(series: Any) -> list[Any]:
        bars = getattr(series, "bars", None)
        if bars is None:
            if isinstance(series, (list, tuple)):
                return list(series)
            raise EltdxHistoryError(
                "bars.get 返回值缺少 .bars：%s" % (type(series).__name__,),
                detail={"type": type(series).__name__},
            )
        return list(bars)

    @staticmethod
    def _check_adjust_mode(series: Any) -> None:
        mode = getattr(series, "adjust_mode", None)
        if mode is None:
            return
        text = str(mode).strip().lower()
        if text in ("", "none", "0", "unadjusted"):
            return
        raise EltdxHistoryError(
            "上游返回复权模式 %r，与未复权基准（adjust=none）不符" % (mode,),
            detail={"adjust_mode": mode},
        )

    def _bar_record(self, bar: Any) -> dict[str, Any]:
        """KlineBar 转成 bar_to_wt_fields 的输入记录（不改公共映射）。"""
        timestamp = getattr(bar, "time", None)
        if not isinstance(timestamp, datetime):
            raise EltdxRecordError(
                "KlineBar.time 必须是 datetime：%r" % (timestamp,),
                detail={"type": type(timestamp).__name__},
            )
        if timestamp.tzinfo is not None:
            timestamp = timestamp.astimezone(HISTORY_TIMEZONE)
        trade_date = timestamp.year * 10000 + timestamp.month * 100 + timestamp.day
        bar_time = timestamp.hour * 10000 + timestamp.minute * 100 + timestamp.second
        missing = [
            name
            for name in ("open", "high", "low", "close", "amount", "volume_lots")
            if not hasattr(bar, name)
        ]
        if missing:
            raise EltdxRecordError(
                "KlineBar 缺少字段 %s" % (",".join(missing),),
                detail={"missing": missing, "type": type(bar).__name__},
            )
        return {
            "trade_date": trade_date,
            "bar_time": bar_time,
            "open": bar.open,
            "high": bar.high,
            "low": bar.low,
            "close": bar.close,
            "amount": bar.amount,
            "volume_hand": bar.volume_lots,
        }


def _eltdx_source_version() -> str:
    """来源版本取已安装 eltdx 包版本（真实 client 没有 version 属性，不读 client）。"""
    try:
        version = require_eltdx()
    except EltdxError:
        return "eltdx:unknown"
    return "eltdx:%s" % (version,)


def build_eltdx_client(*, timeout: float = DEFAULT_CLIENT_TIMEOUT, module: Any = None) -> Any:
    """按 eltdx 3.3.7 真实 API 创建客户端（eltdx.Client，必要时回退 TdxClient）。

    依赖缺失/版本不符由 require_eltdx 抛 EltdxDependencyError（eltdx.dependency），
    不做静默降级；调用方负责 close。
    """
    require_eltdx(module)
    package = module if module is not None else importlib.import_module("eltdx")
    client_cls = getattr(package, "Client", None) or getattr(package, "TdxClient", None)
    if client_cls is None:
        raise EltdxConfigError("eltdx 未导出 Client/TdxClient，无法创建行情客户端")
    timeout_value = float(timeout)
    if timeout_value <= 0:
        raise EltdxConfigError("eltdx client 超时必须 > 0：%r" % (timeout,))
    return client_cls(timeout=timeout_value)


def close_eltdx_client(client: Any) -> None:
    """幂等关闭真实 client（测试替身可以没有 close）。"""
    closer = getattr(client, "close", None)
    if not callable(closer):
        return
    try:
        closer()
    except Exception:  # pragma: no cover - 关闭失败不掩盖主流程结果
        LOG.warning("关闭 eltdx client 失败", exc_info=True)


# ---------------------------------------------------------------------------
# 限速
# ---------------------------------------------------------------------------


class RateLimiter:
    """固定最小间隔限速器（1/max_rps 秒），时钟与 sleep 可注入以便测试。"""

    def __init__(
        self,
        max_rps: float = 0.0,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.max_rps = float(max_rps or 0.0)
        self.min_interval = 0.0 if self.max_rps <= 0 else 1.0 / self.max_rps
        self._clock = clock
        self._sleep = sleep
        self._next_allowed: float | None = None
        self.waits = 0
        self.total_wait_s = 0.0

    def wait(self) -> float:
        if self.min_interval <= 0.0:
            return 0.0
        now = self._clock()
        if self._next_allowed is None:
            self._next_allowed = now
        delay = self._next_allowed - now
        if delay > 0:
            self._sleep(delay)
            self.waits += 1
            self.total_wait_s += delay
            now = self._clock()
        self._next_allowed = max(now, self._next_allowed) + self.min_interval
        return max(delay, 0.0)


# ---------------------------------------------------------------------------
# DSB 读写
# ---------------------------------------------------------------------------


_NP_BAR_FIELDS = tuple(NpTypeBar.names)


def _check_bar_layout() -> None:
    if len(_NP_BAR_FIELDS) != len(BAR_FIELDS):
        raise EltdxHistoryError(
            "numpy K 线布局与 WTSBarStruct 不一致：%d vs %d" % (len(_NP_BAR_FIELDS), len(BAR_FIELDS)),
            detail={"np_fields": list(_NP_BAR_FIELDS), "bar_fields": list(BAR_FIELDS)},
        )


def _plain_number(value: Any) -> Any:
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    return value


@runtime_checkable
class DsbStore(Protocol):
    """DSB 读写协议：read 返回 BAR_FIELDS 键的 dict 列表，write 失败必须抛异常。"""

    def read(self, path: str) -> list[dict[str, Any]]:
        ...

    def write(self, path: str, bars: Sequence[Mapping[str, Any]], wt_period: str) -> None:
        ...


class WtDataHelperStore:
    """默认实现：只经 WtDataHelper.store_bars / read_dsb_bars 读写 DSB。"""

    def __init__(self, helper: Any = None):
        self._helper = helper

    @property
    def helper(self) -> Any:
        if self._helper is None:
            try:
                from wtpy.wrapper.WtDtHelper import WtDataHelper
            except Exception as exc:  # pragma: no cover - 环境缺原生库时
                raise EltdxHistoryError(
                    "无法导入 WtDataHelper：%s" % (exc,), detail={"cause": type(exc).__name__}
                ) from None
            self._helper = WtDataHelper()
        return self._helper

    def read(self, path: str) -> list[dict[str, Any]]:
        _check_bar_layout()
        if not os.path.isfile(path):
            return []
        kline = self.helper.read_dsb_bars(path)
        if kline is None:
            raise EltdxHistoryError("read_dsb_bars 读取失败：%s" % (path,), detail={"path": path})
        array = kline.ndarray
        if array is None:
            raise EltdxHistoryError("read_dsb_bars 未返回数据：%s" % (path,), detail={"path": path})
        records: list[dict[str, Any]] = []
        for row in array:
            records.append(
                {
                    name: _plain_number(row[_NP_BAR_FIELDS[position]])
                    for position, name in enumerate(BAR_FIELDS)
                }
            )
        return records

    def write(self, path: str, bars: Sequence[Mapping[str, Any]], wt_period: str) -> None:
        _check_bar_layout()
        if not bars:
            raise EltdxHistoryError("拒绝写入 0 条 K 线", detail={"path": path})
        array = np.zeros(len(bars), dtype=NpTypeBar)
        for row_index, fields in enumerate(bars):
            for position, name in enumerate(BAR_FIELDS):
                array[_NP_BAR_FIELDS[position]][row_index] = fields[name]
        pointer = array.ctypes.data_as(POINTER(WTSBarStruct))
        ok = bool(self.helper.store_bars(path, pointer, len(bars), wt_period))
        if not ok:
            raise EltdxHistoryError(
                "store_bars 写入失败：%s" % (path,),
                detail={"path": path, "count": len(bars), "period": wt_period},
            )


def _discard(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError:  # pragma: no cover - 清理失败不掩盖原始异常
        LOG.warning("清理临时文件失败：%s", path)


def commit_bars(
    store: DsbStore,
    path: str,
    bars: Sequence[Mapping[str, Any]],
    wt_period: str,
) -> str:
    """临时文件写入、read_dsb_bars 读回逐条校验、os.replace 原子替换。

    返回正式文件（替换后）的 SHA-256。任何异常都只清理临时文件，正式文件保持不变。
    """
    if not bars:
        raise EltdxHistoryError("拒绝提交 0 条 K 线", detail={"path": path})
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        prefix="." + os.path.basename(path) + ".", suffix=_DSB_TMP_SUFFIX, dir=directory, delete=False
    )
    temp_path = handle.name
    handle.close()
    _discard(temp_path)  # 交给原生库从头创建，避免空文件被误判为已有数据
    replaced = False
    try:
        store.write(temp_path, bars, wt_period)
        written = store.read(temp_path)
        if len(written) != len(bars):
            raise EltdxHistoryError(
                "临时 DSB 读回条数不一致：%d != %d" % (len(written), len(bars)),
                detail={"temp": temp_path, "path": path, "expected": len(bars), "read": len(written)},
            )
        for index, (got, want) in enumerate(zip(written, bars)):
            for name in BAR_FIELDS:
                if got.get(name) != want.get(name):
                    raise EltdxHistoryError(
                        "临时 DSB 第 %d 条字段 %s 校验失败：%r != %r"
                        % (index, name, got.get(name), want.get(name)),
                        detail={
                            "index": index,
                            "field": name,
                            "expected": want.get(name),
                            "read": got.get(name),
                        },
                    )
        try:  # 尽力刷盘；失败不影响原子替换语义
            with open(temp_path, "rb+") as handle:
                os.fsync(handle.fileno())
        except OSError:  # pragma: no cover
            LOG.debug("fsync 临时 DSB 失败：%s", temp_path)
        os.replace(temp_path, path)
        replaced = True
    finally:
        if not replaced:
            _discard(temp_path)
    return sha256_file(path)


# ---------------------------------------------------------------------------
# 合并 / 排序 / 去重
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class MergeResult:
    bars: list[dict[str, Any]]
    added: int = 0
    updated: int = 0
    duplicates: int = 0
    pruned: int = 0

    @property
    def changed(self) -> bool:
        return bool(self.added or self.updated or self.pruned)


def bar_key(wt_period: str, fields: Mapping[str, Any]) -> tuple[int, int]:
    """合并键：日线 (date, 0)，分钟线 (date=19900101, time=HHMM)。"""
    if wt_period == "d":
        return int(fields["date"]), 0
    return int(fields["date"]), int(fields["time"])


def _bars_equal(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return all(left.get(name) == right.get(name) for name in BAR_FIELDS)


def merge_bars(
    existing: Iterable[Mapping[str, Any]],
    incoming: Iterable[Mapping[str, Any]],
    *,
    wt_period: str,
) -> MergeResult:
    """旧 DSB 与新数据按 (date, time) 合并；新数据覆盖同键旧数据，结果按时间升序去重。"""
    merged: dict[tuple[int, int], dict[str, Any]] = {}
    pruned = 0
    for fields in existing:
        key = bar_key(wt_period, fields)
        if key in merged:
            pruned += 1
        merged[key] = {name: fields.get(name) for name in BAR_FIELDS}
    added = updated = duplicates = 0
    for fields in incoming:
        key = bar_key(wt_period, fields)
        record = {name: fields.get(name) for name in BAR_FIELDS}
        current = merged.get(key)
        if current is None:
            merged[key] = record
            added += 1
        elif _bars_equal(current, record):
            duplicates += 1
        else:
            merged[key] = record
            updated += 1
    bars = [merged[key] for key in sorted(merged)]
    return MergeResult(bars=bars, added=added, updated=updated, duplicates=duplicates, pruned=pruned)


def batch_codes(codes: Sequence[str], batch_size: int) -> list[list[str]]:
    """把代码列表按给定顺序切批（不重排、不去重，去重由调用方完成）。"""
    if batch_size <= 0:
        raise EltdxConfigError("批量大小必须 >= 1：%r" % (batch_size,))
    return [list(codes[index : index + batch_size]) for index in range(0, len(codes), batch_size)]


# ---------------------------------------------------------------------------
# 断点续传
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class HistoryCheckpoint:
    """单代码单周期的断点：记录已提交到第几页，以及累计计数。"""

    code: str
    period: str
    start: int
    end: int
    next_page: int = 0
    fetched: int = 0
    added: int = 0
    updated: int = 0
    duplicates: int = 0
    status: str = "partial"
    source_version: str | None = None
    updated_ts: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": HISTORY_STATE_SCHEMA,
            "code": self.code,
            "period": self.period,
            "start": self.start,
            "end": self.end,
            "next_page": self.next_page,
            "fetched": self.fetched,
            "added": self.added,
            "updated": self.updated,
            "duplicates": self.duplicates,
            "status": self.status,
            "source_version": self.source_version,
            "updated_ts": self.updated_ts,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "HistoryCheckpoint":
        try:
            return cls(
                code=str(payload["code"]),
                period=str(payload["period"]),
                start=int(payload["start"]),
                end=int(payload["end"]),
                next_page=int(payload.get("next_page", 0)),
                fetched=int(payload.get("fetched", 0)),
                added=int(payload.get("added", 0)),
                updated=int(payload.get("updated", 0)),
                duplicates=int(payload.get("duplicates", 0)),
                status=str(payload.get("status", "partial")),
                source_version=payload.get("source_version"),
                updated_ts=float(payload.get("updated_ts", 0.0)),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise EltdxHistoryError(
                "断点文件字段非法：%s" % (exc,), detail={"payload": dict(payload)}
            ) from None


def checkpoint_filename(code: str, period: str) -> str:
    """断点文件名用 WT 全码：SSE.600000_day.json（不接受 sh600000 之类上游写法）。"""
    exchange, digits = split_full_code(code)
    return "%s_%s.json" % (to_wt_full_code(exchange, digits), str(period).strip().lower())


# ---------------------------------------------------------------------------
# 导入器
# ---------------------------------------------------------------------------


class EltdxHistoryImporter:
    """历史 K 线回补主流程：分页抓取、映射、合并旧 DSB、原子替换、报告。"""

    def __init__(
        self,
        source: BarSource,
        *,
        dsb_root: str | os.PathLike[str],
        store: DsbStore | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
        batch_size: int = DEFAULT_BATCH_SIZE,
        max_rps: float = DEFAULT_MAX_RPS,
        max_pages: int = DEFAULT_MAX_PAGES,
        state_dir: str | os.PathLike[str] | None = None,
        sec_type: str = "stock",
        lot_size: float | None = None,
        lot_size_overrides: Mapping[str, Any] | None = None,
        allow_convertible_bond: bool = False,
        resume: bool = False,
        dry_run: bool = False,
        period_dirs: Mapping[str, str] | None = None,
        rate_limiter: RateLimiter | None = None,
        clock: Callable[[], float] = time.time,
        logger: logging.Logger | None = None,
    ):
        if int(page_size) <= 0:
            raise EltdxConfigError("page_size 必须 >= 1：%r" % (page_size,))
        if int(batch_size) <= 0:
            raise EltdxConfigError("batch_size 必须 >= 1：%r" % (batch_size,))
        if int(max_pages) <= 0:
            raise EltdxConfigError("max_pages 必须 >= 1：%r" % (max_pages,))
        self.source = source
        self.dsb_root = resolve_dsb_root(dsb_root)
        self.store: DsbStore = store if store is not None else WtDataHelperStore()
        self.page_size = int(page_size)
        self.batch_size = int(batch_size)
        self.max_pages = int(max_pages)
        self.sec_type = str(sec_type)
        self.lot_size = lot_size
        self.lot_size_overrides = dict(lot_size_overrides or {})
        self.allow_convertible_bond = bool(allow_convertible_bond)
        self.resume = bool(resume)
        self.dry_run = bool(dry_run)
        self.period_dirs = dict(period_dirs or {})
        self.state_dir = os.path.abspath(
            os.fspath(state_dir)
            if state_dir is not None
            else os.path.join(self.dsb_root, "state", "history")
        )
        self.limiter = rate_limiter if rate_limiter is not None else RateLimiter(max_rps)
        self._clock = clock
        self.logger = logger or LOG
        #: 每代码的页内进度，失败时并入失败条目，避免报告把已提交的页算成 0。
        self._progress: dict[tuple[str, str], dict[str, int]] = {}

    # -- 源版本 -------------------------------------------------------------
    @property
    def source_version(self) -> str:
        candidate = getattr(self.source, "source_version", None)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
        return "unknown"

    # -- 断点 ---------------------------------------------------------------
    def checkpoint_path(self, code: str, period: str) -> str:
        return os.path.join(self.state_dir, checkpoint_filename(code, period))

    def load_checkpoint(self, code: str, period: str) -> HistoryCheckpoint | None:
        path = self.checkpoint_path(code, period)
        if not os.path.isfile(path):
            return None
        try:
            payload = read_json(path)
            checkpoint = HistoryCheckpoint.from_dict(payload)
        except EltdxHistoryError as exc:
            self.logger.warning("忽略非法断点文件 %s：%s", path, exc)
            return None
        except (OSError, ValueError) as exc:
            self.logger.warning("忽略损坏的断点文件 %s：%s", path, exc)
            return None
        if checkpoint.code != code or checkpoint.period != str(period).strip().lower():
            self.logger.warning("断点文件与请求不匹配，忽略：%s", path)
            return None
        return checkpoint

    def save_checkpoint(self, checkpoint: HistoryCheckpoint) -> str:
        os.makedirs(self.state_dir, exist_ok=True)
        checkpoint.updated_ts = float(self._clock())
        return write_json_atomic(self.checkpoint_path(checkpoint.code, checkpoint.period), checkpoint.to_dict())

    def clear_checkpoint(self, code: str, period: str) -> None:
        _discard(self.checkpoint_path(code, period))

    # -- 主流程 -------------------------------------------------------------
    def run(
        self,
        codes: Iterable[str],
        period: str,
        start_date: int | str,
        end_date: int | str,
    ) -> dict[str, Any]:
        started = self._clock()
        period_key = str(period).strip().lower()
        wt_period = wt_period_of(period_key)
        start = (
            parse_cli_date(start_date, name="start")
            if isinstance(start_date, str)
            else normalize_trade_date(start_date)
        )
        end = (
            parse_cli_date(end_date, name="end")
            if isinstance(end_date, str)
            else normalize_trade_date(end_date)
        )
        if start > end:
            raise EltdxTimeError(
                "起始日期晚于结束日期：%d > %d" % (start, end), detail={"start": start, "end": end}
            )
        normalized: list[str] = []
        for raw in _iter_codes(codes):
            exchange, digits = split_full_code(raw)
            wt_code = to_wt_full_code(exchange, digits)
            if wt_code not in normalized:
                normalized.append(wt_code)
        if not normalized:
            raise EltdxConfigError("必须至少提供一个带市场信息的代码，例如 SSE.600000")

        entries: list[dict[str, Any]] = []
        failures = 0
        batches = batch_codes(normalized, self.batch_size)
        for batch_index, batch in enumerate(batches, start=1):
            self.logger.debug("批次 %d/%d：%d 个代码", batch_index, len(batches), len(batch))
            for raw_code in batch:
                try:
                    entry = self.import_code(raw_code, period_key, start, end)
                except EltdxError as exc:
                    entry = self._failure_entry(raw_code, period_key, start, end, exc)
                except Exception as exc:  # 单代码异常不得中断整批
                    self.logger.exception("代码 %s 回补出现非预期异常", raw_code)
                    entry = self._failure_entry(
                        raw_code, period_key, start, end, EltdxHistoryError("非预期异常：%s" % (exc,))
                    )
                if entry.get("status") == "failed":
                    failures += 1
                entries.append(entry)
        totals: dict[str, int] = {name: 0 for name in _TOTAL_FIELDS}
        for entry in entries:
            for name in _TOTAL_FIELDS:
                totals[name] += int(entry.get(name, 0) or 0)
        totals["codes"] = len(entries)
        totals["failed_codes"] = failures
        report = {
            "schema": HISTORY_REPORT_SCHEMA,
            "generated_ts": int(time.time()),
            "period": period_key,
            "wt_period": wt_period,
            "start": start,
            "end": end,
            "start_date": _format_date(start),
            "end_date": _format_date(end),
            "dry_run": self.dry_run,
            "resume": self.resume,
            "adjustment": HISTORY_ADJUSTMENT,
            "sec_type": self.sec_type,
            "dsb_root": self.dsb_root,
            "state_dir": self.state_dir,
            "source_version": self.source_version,
            "page_size": self.page_size,
            "batch_size": self.batch_size,
            "codes": entries,
            "totals": totals,
            "elapsed_ms": int(max(self._clock() - started, 0.0) * 1000),
            "limitations": list(_REPORT_LIMITATIONS),
        }
        return report

    def import_code(self, code: str, period: str, start: int, end: int) -> dict[str, Any]:
        wt_period = wt_period_of(period)
        period_key = str(period).strip().lower()
        exchange, digits = split_full_code(code)
        wt_code = to_wt_full_code(exchange, digits)
        eltdx_code = to_eltdx_full_code(exchange, digits)
        lot = resolve_instrument_lot_size(
            self.sec_type,
            lot_size=self.lot_size,
            overrides=self.lot_size_overrides,
            full_code=wt_code,
            allow_convertible_bond=self.allow_convertible_bond,
        )
        cx_path = dsb_path_for(self.dsb_root, wt_period, wt_code, period_dirs=self.period_dirs)
        progress: dict[str, int] = {
            "pages": 0,
            "fetched": 0,
            "added": 0,
            "updated": 0,
            "duplicates": 0,
            "pruned": 0,
            "stored": 0,
            "resumed_from_page": 0,
        }
        self._progress[(wt_code, period_key)] = progress
        existing = self.store.read(cx_path) if os.path.isfile(cx_path) else []
        checkpoint = self.load_checkpoint(wt_code, period_key) if self.resume else None
        start_page = 0
        resumed_from = 0
        if (
            checkpoint is not None
            and checkpoint.status == "partial"
            and checkpoint.start == start
            and checkpoint.end == end
        ):
            start_page = max(int(checkpoint.next_page), 0)
            resumed_from = start_page
            progress["resumed_from_page"] = start_page
            if start_page:
                self.logger.info("断点续传 %s %s：从第 %d 页继续", wt_code, period_key, start_page)

        fetched = added = updated = duplicates = pruned = pages = invalid = 0
        missing = 0
        page = start_page
        digest: str | None = None
        while True:
            if pages >= self.max_pages:
                raise EltdxHistoryError(
                    "分页数超过上限 %d，疑似上游 has_more 异常" % (self.max_pages,),
                    detail={"code": wt_code, "period": period_key, "pages": pages},
                )
            self.limiter.wait()
            page_result = self.source.fetch(eltdx_code, period_key, start, end, page, self.page_size)
            page_bars = list(page_result.bars)
            pages += 1
            if not page_bars:
                # 上游按 start/count 分页且没有日期窗口：本页过滤后为空时，只有
                # has_more 为假（原始页为空，或已越过 start_date）才终止。
                if not page_result.has_more:
                    break
                page += 1
                continue
            fetched += len(page_bars)
            mapped: list[dict[str, Any]] = []
            problems: list[dict[str, Any]] = []
            ignored = 0
            for position, bar in enumerate(page_bars):
                if any(_has_field(bar, name) for name in _ADJUSTMENT_FIELDS):
                    ignored += 1
                try:
                    mapped.append(bar_to_wt_fields(period_key, bar, lot_size=lot))
                except EltdxError as exc:
                    problems.append(
                        {
                            "page": page,
                            "index": position,
                            "code": getattr(exc, "code", "eltdx.record"),
                            "detail": getattr(exc, "detail", None),
                        }
                    )
            if problems:
                invalid += len(problems)
                raise EltdxRecordError(
                    "第 %d 页有 %d 条 K 线映射失败，已中止该代码导入" % (page, len(problems)),
                    detail={"code": wt_code, "period": period_key, "problems": problems[:5]},
                )
            if ignored:
                self.logger.info(
                    "%s 第 %d 页有 %d 条记录携带复权字段，已忽略（未复权基准）", wt_code, page, ignored
                )
            result = merge_bars(existing, mapped, wt_period=wt_period)
            added += result.added
            updated += result.updated
            duplicates += result.duplicates
            pruned += result.pruned
            existing = result.bars
            if result.changed and not self.dry_run:
                digest = commit_bars(self.store, cx_path, result.bars, wt_period)
            if result.changed:
                self.logger.info(
                    "%s %s 第 %d 页：新增 %d 更新 %d 重复 %d",
                    wt_code,
                    period_key,
                    page,
                    result.added,
                    result.updated,
                    result.duplicates,
                )
            progress.update(
                {
                    "pages": pages,
                    "fetched": fetched,
                    "added": added,
                    "updated": updated,
                    "duplicates": duplicates,
                    "pruned": pruned,
                    "stored": len(existing),
                }
            )
            if not self.dry_run:
                self.save_checkpoint(
                    HistoryCheckpoint(
                        code=wt_code,
                        period=period_key,
                        start=start,
                        end=end,
                        next_page=page + 1,
                        fetched=fetched,
                        added=added,
                        updated=updated,
                        duplicates=duplicates,
                        status="partial",
                        source_version=self.source_version,
                    )
                )
            if not page_result.has_more:
                break
            page += 1

        if not self.dry_run:
            self.clear_checkpoint(wt_code, period_key)
        self._progress.pop((wt_code, period_key), None)
        stored = len(existing)
        missing = 1 if fetched == 0 else 0  # 请求窗口内源端没有任何 K 线
        status = "failed" if invalid else ("empty" if fetched == 0 else "ok")
        return {
            "code": wt_code,
            "eltdx_code": eltdx_code,
            "period": period_key,
            "wt_period": wt_period,
            "lot_size": lot,
            "dsb_path": cx_path,
            "pages": pages,
            "fetched": fetched,
            "added": added,
            "updated": updated,
            "duplicates": duplicates,
            "pruned": pruned,
            "missing": missing,
            "failed": invalid,
            "stored": stored,
            "resumed_from_page": resumed_from,
            "status": status,
            "source_version": self.source_version,
            "dsb_sha256": digest,
            "error": None,
        }

    def _failure_entry(
        self, code: str, period: str, start: int, end: int, exc: EltdxError
    ) -> dict[str, Any]:
        try:
            exchange, digits = split_full_code(code)
            wt_code = to_wt_full_code(exchange, digits)
            eltdx_code = to_eltdx_full_code(exchange, digits)
            path = dsb_path_for(
                self.dsb_root, wt_period_of(period), wt_code, period_dirs=self.period_dirs
            )
        except EltdxError:
            wt_code = str(code)
            eltdx_code = str(code)
            path = ""
        period_key = str(period).strip().lower()
        progress = self._progress.pop(
            (wt_code, period_key),
            {
                "pages": 0,
                "fetched": 0,
                "added": 0,
                "updated": 0,
                "duplicates": 0,
                "pruned": 0,
                "stored": 0,
                "resumed_from_page": 0,
            },
        )
        return {
            "code": wt_code,
            "eltdx_code": eltdx_code,
            "period": str(period),
            "wt_period": BAR_PERIOD_MAP.get(str(period)),
            "lot_size": self.lot_size,
            "dsb_path": path,
            "pages": progress["pages"],
            "fetched": progress["fetched"],
            "added": progress["added"],
            "updated": progress["updated"],
            "duplicates": progress["duplicates"],
            "pruned": progress["pruned"],
            "missing": 0,
            "failed": 1,
            "stored": progress["stored"],
            "resumed_from_page": progress["resumed_from_page"],
            "status": "failed",
            "source_version": self.source_version,
            "dsb_sha256": None,
            "error": {
                "code": getattr(exc, "code", "eltdx.error"),
                "message": str(exc),
                "detail": getattr(exc, "detail", None),
            },
        }


_TOTAL_FIELDS = (
    "pages",
    "fetched",
    "added",
    "updated",
    "duplicates",
    "pruned",
    "missing",
    "failed",
    "stored",
)


def _has_field(record: Any, key: str) -> bool:
    if isinstance(record, Mapping):
        return key in record
    return hasattr(record, key)


def _iter_codes(codes: Any) -> Iterator[str]:
    if codes is None:
        return
    if isinstance(codes, (str, bytes)):
        items: Iterable[Any] = [codes]
    else:
        items = codes
    for item in items:
        if isinstance(item, bytes):
            item = item.decode("utf-8")
        for part in str(item).split(","):
            text = part.strip()
            if text:
                yield text


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def load_source_factory(spec: str) -> Callable[[], BarSource]:
    """加载 --source-factory：module:func 或 /path/file.py:func，调用后返回 BarSource。"""
    text = str(spec or "").strip()
    if not text:
        raise EltdxConfigError("--source-factory 不能为空")
    module_part, separator, attribute = text.rpartition(":")
    if not separator or not module_part or not attribute:
        raise EltdxConfigError(
            "--source-factory 必须是 module:func 或 /path/file.py:func：%r" % (spec,)
        )
    target = None
    if module_part.endswith(".py") or os.sep in module_part or "/" in module_part:
        path = os.path.abspath(module_part)
        if not os.path.isfile(path):
            raise EltdxConfigError("--source-factory 指向的文件不存在：%s" % (path,))
        module_name = "wtpy_eltdx_history_factory_%d" % (abs(hash(path)) % 10**12,)
        module_spec = importlib.util.spec_from_file_location(module_name, path)
        if module_spec is None or module_spec.loader is None:
            raise EltdxConfigError("无法加载 --source-factory 文件：%s" % (path,))
        module = importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(module)
        target = module
    else:
        try:
            target = importlib.import_module(module_part)
        except Exception as exc:
            raise EltdxConfigError(
                "无法导入 --source-factory 模块 %r：%s" % (module_part, exc)
            ) from None
    factory = getattr(target, attribute, None)
    if not callable(factory):
        raise EltdxConfigError("--source-factory 目标不可调用：%r" % (spec,))
    return factory


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m wtpy.apps.EltdxHistory",
        description="把 eltdx 历史 K 线回补进 WT DSB（契约第 14 节）。",
    )
    parser.add_argument(
        "--codes", action="append", metavar="CODES", help="带市场信息的代码，逗号分隔且可重复"
    )
    parser.add_argument("--start", required=True, metavar="YYYY-MM-DD", help="起始交易日")
    parser.add_argument("--end", required=True, metavar="YYYY-MM-DD", help="结束交易日")
    parser.add_argument("--period", required=True, metavar="1m|5m|day", help="K 线周期")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写盘")
    parser.add_argument("--report", metavar="PATH", help="导入报告输出路径（JSON）")
    parser.add_argument(
        "--root", metavar="DIR", help="DSB 根目录（默认 WTPY_ELTDX_HISTORY_ROOT 或 <cwd>/storage）"
    )
    parser.add_argument("--state-dir", metavar="DIR", help="断点目录（默认 <root>/state/history）")
    parser.add_argument("--resume", action="store_true", help="从断点继续")
    parser.add_argument("--page-size", type=int, default=DEFAULT_PAGE_SIZE, help="每页条数")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE, help="每批代码数")
    parser.add_argument(
        "--max-rps", type=float, default=DEFAULT_MAX_RPS, help="每秒最大请求数，0 表示不限速"
    )
    parser.add_argument("--sec-type", default="stock", help="品种类型：stock/etf/convertible_bond")
    parser.add_argument("--lot-size", type=float, default=None, help="显式每手数量（默认按品种解析）")
    parser.add_argument(
        "--allow-convertible-bond", action="store_true", help="允许可转债（未验收）"
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_CLIENT_TIMEOUT,
        help="eltdx client 超时秒数（默认 10）",
    )
    parser.add_argument(
        "--source-factory",
        metavar="SPEC",
        help="可选覆盖：数据源工厂 module:func 或 file.py:func（默认创建真实 eltdx client）",
    )
    parser.add_argument(
        "--period-dir", action="append", metavar="WT_PERIOD=DIR", help="覆盖 DSB 周期目录名"
    )
    return parser


def _parse_period_dirs(values: Sequence[str] | None) -> dict[str, str]:
    table: dict[str, str] = {}
    for item in values or ():
        key, separator, value = str(item).partition("=")
        if not separator or not key.strip() or not value.strip():
            raise EltdxConfigError("--period-dir 必须是 WT_PERIOD=DIR：%r" % (item,))
        table[key.strip().lower()] = value.strip()
    return table


def run_cli(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：返回契约第 14 节的退出码 0/2/3。"""
    parser = _build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:  # argparse 的 --help 与用法错误
        return CLI_EXIT_OK if exc.code in (0, None) else CLI_EXIT_USAGE

    try:
        period = str(args.period).strip().lower()
        wt_period_of(period)
        start = parse_cli_date(args.start, name="start")
        end = parse_cli_date(args.end, name="end")
        if start > end:
            raise EltdxTimeError("起始日期晚于结束日期：%r > %r" % (args.start, args.end))
        codes = list(_iter_codes(args.codes))
        if not codes:
            raise EltdxConfigError("必须提供 --codes，例如 --codes SSE.600000,SZSE.000001")
        for code in codes:  # 用法错误（裸六位代码等）必须返回 2，而不是执行失败 3
            split_full_code(code)
        period_dirs = _parse_period_dirs(args.period_dir)
        dsb_root = resolve_dsb_root(args.root)
        factory = load_source_factory(args.source_factory) if args.source_factory else None
    except EltdxError as exc:
        print(
            "eltdx-history usage error: [%s] %s" % (getattr(exc, "code", "eltdx.config"), exc),
            file=sys.stderr,
        )
        return CLI_EXIT_USAGE

    client = None
    try:
        if factory is not None:
            source = factory()
        else:
            client = build_eltdx_client(timeout=args.timeout)
            source = EltdxClientBarSource(client)
    except EltdxError as exc:
        if client is not None:
            close_eltdx_client(client)
        print("eltdx-history: [%s] %s" % (getattr(exc, "code", "eltdx.error"), exc), file=sys.stderr)
        return (
            CLI_EXIT_USAGE
            if getattr(exc, "code", "") in ("eltdx.dependency", "eltdx.config")
            else CLI_EXIT_FAILURE
        )
    except Exception as exc:
        if client is not None:
            close_eltdx_client(client)
        print("eltdx-history: 无法创建 eltdx client/数据源：%s" % (exc,), file=sys.stderr)
        return CLI_EXIT_FAILURE

    try:
        return _run_import(
            args,
            source,
            codes=codes,
            period=period,
            start=start,
            end=end,
            dsb_root=dsb_root,
            period_dirs=period_dirs,
        )
    finally:
        if client is not None:
            close_eltdx_client(client)


def _run_import(
    args: argparse.Namespace,
    source: BarSource,
    *,
    codes: Sequence[str],
    period: str,
    start: int,
    end: int,
    dsb_root: str,
    period_dirs: Mapping[str, str],
) -> int:
    """构造导入器、执行回补、写报告并给出退出码（真实 client 由 run_cli 负责关闭）。"""
    importer = EltdxHistoryImporter(
        source,
        dsb_root=dsb_root,
        page_size=args.page_size,
        batch_size=args.batch_size,
        max_rps=args.max_rps,
        state_dir=args.state_dir,
        sec_type=args.sec_type,
        lot_size=args.lot_size,
        allow_convertible_bond=args.allow_convertible_bond,
        resume=args.resume,
        dry_run=args.dry_run,
        period_dirs=period_dirs,
    )
    try:
        report = importer.run(codes, period, start, end)
    except EltdxError as exc:
        print("eltdx-history: [%s] %s" % (getattr(exc, "code", "eltdx.error"), exc), file=sys.stderr)
        return CLI_EXIT_FAILURE
    except KeyboardInterrupt:
        print("eltdx-history: 已中断；断点已保存，可用 --resume 继续", file=sys.stderr)
        return CLI_EXIT_FAILURE

    if args.report:
        try:
            write_json_atomic(args.report, report)
        except (OSError, EltdxError) as exc:
            print("eltdx-history: 写入报告失败：%s" % (exc,), file=sys.stderr)
            return CLI_EXIT_FAILURE
    totals = report["totals"]
    print(
        "eltdx-history: period=%s codes=%d fetched=%d added=%d updated=%d duplicates=%d "
        "missing=%d failed=%d%s"
        % (
            report["period"],
            totals["codes"],
            totals["fetched"],
            totals["added"],
            totals["updated"],
            totals["duplicates"],
            totals["missing"],
            totals["failed"],
            " (dry-run)" if report["dry_run"] else "",
        )
    )
    if not args.report:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return CLI_EXIT_OK if totals["failed_codes"] == 0 else CLI_EXIT_FAILURE


def main(argv: Sequence[str] | None = None) -> int:
    return run_cli(argv)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
