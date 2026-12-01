"""F10 记录的规范化、业务主键与内容哈希（T04）。

本模块只做「上游记录 -> SQLite 行」的纯转换，不打开数据库、不写文件。所有公共
规则复用 T01 冻结契约（wtpy.apps.EltdxCommon / wtpy.apps.EltdxConfig）：

* 证券代码：split_full_code + to_wt_full_code(allow_bj=False)；裸六位代码与未验收
  市场直接拒绝，不做任何市场推断；
* 业务日期：normalize_trade_date（YYYYMMDD 且必须真实存在）；
* 确定性 JSON 与 SHA-256：canonical_json / sha256_hex；
* 表名、业务主键、常用列：EltdxConfig 冻结的 schema，不另立一套定义。

content_hash 定义为 SHA-256(canonical_json(payload))；raw JSON 文件按同一哈希寻址
（EltdxStorage.raw_json_path），所以数据库行与原始文件可以离线互检。

record_id 是业务主键的稳定派生值：

* 财务/权息/题材：业务主键元组的 SHA-256（64 位小写十六进制）；
* 公告：优先使用上游 announcement_id，缺失时按
  (security, announce_date, title, url) 派生；
* 公司资料：主键就是 security。

业务主键本身由 schema 的 UNIQUE 约束强制，本模块只负责生成与之一致的主键值，
保证同一记录重复导入命中同一行。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Mapping

from wtpy.apps.EltdxCommon import (
    ELTDX_REQUIREMENT,
    AdjustmentFactor,
    EltdxConfigError,
    EltdxRecordError,
    canonical_json,
    normalize_trade_date,
    sha256_hex,
    split_full_code,
    to_wt_full_code,
)
from wtpy.apps.EltdxConfig import ADJ_FACTOR_EVENT_DATASET

__all__ = [
    "ADJ_FACTOR_DATASET",
    "ADJ_EVENT_DATASET",
    "AdjEventRecord",
    "adj_event_payload",
    "build_adj_factor_event",
    "DATASET_SPECS",
    "AdjFactorRecord",
    "DatasetSpec",
    "F10Record",
    "build_adj_factor",
    "build_record",
    "dataset_spec",
    "normalize_security",
    "record_id_for",
    "resolve_timestamp",
]


@dataclass(frozen=True)
class DatasetSpec:
    """一个 F10 数据集在冻结 schema 中的位置。

    key_columns 与建表语句的 UNIQUE 约束逐项一致；common_columns 是常用结构化列
    （其余内容都留在 payload_json 里）。
    """

    dataset: str
    table: str
    id_column: str
    key_columns: tuple[str, ...]
    common_columns: tuple[str, ...]


DATASET_SPECS: dict[str, DatasetSpec] = {
    "profile": DatasetSpec(
        dataset="profile",
        table="f10_profile",
        id_column="security",
        key_columns=("security",),
        common_columns=("market", "code", "name"),
    ),
    "financial": DatasetSpec(
        dataset="financial",
        table="f10_financial",
        id_column="financial_id",
        key_columns=("security", "report_date", "report_type"),
        common_columns=("report_date", "report_type"),
    ),
    "dividend": DatasetSpec(
        dataset="dividend",
        table="f10_dividend",
        id_column="dividend_id",
        key_columns=("security", "ex_date", "plan_key"),
        common_columns=("ex_date", "plan_key"),
    ),
    "theme": DatasetSpec(
        dataset="theme",
        table="f10_theme",
        id_column="theme_id",
        key_columns=("security", "theme_code"),
        common_columns=("theme_code", "theme_name"),
    ),
    "announcement": DatasetSpec(
        dataset="announcement",
        table="f10_announcement",
        id_column="announcement_id",
        key_columns=("security", "announcement_id"),
        common_columns=("announce_date", "title", "url"),
    ),
}

#: 除权因子的数据集名（不在冻结的 F10_DATASETS 里，但属于 T04 的写入范围）。
ADJ_FACTOR_DATASET = "adj_factor"

#: schema v2 的复权事件数据集（前/后复权 scale+offset 四元组）。
ADJ_EVENT_DATASET = ADJ_FACTOR_EVENT_DATASET


@dataclass(frozen=True)
class AdjEventRecord:
    """一条复权事件行：四元组 + 采集来源 + 内容哈希 + 原始 payload。"""

    security: str
    event_date: int
    event_time: int
    qfq_scale: float
    qfq_offset: float
    hfq_scale: float
    hfq_offset: float
    content_hash: str
    source_version: str
    fetched_ts: int
    payload: dict[str, Any]


def _optional_date(value: Any, *, field: str, security: str) -> int | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        return int(normalize_trade_date(value))
    except Exception:
        raise EltdxRecordError(
            "复权事件的采集日期无法解析",
            detail={"security": security, "field": field, "value": value},
        ) from None


#: 复权事件锚点的固定优先级规则（写进 raw JSON，便于离线审计）。
ADJUSTMENT_ANCHOR_RULE = (
    "explicit CLI --anchor-date/--start-date > 上游 AdjustmentFactorResponse 自带的 "
    "anchor_date/start_date > null（上游未返回，不编造日期）"
)

_SOURCE_VALUES = ("explicit", "upstream", "none")


def _anchor_source(value: int | None, source: Any) -> str:
    if value is None:
        return "none"
    if isinstance(source, str) and source in _SOURCE_VALUES:
        return source
    return "explicit"


def adj_event_payload(
    security: str,
    factor: AdjustmentFactor,
    *,
    anchor_date: Any = None,
    start_date: Any = None,
    anchor_source: Any = None,
    start_source: Any = None,
) -> dict[str, Any]:
    """复权事件的 raw JSON：四元组 + 锚点值/来源（缺失记 null，不编造）。"""
    payload: dict[str, Any] = {"security": security}
    payload.update(factor.as_dict())
    anchor = _optional_date(anchor_date, field="anchor_date", security=security)
    start = _optional_date(start_date, field="start_date", security=security)
    payload["anchor_date"] = anchor
    payload["start_date"] = start
    payload["anchor_source"] = _anchor_source(anchor, anchor_source)
    payload["start_source"] = _anchor_source(start, start_source)
    payload["anchor_rule"] = ADJUSTMENT_ANCHOR_RULE
    return payload


def build_adj_factor_event(
    raw: Any,
    *,
    source_version: str | None = None,
    fetched_ts: int | None = None,
    anchor_date: Any = None,
    start_date: Any = None,
) -> AdjEventRecord:
    """把一条上游复权事件规范化为 adj_factor_event 行。"""
    record = _record_mapping(raw, ADJ_EVENT_DATASET)
    security = normalize_security(record.get("security"))
    # 四元组齐全性/有限性由 T01 的 AdjustmentFactor 冻结校验（缺 offset 直接 eltdx.adj）。
    factor = AdjustmentFactor.from_record(record)
    timestamp = resolve_timestamp(
        fetched_ts if fetched_ts is not None else record.get("fetched_ts"),
        field="fetched_ts",
    )
    upstream_anchor = record.get("anchor_date") if "anchor_date" in record else anchor_date
    upstream_start = record.get("start_date") if "start_date" in record else start_date
    payload = adj_event_payload(
        security,
        factor,
        anchor_date=upstream_anchor,
        start_date=upstream_start,
        anchor_source=record.get(
            "anchor_source", "explicit" if anchor_date is not None else None
        ),
        start_source=record.get("start_source", "explicit" if start_date is not None else None),
    )
    version = _source_version(record, source_version, dataset=ADJ_EVENT_DATASET)
    return AdjEventRecord(
        security=security,
        event_date=factor.event_date,
        event_time=factor.event_time,
        qfq_scale=factor.qfq_scale,
        qfq_offset=factor.qfq_offset,
        hfq_scale=factor.hfq_scale,
        hfq_offset=factor.hfq_offset,
        content_hash=sha256_hex(canonical_json(payload)),
        source_version=version,
        fetched_ts=timestamp,
        payload=payload,
    )

#: 公告派生主键使用的标签，避免与其它数据集哈希混淆。
_ID_TAGS = {
    "financial": "f10_financial",
    "dividend": "f10_dividend",
    "theme": "f10_theme",
    "announcement": "f10_announcement",
}


@dataclass(frozen=True)
class F10Record:
    """一条已规范化、可直接写入冻结 schema 的 F10 记录。"""

    dataset: str
    table: str
    security: str
    record_id: str
    business_key: tuple[Any, ...]
    columns: Mapping[str, Any]
    payload: Mapping[str, Any]
    payload_json: str
    content_hash: str
    source_version: str
    fetched_ts: int


@dataclass(frozen=True)
class AdjFactorRecord:
    """一条除权因子记录，主键 (security, trade_date)。"""

    security: str
    trade_date: int
    factor: float
    source_version: str


def dataset_spec(dataset: str) -> DatasetSpec:
    """返回数据集定义；未知数据集属于配置错误。"""
    name = dataset.strip().lower() if isinstance(dataset, str) else ""
    spec = DATASET_SPECS.get(name)
    if spec is None:
        raise EltdxConfigError(
            "未知 F10 数据集 %r，只能是 %s" % (dataset, sorted(DATASET_SPECS)),
            detail={"dataset": dataset, "supported": sorted(DATASET_SPECS)},
        )
    return spec


def normalize_security(value: Any) -> str:
    """把带市场写法的代码归一为 WT 全码（如 SSE.600000）。

    裸六位代码与北交所直接拒绝——这正是 T01 冻结的代码契约，本模块不复制映射。
    """
    market, code = split_full_code(value)
    return to_wt_full_code(market, code, allow_bj=False)


def record_id_for(dataset: str, business_key: tuple[Any, ...]) -> str:
    """按业务主键派生稳定的 record_id（不含时间戳，重复导入必然相同）。"""
    spec = dataset_spec(dataset)
    if spec.id_column == "security":
        if not business_key:
            raise EltdxRecordError("公司资料业务主键为空", detail={"dataset": dataset})
        return str(business_key[0])
    tag = _ID_TAGS.get(spec.dataset, spec.table)
    payload = [tag] + [_id_component(value) for value in business_key]
    return sha256_hex(canonical_json(payload))


def _id_component(value: Any) -> Any:
    if isinstance(value, bool) or value is None:
        return "" if value is None else str(value)
    if isinstance(value, (int, float)):
        return value
    return str(value)


def resolve_timestamp(value: Any, *, field: str = "timestamp", default: int | None = None) -> int:
    """把时间戳规范成非负整数秒；不使用本机时间冒充行情时间。"""
    if value is None:
        if default is not None:
            return default
        return int(time.time())
    if isinstance(value, bool):
        raise EltdxRecordError("%s 必须是非负整数秒" % (field,), detail={field: value})
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        if not value.is_integer():
            raise EltdxRecordError("%s 必须是非负整数秒" % (field,), detail={field: value})
        number = int(value)
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if not text.isdigit():
            raise EltdxRecordError("%s 必须是非负整数秒" % (field,), detail={field: value})
        number = int(text)
    else:
        raise EltdxRecordError("%s 必须是非负整数秒" % (field,), detail={field: value})
    if number < 0:
        raise EltdxRecordError("%s 不得为负" % (field,), detail={field: value})
    return number


def _record_mapping(raw: Any, dataset: str) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise EltdxRecordError(
            "F10 记录必须是映射：%r" % (type(raw).__name__,),
            detail={"dataset": dataset},
        )
    return raw


def _optional_text(raw: Mapping[str, Any], key: str, *, dataset: str, default: str | None = None) -> str | None:
    value = raw.get(key, default)
    if value is None:
        return None
    if not isinstance(value, str):
        raise EltdxRecordError(
            "字段 %r 必须是字符串或 null" % (key,),
            detail={"dataset": dataset, "field": key, "value": value},
        )
    text = value.strip()
    return text or None


def _required_key_text(raw: Mapping[str, Any], key: str, *, dataset: str) -> str:
    value = _optional_text(raw, key, dataset=dataset)
    if value is None:
        raise EltdxRecordError(
            "业务主键字段 %r 不得为空" % (key,),
            detail={"dataset": dataset, "field": key},
        )
    return value


def _required_date(raw: Mapping[str, Any], key: str, *, dataset: str) -> int:
    if key not in raw or raw.get(key) is None:
        raise EltdxRecordError(
            "记录缺少业务日期字段 %r" % (key,),
            detail={"dataset": dataset, "field": key},
        )
    return int(normalize_trade_date(raw.get(key)))


def _payload(raw: Mapping[str, Any], *, dataset: str, security: str) -> Mapping[str, Any]:
    payload = raw.get("payload")
    if not isinstance(payload, Mapping):
        raise EltdxRecordError(
            "记录缺少 payload 映射：必须保存上游原始 JSON",
            detail={"dataset": dataset, "security": security},
        )
    return dict(payload)


def _source_version(raw: Mapping[str, Any], override: str | None, *, dataset: str) -> str:
    candidate = raw.get("source_version", override)
    if candidate is None:
        return ELTDX_REQUIREMENT
    if not isinstance(candidate, str) or not candidate.strip():
        raise EltdxRecordError(
            "source_version 必须是非空字符串",
            detail={"dataset": dataset, "source_version": candidate},
        )
    return candidate.strip()


def build_record(
    dataset: str,
    raw: Any,
    *,
    source_version: str | None = None,
    now: int | None = None,
    fetched_ts: int | None = None,
) -> F10Record:
    """把一条上游记录规范化为可写入冻结 schema 的行。"""
    spec = dataset_spec(dataset)
    record = _record_mapping(raw, spec.dataset)
    timestamp = resolve_timestamp(fetched_ts if fetched_ts is not None else now, field="fetched_ts")
    security = normalize_security(record.get("security"))
    payload = _payload(record, dataset=spec.dataset, security=security)
    payload_json = canonical_json(payload)
    content_hash = sha256_hex(payload_json)
    version = _source_version(record, source_version, dataset=spec.dataset)
    columns, business_key = _columns_and_key(spec, record, security)
    if spec.dataset == "announcement":
        record_id = _announcement_id(record, security, business_key)
        business_key = (security, record_id)
    else:
        record_id = record_id_for(spec.dataset, business_key)
    return F10Record(
        dataset=spec.dataset,
        table=spec.table,
        security=security,
        record_id=record_id,
        business_key=business_key,
        columns=columns,
        payload=payload,
        payload_json=payload_json,
        content_hash=content_hash,
        source_version=version,
        fetched_ts=timestamp,
    )


def _columns_and_key(
    spec: DatasetSpec,
    record: Mapping[str, Any],
    security: str,
) -> tuple[dict[str, Any], tuple[Any, ...]]:
    market, code = split_full_code(security)
    if spec.dataset == "profile":
        columns = {
            "market": market,
            "code": code,
            "name": _optional_text(record, "name", dataset=spec.dataset),
        }
        return columns, (security,)
    if spec.dataset == "financial":
        report_date = _required_date(record, "report_date", dataset=spec.dataset)
        report_type = _optional_text(record, "report_type", dataset=spec.dataset) or ""
        columns = {"report_date": report_date, "report_type": report_type}
        return columns, (security, report_date, report_type)
    if spec.dataset == "dividend":
        ex_date = _required_date(record, "ex_date", dataset=spec.dataset)
        plan_key = _optional_text(record, "plan_key", dataset=spec.dataset) or ""
        columns = {"ex_date": ex_date, "plan_key": plan_key}
        return columns, (security, ex_date, plan_key)
    if spec.dataset == "theme":
        theme_code = _required_key_text(record, "theme_code", dataset=spec.dataset)
        theme_name = _optional_text(record, "theme_name", dataset=spec.dataset)
        columns = {"theme_code": theme_code, "theme_name": theme_name}
        return columns, (security, theme_code)
    if spec.dataset == "announcement":
        announce_date = _required_date(record, "announce_date", dataset=spec.dataset)
        title = _optional_text(record, "title", dataset=spec.dataset)
        url = _optional_text(record, "url", dataset=spec.dataset)
        columns = {"announce_date": announce_date, "title": title, "url": url}
        return columns, (security, announce_date, title, url)
    raise EltdxConfigError("数据集没有列定义：%r" % (spec.dataset,), detail={"dataset": spec.dataset})


def _announcement_id(
    record: Mapping[str, Any],
    security: str,
    business_key: tuple[Any, ...],
) -> str:
    upstream = record.get("announcement_id")
    if upstream is not None:
        if not isinstance(upstream, str) or not upstream.strip():
            raise EltdxRecordError(
                "announcement_id 必须是非空字符串或省略",
                detail={"security": security, "announcement_id": upstream},
            )
        return upstream.strip()
    return record_id_for("announcement", (security, business_key[1], business_key[2], business_key[3]))


def build_adj_factor(raw: Any, *, source_version: str | None = None) -> AdjFactorRecord:
    """把一条除权因子记录规范化；主键 (security, trade_date)。"""
    record = _record_mapping(raw, ADJ_FACTOR_DATASET)
    security = normalize_security(record.get("security"))
    trade_date = _required_date(record, "trade_date", dataset=ADJ_FACTOR_DATASET)
    factor = _factor(record.get("factor"), security=security, trade_date=trade_date)
    version = _source_version(record, source_version, dataset=ADJ_FACTOR_DATASET)
    return AdjFactorRecord(security=security, trade_date=trade_date, factor=factor, source_version=version)


def _factor(value: Any, *, security: str, trade_date: int) -> float:
    if isinstance(value, bool) or value is None:
        raise EltdxRecordError(
            "除权因子缺失或非法",
            detail={"security": security, "trade_date": trade_date, "factor": value},
        )
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise EltdxRecordError(
            "除权因子必须是有限正数",
            detail={"security": security, "trade_date": trade_date, "factor": value},
        ) from None
    if number != number or number in (float("inf"), float("-inf")) or number <= 0:
        raise EltdxRecordError(
            "除权因子必须是有限正数",
            detail={"security": security, "trade_date": trade_date, "factor": value},
        )
    return number
