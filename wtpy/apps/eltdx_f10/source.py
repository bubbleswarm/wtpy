"""生产用 F10 数据源：适配 eltdx 3.3.7 的 Client / F10Client / TdxClient。

真实接口（上游固定版本文档 + T10 真实探针证据）：

* eltdx.Client(timeout=...) / TdxClient：.f10 上有 stock_info / company_profile /
  finance_report / hot_topics / announcements，.corporate 上有 capital_changes /
  adjustment_factors；
* eltdx.F10Client：只含 .f10 那一组方法，没有 corporate；
* 所有方法都接受六位代码或带市场前缀代码，返回 F10Response / 企业行动模型。

本模块负责：import 兜底（未安装 eltdx 时抛 eltdx.dependency）、方法解析、代码
转换、来源版本探测。它不做任何网络重试或数据解释，映射见 mapping.py。
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from wtpy.apps.EltdxCommon import (
    ELTDX_REQUIREMENT,
    EltdxConfigError,
    EltdxDependencyError,
    split_full_code,
    to_eltdx_full_code,
)

from .fields import FINANCIAL_REPORT_TYPES, PROFILE_SECTION_LISTING

__all__ = [
    "F10Source",
    "TdxF10Source",
    "detect_source_version",
    "open_source",
    "wire_code",
]

#: 上游未安装时报告里使用的来源版本（T01 冻结 pin）。
SOURCE_VERSION_FALLBACK = ELTDX_REQUIREMENT


@runtime_checkable
class F10Source(Protocol):
    """collector 依赖的最小数据源协议；仅用于类型检查，运行时可鸭子类型。"""

    source_version: str

    def stock_info(self, code: str) -> Any: ...

    def company_profile(self, code: str, section: str = PROFILE_SECTION_LISTING) -> Any: ...

    def finance_report(self, code: str, report_type: str = "zcfzb") -> Any: ...

    def hot_topics(self, code: str) -> Any: ...

    def announcements(self, code: str) -> Any: ...

    def capital_changes(self, code: str) -> Any: ...

    def adjustment_factors(self, code: str, **kwargs: Any) -> Any: ...

    def close(self) -> None: ...


def wire_code(security: str) -> str:
    """WT 完整代码 -> eltdx 侧完整代码（SSE.600000 -> sh600000）。"""
    market, code = split_full_code(security)
    return to_eltdx_full_code(market, code)


def detect_source_version(module: Any = None) -> str:
    """从已安装的 eltdx 包 metadata 读取来源版本，读不到时退回 T01 冻结 pin。"""
    candidate = getattr(module, "__version__", None) if module is not None else None
    if not isinstance(candidate, str) or not candidate.strip():
        try:
            from importlib.metadata import version as _package_version

            candidate = _package_version("eltdx")
        except Exception:
            candidate = None
    if isinstance(candidate, str) and candidate.strip():
        return candidate.strip()
    return SOURCE_VERSION_FALLBACK


def open_source(
    *,
    timeout_sec: float = 8.0,
    version: str | None = None,
) -> "TdxF10Source":
    """构造真实数据源；未安装 eltdx 时抛 eltdx.dependency（不静默降级）。"""
    try:
        import eltdx
    except Exception as exc:
        raise EltdxDependencyError(
            "未安装 eltdx，无法执行真实 F10 采集；请安装固定版本或使用 --input 离线入口",
            detail={
                "requirement": ELTDX_REQUIREMENT,
                "error": type(exc).__name__,
                "message": str(exc),
            },
        ) from None
    client_factory = getattr(eltdx, "Client", None)
    if not callable(client_factory):
        client_factory = getattr(eltdx, "F10Client", None)
    if not callable(client_factory):
        raise EltdxDependencyError(
            "eltdx 没有可用的 Client/F10Client",
            detail={"module": getattr(eltdx, "__name__", "eltdx")},
        )
    try:
        client = client_factory(timeout=float(timeout_sec))
    except TypeError:
        client = client_factory()
    return TdxF10Source(
        client,
        version=version or detect_source_version(eltdx),
        owned=True,
    )


class TdxF10Source:
    """封装 eltdx 客户端；方法名与上游一致，方便 T06 直接核对。"""

    def __init__(
        self,
        client: Any,
        *,
        version: str | None = None,
        owned: bool = False,
    ) -> None:
        if client is None:
            raise EltdxConfigError("数据源需要一个 eltdx 客户端实例", detail={"client": None})
        self._client = client
        self._owned = bool(owned)
        self.source_version = version or detect_source_version()

    @property
    def client(self) -> Any:
        return self._client

    # -- 方法解析 ----------------------------------------------------
    def _resolve(self, group: str, name: str) -> Any:
        container = getattr(self._client, group, None)
        if container is not None:
            method = getattr(container, name, None)
            if callable(method):
                return method
        method = getattr(self._client, name, None)
        if callable(method):
            return method
        raise EltdxConfigError(
            "当前 eltdx 客户端不支持所需方法",
            detail={
                "method": "%s.%s" % (group, name),
                "client": type(self._client).__name__,
            },
        )

    # -- F10 接口 ----------------------------------------------------
    def stock_info(self, code: str) -> Any:
        return self._resolve("f10", "stock_info")(wire_code(code))

    def company_profile(self, code: str, section: str = PROFILE_SECTION_LISTING) -> Any:
        return self._resolve("f10", "company_profile")(wire_code(code), section=section)

    def finance_report(self, code: str, report_type: str = "zcfzb") -> Any:
        if report_type not in FINANCIAL_REPORT_TYPES:
            raise EltdxConfigError(
                "财务报表类型必须是 zcfzb/lyb/xjllb",
                detail={"report_type": report_type, "supported": list(FINANCIAL_REPORT_TYPES)},
            )
        return self._resolve("f10", "finance_report")(wire_code(code), report_type=report_type)

    def hot_topics(self, code: str) -> Any:
        return self._resolve("f10", "hot_topics")(wire_code(code))

    def announcements(self, code: str) -> Any:
        return self._resolve("f10", "announcements")(wire_code(code))

    # -- 企业行动接口 ------------------------------------------------
    def capital_changes(self, code: str) -> Any:
        return self._resolve("corporate", "capital_changes")(wire_code(code))

    def adjustment_factors(self, code: str, **kwargs: Any) -> Any:
        return self._resolve("corporate", "adjustment_factors")(wire_code(code), **kwargs)

    def close(self) -> None:
        if not self._owned:
            return
        closer = getattr(self._client, "close", None)
        if callable(closer):
            closer()

    def __enter__(self) -> "TdxF10Source":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()
