"""通过既有 WT 扩展点提供本地复权数据（T04，schema v2）。

两个通道（契约 13.1，T01 冻结）：

* load_adj_factors(stdCode, feeder)：WT 原生通道只能表达**单一乘法后复权因子**。
  本实现只读 adj_factor_event；先用 wt_multiplicative_series 判定，全部 hfq_offset=0
  才按日期升序喂 feeder；非零 offset、空事件集、只有 v1 遗留单因子行一律抛
  EltdxAdjustmentError(eltdx.adj)，绝不 scale-only，也绝不静默返回 False。
* load_final_his_bars(stdCode, period, feeder)：精确仿射复权通道。读未复权 DSB，
  按 mode(qfq/hfq) 用 coefficients_for_bar + adjusted_price 只改 OHLC（2 位小数），
  vol/money/date/time 不变，不回写 DSB；mode=none 直通未复权。

数据库只读（file:...?mode=ro + query_only），不建库、不写库、不联网；v1 的
adj_factor 单因子表不再作为任何复权数据源。
"""

from __future__ import annotations

import ctypes
import os
from typing import Any, Callable, Mapping

import numpy as np

from wtpy.ExtModuleDefs import BaseExtDataLoader
from wtpy.WtCoreDefs import WTSBarStruct
from wtpy.WtDataDefs import NpTypeBar
from wtpy.apps.EltdxCommon import (
    BAR_FIELDS,
    MINUTE_BAR_BASE_DATE,
    AdjustmentFactor,
    EltdxAdjustmentError,
    EltdxCodeError,
    EltdxConfigError,
    adjusted_bar_fields,
    split_full_code,
    to_wt_full_code,
    wt_multiplicative_series,
)
from wtpy.apps.EltdxConfig import (
    ADJ_FACTOR_EVENT_TABLE,
    EltdxStorage,
    legacy_adj_factor_rows,
    read_adj_factor_events,
    sqlite_connect,
)

__all__ = ["EltdxDataLoader", "ADJUST_MODES", "DEFAULT_ADJUST_MODE"]

#: load_final_his_bars 支持的复权模式；默认 none（直通未复权）。
ADJUST_MODES = ("none", "qfq", "hfq")
DEFAULT_ADJUST_MODE = "none"

#: WT 周期 -> DSB 周期目录键（与 T03 EltdxHistory 的 HISTORY_PERIOD_DIRS 一致）。
_PERIOD_KEYS = {
    "m1": "m1",
    "1m": "m1",
    "m5": "m5",
    "5m": "m5",
    "d": "d",
    "d1": "d",
    "day": "d",
}


