"""生产用 F10 采集器：真实数据源 -> 业务映射 -> T04 SQLite 写入。

职责边界：

* 只做编排：按证券拉取上游接口、交给 mapping 转换、再交给 F10Store 幂等写入；
* 每个数据集独立失败：某只证券的某个接口报错会记到 ingestion_state 与报告里，
  其余数据集继续（可用 stop_on_error 改成整体中断）；
* 附件默认不下载；只有显式 AttachmentPolicy(enabled=True, allowed_hosts=...) 时
  才按 downloads.py 的 host/大小/超时策略抓取并按 SHA-256 落盘；
* 除权复权系数（scale+offset 仿射四元组）只采集并返回内存记录，**不写**
  adj_factor 表：WT 单因子 schema 表达不了 offset，等 T01 冻结仿射契约。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping

from wtpy.apps.EltdxCommon import EltdxConfigError, EltdxError

from .downloads import AttachmentPolicy, save_remote_attachment
from .fields import FINANCIAL_REPORT_TYPES, PROFILE_SECTION_LISTING
from .mapping import (
    affine_factor_records,
    announcement_records,
    dividend_records,
    financial_records,
    profile_record,
    theme_records,
)
from .models import ADJ_EVENT_DATASET, normalize_security
from .source import F10Source, detect_source_version

__all__ = [
    "COLLECT_SCHEMA",
    "COLLECTABLE_DATASETS",
    "CollectConfig",
    "F10Collector",
    "PENDING_ADJUSTMENT_FACTORS",
]

COLLECT_SCHEMA = "eltdx.f10.collect.v1"

#: 真实采集覆盖的数据集：五个冻结 F10 数据集 + schema v2 的复权事件四元组。
COLLECTABLE_DATASETS = ("profile", "financial", "theme", "announcement", "dividend", ADJ_EVENT_DATASET)

PENDING_ADJUSTMENT_FACTORS = (
    "复权事件已写入 adj_factor_event（前/后复权 scale+offset 四元组），不再写",
    "v1 单因子表 adj_factor；WT load_adj_factors 只在全部 hfq_offset=0 时可用，",
    "含非零 offset 的证券必须走 load_final_his_bars 精确复权。",
)


@dataclass(frozen=True)
class CollectConfig:
    """一次采集的策略；默认覆盖五个数据集、三种财务报表。"""

    datasets: tuple[str, ...] = COLLECTABLE_DATASETS
    report_types: tuple[str, ...] = FINANCIAL_REPORT_TYPES
    attachment_policy: AttachmentPolicy = AttachmentPolicy()
    attachment_max_per_security: int = 20
    source_version: str | None = None
    stop_on_error: bool = False
    anchor_date: Any = None
    start_date: Any = None

    def __post_init__(self) -> None:
        unknown = [name for name in self.datasets if name not in COLLECTABLE_DATASETS]
        if unknown:
            raise EltdxConfigError(
                "采集数据集未知",
                detail={"unknown": unknown, "supported": list(COLLECTABLE_DATASETS)},
            )
        bad_types = [name for name in self.report_types if name not in FINANCIAL_REPORT_TYPES]
        if bad_types:
            raise EltdxConfigError(
                "财务报表类型未知",
                detail={"unknown": bad_types, "supported": list(FINANCIAL_REPORT_TYPES)},
            )
        if not self.datasets:
            raise EltdxConfigError("至少要采集一个数据集", detail={"datasets": list(self.datasets)})
        if self.attachment_policy.enabled and not self.attachment_policy.allowed_hosts:
            raise EltdxConfigError(
                "启用附件下载必须同时给出 host 白名单",
                detail={"allowed_hosts": list(self.attachment_policy.allowed_hosts)},
            )
        if isinstance(self.attachment_max_per_security, bool) or self.attachment_max_per_security < 0:
            raise EltdxConfigError(
                "每只证券的附件上限必须是非负整数",
                detail={"attachment_max_per_security": self.attachment_max_per_security},
            )


class F10Collector:
    """把 F10Source 采到的真实数据写入 F10Store。"""

    def __init__(
        self,
        source: F10Source,
        store: Any,
        *,
        config: CollectConfig | None = None,
        clock: Callable[[], float] | None = None,
        attachment_fetcher: Any = None,
    ) -> None:
        if source is None:
            raise EltdxConfigError("采集器需要数据源", detail={"source": None})
        if store is None:
            raise EltdxConfigError("采集器需要 F10Store", detail={"store": None})
        self._source = source
        self._store = store
        self._config = config or CollectConfig()
        self._clock = clock or time.time
        self._attachment_fetcher = attachment_fetcher
        self._version = (
            self._config.source_version
            or getattr(source, "source_version", None)
            or detect_source_version()
        )

    @property
    def config(self) -> CollectConfig:
        return self._config

    @property
    def source_version(self) -> str:
        return str(self._version)

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------
    def collect(self, securities: Iterable[str]) -> dict[str, Any]:
        """按证券采集全部配置的数据集，返回可直接写进 CLI 报告的结果。"""
        normalized: list[str] = []
        errors: list[dict[str, Any]] = []
        for item in securities or ():
            try:
                security = normalize_security(item)
            except EltdxError as exc:
                errors.append(self._error(None, item, exc))
                continue
            if security not in normalized:
                normalized.append(security)
        if not normalized:
            raise EltdxConfigError(
                "没有可采集的证券代码",
                detail={"errors": errors},
            )
        started = int(self._clock())
        reports: list[dict[str, Any]] = []
        warnings: list[str] = []
        attachments = {"requested": 0, "saved": 0, "failed": 0}
        per_dataset: dict[str, dict[str, int]] = {
            dataset: {"added": 0, "updated": 0, "duplicate": 0, "metadata": 0, "failed": 0, "missing": 0}
            for dataset in self._config.datasets
        }
        for security in normalized:
            collected = self._collect_security(security, warnings, attachments)
            reports.extend(collected["reports"])
            errors.extend(collected["errors"])
            for dataset, counts in collected["counts"].items():
                bucket = per_dataset.setdefault(
                    dataset,
                    {"added": 0, "updated": 0, "duplicate": 0, "metadata": 0, "failed": 0, "missing": 0},
                )
                for key, value in counts.items():
                    bucket[key] = bucket.get(key, 0) + int(value)
            if self._config.stop_on_error and collected["errors"]:
                break
        totals = {
            key: sum(bucket.get(key, 0) for bucket in per_dataset.values())
            for key in ("added", "updated", "duplicate", "metadata", "failed", "missing")
        }
        finished = int(self._clock())
        return {
            "schema": COLLECT_SCHEMA,
            "ok": not errors,
            "source_version": str(self._version),
            "datasets": list(self._config.datasets),
            "report_types": list(self._config.report_types),
            "securities": normalized,
            "counts": totals,
            "per_dataset": per_dataset,
            "reports": reports,
            "errors": errors,
            "warnings": warnings,
            "attachments": attachments,
            "pending": {"adjustment_factors": " ".join(PENDING_ADJUSTMENT_FACTORS)},
            "started_ts": started,
            "finished_ts": finished,
        }

    def _collect_security(
        self,
        security: str,
        warnings: list[str],
        attachments: dict[str, int],
    ) -> dict[str, Any]:
        reports: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        counts: dict[str, dict[str, int]] = {}
        for dataset in self._config.datasets:
            try:
                produced, attachment_meta = self._collect_dataset(security, dataset, warnings)
            except EltdxError as exc:
                errors.append(self._error(dataset, security, exc))
                self._mark_failure(dataset, security, exc)
                if self._config.stop_on_error:
                    raise
                continue
            except OSError as exc:
                wrapped = EltdxError("采集 IO 失败", code="eltdx.storage", detail={"error": str(exc)})
                errors.append(self._error(dataset, security, wrapped))
                self._mark_failure(dataset, security, wrapped)
                if self._config.stop_on_error:
                    raise
                continue
            reports.extend(produced)
            for report in produced:
                bucket = counts.setdefault(report["dataset"], {})
                for key, value in report["counts"].items():
                    bucket[key] = bucket.get(key, 0) + int(value)
            if attachment_meta:
                attachments["requested"] += attachment_meta["requested"]
                attachments["saved"] += attachment_meta["saved"]
                attachments["failed"] += attachment_meta["failed"]
        return {"reports": reports, "errors": errors, "counts": counts}

    def _collect_dataset(
        self,
        security: str,
        dataset: str,
        warnings: list[str],
    ) -> tuple[list[dict[str, Any]], dict[str, int] | None]:
        if dataset == "profile":
            stock_info = self._source.stock_info(security)
            listing = self._source.company_profile(security, section=PROFILE_SECTION_LISTING)
            record = profile_record(security, stock_info=stock_info, listing=listing)
            return [self._ingest("profile", [record])], None
        if dataset == "financial":
            produced = []
            for report_type in self._config.report_types:
                response = self._source.finance_report(security, report_type=report_type)
                records = financial_records(security, response, report_type=report_type)
                cases = [record.get("report_date") for record in records]
                if len(cases) != len(set(cases)):
                    # 上游同一报表内报告期重复时直接失败，避免唯一键静默覆盖。
                    raise EltdxError(
                        "财务报表出现重复报告期",
                        code="eltdx.record",
                        detail={"security": security, "report_type": report_type},
                    )
                produced.append(self._ingest("financial", records))
            return produced, None
        if dataset == "theme":
            response = self._source.hot_topics(security)
            return [self._ingest("theme", theme_records(security, response))], None
        if dataset == "announcement":
            response = self._source.announcements(security)
            records = announcement_records(security, response)
            produced = [self._ingest("announcement", records)]
            attachment_meta = self._collect_attachments(security, records, warnings)
            return produced, attachment_meta
        if dataset == "dividend":
            block = self._source.capital_changes(security)
            return [self._ingest("dividend", dividend_records(security, block))], None
        if dataset == ADJ_EVENT_DATASET:
            response = self._source.adjustment_factors(
                security,
                anchor_date=self._config.anchor_date,
                start_date=self._config.start_date,
            )
            records = affine_factor_records(
                security,
                response,
                anchor_date=self._config.anchor_date,
                start_date=self._config.start_date,
            )
            report = self._store.ingest_adj_factor_events(
                records,
                source_version=str(self._version),
                anchor_date=self._config.anchor_date,
                start_date=self._config.start_date,
            )
            return [report], None
        raise EltdxConfigError("数据集没有采集分支", detail={"dataset": dataset})

    def _ingest(self, dataset: str, records: list[dict[str, Any]]) -> dict[str, Any]:
        return self._store.ingest(dataset, records, source_version=str(self._version))

    def _collect_attachments(
        self,
        security: str,
        records: list[Mapping[str, Any]],
        warnings: list[str],
    ) -> dict[str, int] | None:
        policy = self._config.attachment_policy
        if not policy.enabled:
            return None
        limit = self._config.attachment_max_per_security
        metas: list[dict[str, Any]] = []
        stats = {"requested": 0, "saved": 0, "failed": 0}
        seen: set[str] = set()
        for record in records:
            url = record.get("url")
            if not isinstance(url, str) or not url.strip() or url in seen:
                continue
            if limit and stats["requested"] >= limit:
                warnings.append(
                    "%s 的附件下载达到每只证券上限 %d，剩余公告未抓取" % (security, limit)
                )
                break
            seen.add(url)
            stats["requested"] += 1
            try:
                meta = save_remote_attachment(
                    self._store.storage,
                    url,
                    policy,
                    security=security,
                    fetcher=self._attachment_fetcher,
                )
            except EltdxError as exc:
                stats["failed"] += 1
                warnings.append(
                    "%s 附件下载失败：%s（%s）" % (security, exc.code, str(exc))
                )
                continue
            metas.append(meta)
            stats["saved"] += 1
        if metas:
            self._store.register_attachments(metas)
        return stats

    # ------------------------------------------------------------------
    # 仿射复权系数（只采集，不落库）
    # ------------------------------------------------------------------
    def collect_affine_factors(self, securities: Iterable[str], *, start_date: Any = None) -> dict[str, Any]:
        """采集前/后复权仿射四元组；返回内存记录，等待 T01 契约后再落库。"""
        records: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        for item in securities or ():
            try:
                security = normalize_security(item)
                response = self._source.adjustment_factors(security, start_date=start_date)
                records.extend(
                    affine_factor_records(
                        security,
                        response,
                        start_date=start_date,
                        anchor_date=self._config.anchor_date,
                    )
                )
            except EltdxError as exc:
                errors.append(self._error("adjustment_factors", item, exc))
        return {
            "schema": COLLECT_SCHEMA,
            "ok": not errors,
            "source_version": str(self._version),
            "count": len(records),
            "records": records,
            "errors": errors,
            "pending": " ".join(PENDING_ADJUSTMENT_FACTORS),
        }

    # ------------------------------------------------------------------
    # 辅助
    # ------------------------------------------------------------------
    def _error(self, dataset: str | None, security: Any, exc: EltdxError) -> dict[str, Any]:
        return {
            "dataset": dataset,
            "security": str(security),
            "code": getattr(exc, "code", "eltdx.error"),
            "message": str(exc),
            "detail": dict(getattr(exc, "detail", {}) or {}),
        }

    def _mark_failure(self, dataset: str, security: str, exc: EltdxError) -> None:
        try:
            self._store.mark_failure(dataset, security, getattr(exc, "code", "eltdx.error"))
        except Exception:
            # 状态写入失败不能覆盖真正的采集异常，报告里已经有 errors。
            pass