class EltdxDataLoader(BaseExtDataLoader):
    """从 eltdx F10 SQLite 库读取复权事件。

    db_path 显式给出时使用该文件；否则用数据根目录契约里的 <root>/eltdx_f10.sqlite3。
    adjust_mode/dsb_root 绑定配置（见 from_config），默认 none 直通。
    """

    def __init__(
        self,
        db_path: str | os.PathLike[str] | None = None,
        *,
        root: str | os.PathLike[str] | None = None,
        environ: Mapping[str, str] | None = None,
        adjust_mode: str = DEFAULT_ADJUST_MODE,
        dsb_root: str | os.PathLike[str] | None = None,
        bar_reader: Callable[[str], list[dict[str, Any]]] | None = None,
        helper: Any = None,
    ) -> None:
        super().__init__()
        self._storage = EltdxStorage.from_root(root, environ=environ)
        self._db_path = os.path.abspath(os.fspath(db_path)) if db_path else self._storage.db_path
        self._adjust_mode = self._normalize_mode(adjust_mode)
        self._dsb_root = os.path.abspath(os.fspath(dsb_root)) if dsb_root else None
        self._bar_reader = bar_reader
        self._helper = helper

    @classmethod
    def from_config(
        cls,
        config: Any,
        *,
        db_path: str | os.PathLike[str] | None = None,
        environ: Mapping[str, str] | None = None,
        bar_reader: Callable[[str], list[dict[str, Any]]] | None = None,
        helper: Any = None,
    ) -> "EltdxDataLoader":
        """从 EltdxParserConfig / 配置映射绑定 adjust_mode 与 dsb_root。"""
        if isinstance(config, Mapping):
            data = dict(config)
        else:
            data = {
                "data_root": getattr(config, "data_root", None),
                "extras": dict(getattr(config, "extras", {}) or {}),
            }
        extras = dict(data.get("extras") or {})
        adjust_mode = data.get("adjust_mode", extras.get("adjust_mode", DEFAULT_ADJUST_MODE))
        dsb_root = data.get("dsb_root", extras.get("dsb_root"))
        return cls(
            db_path=db_path,
            root=data.get("data_root"),
            environ=environ,
            adjust_mode=adjust_mode,
            dsb_root=dsb_root,
            bar_reader=bar_reader,
            helper=helper,
        )

    # -- 属性 --------------------------------------------------------
    @property
    def db_path(self) -> str:
        return self._db_path

    @property
    def storage(self) -> EltdxStorage:
        return self._storage

    @property
    def adjust_mode(self) -> str:
        return self._adjust_mode

    def __call__(self, stdCode: str = "", feeder: Any = None) -> bool:
        return self.load_adj_factors(stdCode, feeder)

    # ------------------------------------------------------------------
    # WT 乘法因子通道：只允许全部 hfq_offset=0 的后复权事件
    # ------------------------------------------------------------------
    def load_adj_factors(self, stdCode: str = "", feeder: Callable[..., Any] | None = None) -> bool:
        """只读 adj_factor_event；不可表达时抛 eltdx.adj，不静默降级。"""
        if feeder is None or not callable(feeder):
            raise EltdxConfigError(
                "load_adj_factors 需要 feeder(stdCode, dates, factors) 回调",
                detail={"feeder": repr(feeder)},
            )
        security = self._normalize_std_code(stdCode) if stdCode else ""
        events = self._read_events(security or None)
        grouped: dict[str, list[AdjustmentFactor]] = {}
        for row in events:
            grouped.setdefault(str(row["security"]), []).append(AdjustmentFactor.from_record(row))
        if not grouped:
            legacy = self._legacy_rows()
            raise EltdxAdjustmentError(
                "没有可用的复权事件，WT 乘法因子通道拒绝静默降级",
                detail={
                    "reason": "legacy_single_factor" if legacy else "no_events",
                    "security": security or None,
                    "legacy_rows": legacy,
                },
            )
        series: list[tuple[str, list[int], list[float]]] = []
        for name in sorted(grouped):
            try:
                dates, factors = wt_multiplicative_series(grouped[name], security=name)
            except EltdxAdjustmentError:
                raise
            series.append((name, dates, factors))
        for name, dates, factors in series:
            feeder(name, dates, factors)
        return True

    # ------------------------------------------------------------------
    # 精确仿射复权通道
    # ------------------------------------------------------------------
    def load_final_his_bars(
        self,
        stdCode: str,
        period: str,
        feeder: Callable[..., Any] | None = None,
    ) -> bool:
        """读未复权 DSB 并按 mode 精确复权；只改 OHLC，不回写 DSB。"""
        if feeder is None or not callable(feeder):
            raise EltdxConfigError(
                "load_final_his_bars 需要 feeder(bars: POINTER(WTSBarStruct), count) 回调",
                detail={"feeder": repr(feeder)},
            )
        security = self._normalize_std_code(stdCode)
        wt_period = self._normalize_period(period)
        path = self._dsb_path(security, wt_period)
        if not os.path.isfile(path):
            return False
        bars = self._read_dsb_bars(path)
        if not bars:
            return False
        if self._adjust_mode == "none":
            self._feed(bars, feeder)
            return True
        if wt_period != "d":
            raise EltdxAdjustmentError(
                "分钟线 DSB 的 date 是 19900101 基准，无法定位真实交易日，"
                "不能用按事件日期选行的仿射系数；请用日线或 mode=none",
                detail={
                    "reason": "missing_bar_date",
                    "security": security,
                    "period": period,
                    "mode": self._adjust_mode,
                },
            )
        factors = self._security_factors(security)
        adjusted: list[dict[str, Any]] = []
        for bar in bars:
            trade_date = int(bar["date"])
            if trade_date == MINUTE_BAR_BASE_DATE:
                raise EltdxAdjustmentError(
                    "K 线 date 是分钟基准日，缺少真实交易日",
                    detail={"reason": "missing_bar_date", "security": security, "period": period},
                )
            adjusted.append(
                adjusted_bar_fields(bar, factors, mode=self._adjust_mode, trade_date=trade_date)
            )
        self._feed(adjusted, feeder)
        return True

    # ------------------------------------------------------------------
    # 因子读取
    # ------------------------------------------------------------------
    def _read_events(self, security: str | None) -> list[dict[str, Any]]:
        if not os.path.isfile(self._db_path):
            raise EltdxAdjustmentError(
                "没有本地复权事件库，拒绝静默返回未复权数据",
                detail={"reason": "no_database", "db_path": self._db_path},
            )
        conn = sqlite_connect(self._db_path, readonly=True)
        try:
            if not self._event_table_present(conn):
                # v1 老库根本没有 adj_factor_event：必须走 eltdx.adj/legacy_single_factor，
                # 不能把“缺表”当成存储错误抛出去（那样 legacy 分支永远不可达）。
                legacy = legacy_adj_factor_rows(conn)
                raise EltdxAdjustmentError(
                    "v1 老库只有单因子表 adj_factor，无法表达 offset；请从上游重新采集四元组",
                    detail={
                        "reason": "legacy_single_factor" if legacy else "no_events",
                        "security": security,
                        "legacy_rows": legacy,
                        "table": ADJ_FACTOR_EVENT_TABLE,
                        "schema": "v1",
                    },
                )
            try:
                return read_adj_factor_events(conn, security)
            except EltdxConfigError as exc:
                if exc.code != "eltdx.storage":
                    raise
                legacy = legacy_adj_factor_rows(conn)
                raise EltdxAdjustmentError(
                    "复权事件表不可用，拒绝静默降级",
                    detail={
                        "reason": "legacy_single_factor" if legacy else "no_events",
                        "security": security,
                        "legacy_rows": legacy,
                        "cause": exc.as_dict(),
                    },
                ) from None
        finally:
            conn.close()

    @staticmethod
    def _event_table_present(conn: Any) -> bool:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (ADJ_FACTOR_EVENT_TABLE,),
        ).fetchone()
        return row is not None

    def _legacy_rows(self) -> int:
        if not os.path.isfile(self._db_path):
            return 0
        conn = sqlite_connect(self._db_path, readonly=True)
        try:
            return legacy_adj_factor_rows(conn)
        finally:
            conn.close()

    def _security_factors(self, security: str) -> list[AdjustmentFactor]:
        rows = self._read_events(security)
        factors = [AdjustmentFactor.from_record(row) for row in rows]
        if not factors:
            legacy = self._legacy_rows()
            raise EltdxAdjustmentError(
                "该证券没有复权事件，无法做精确复权",
                detail={
                    "reason": "legacy_single_factor" if legacy else "no_events",
                    "security": security,
                    "legacy_rows": legacy,
                },
            )
        return factors

    # ------------------------------------------------------------------
    # DSB 读取与 feeder
    # ------------------------------------------------------------------
    def _dsb_path(self, security: str, wt_period: str) -> str:
        from wtpy.apps.EltdxHistory import dsb_path_for, resolve_dsb_root

        root = self._dsb_root or resolve_dsb_root(None)
        return dsb_path_for(root, wt_period, security)

    def _read_dsb_bars(self, path: str) -> list[dict[str, Any]]:
        if self._bar_reader is not None:
            return list(self._bar_reader(path))
        from wtpy.apps.EltdxHistory import WtDataHelperStore

        store = WtDataHelperStore(self._helper)
        return store.read(path)

    def _feed(self, bars: list[dict[str, Any]], feeder: Callable[..., Any]) -> None:
        names = tuple(NpTypeBar.names)
        array = np.zeros(len(bars), dtype=NpTypeBar)
        for index, bar in enumerate(bars):
            for position, field in enumerate(BAR_FIELDS):
                array[names[position]][index] = bar[field]
        pointer = array.ctypes.data_as(ctypes.POINTER(WTSBarStruct))
        feeder(pointer, len(bars))

    # ------------------------------------------------------------------
    # 规范化
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_mode(value: Any) -> str:
        if not isinstance(value, str) or value.strip().lower() not in ADJUST_MODES:
            raise EltdxConfigError(
                "adjust_mode 必须是 none/qfq/hfq",
                detail={"adjust_mode": value, "supported": list(ADJUST_MODES)},
            )
        return value.strip().lower()

    @staticmethod
    def _normalize_period(value: Any) -> str:
        if not isinstance(value, str):
            raise EltdxCodeError("周期必须是字符串", detail={"period": value})
        key = _PERIOD_KEYS.get(value.strip().lower())
        if key is None:
            raise EltdxConfigError(
                "周期必须是 m1/m5/d1（或 1m/5m/day）",
                detail={"period": value, "supported": sorted(_PERIOD_KEYS)},
            )
        return key

    @staticmethod
    def _normalize_std_code(stdCode: Any) -> str:
        if not isinstance(stdCode, str):
            raise EltdxCodeError(
                "stdCode 必须是带市场的代码字符串",
                detail={"stdCode": stdCode},
            )
        text = stdCode.strip()
        if not text:
            raise EltdxCodeError("stdCode 不得为空", detail={"stdCode": stdCode})
        market, code = split_full_code(text)
        return to_wt_full_code(market, code, allow_bj=False)
