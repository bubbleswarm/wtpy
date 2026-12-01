"""把真实 F10Response / 企业行动模型映射成 T04 五个数据集的记录。

输入是上游 eltdx 3.3.7 的真实形状：

* F10Response：.ok / .error_code / .tables（F10ResultSet: .columns + .rows[dict]）/
  .raw（ResultSets: ColName + Content）；
* CapitalChangeBlock / CapitalChangeRecord：category 1 为除权除息、c1..c4 业务值；
* AdjustmentFactorResponse：items 带 qfq_scale/qfq_offset/hfq_scale/hfq_offset。

本模块不打开数据库、不联网，只做纯转换，因此可以完全离线测试；所有函数遇到
上游错误码、缺列、非法日期都抛 EltdxRecordError，由调用方决定是否整体回滚。
"""

from __future__ import annotations

import datetime as _datetime
from collections import namedtuple
from typing import Any, Iterable, Mapping

from wtpy.apps.EltdxCommon import EltdxRecordError, normalize_trade_date

from .fields import (
    ANNOUNCEMENT_COLUMNS,
    CAPITAL_CHANGE_DIVIDEND_CATEGORY,
    CAPITAL_CHANGE_DIVIDEND_SLOTS,
    FINANCIAL_METADATA_COLUMNS,
    HOT_TOPIC_COLUMNS,
    STOCK_INFO_COLUMNS,
    upstream_field_labels,
)

__all__ = [
    "F10Table",
    "response_tables",
    "require_ok",
    "profile_record",
    "financial_records",
    "theme_records",
    "announcement_records",
    "dividend_records",
    "affine_factor_records",
]

#: 一张结果集：columns 保留上游顺序，rows 是 dict 列表（重复列已按位置改名）。
F10Table = namedtuple("F10Table", "key columns rows")

_SCALAR_TYPES = (str, int, float, bool, type(None))


def _json_value(value: Any) -> Any:
    """保证 payload 可确定性序列化；未知类型退化为字符串而不是丢弃。"""
    if isinstance(value, _SCALAR_TYPES):
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return str(value)


def _column_names(columns: Iterable[Any]) -> list[str]:
    """重复列名按上游习惯改名为 T120、T120__2，保证 dict 不互相覆盖。"""
    names: list[str] = []
    seen: dict[str, int] = {}
    for column in columns:
        name = str(column)
        count = seen.get(name, 0) + 1
        seen[name] = count
        names.append(name if count == 1 else "%s__%d" % (name, count))
    return names


def _table_from_raw(result_set: Mapping[str, Any]) -> F10Table:
    columns = _column_names(result_set.get("ColName") or ())
    rows: list[dict[str, Any]] = []
    for content in result_set.get("Content") or ():
        if isinstance(content, Mapping):
            rows.append({str(key): _json_value(value) for key, value in content.items()})
        else:
            values = list(content)
            rows.append(
                {
                    name: _json_value(values[index]) if index < len(values) else None
                    for index, name in enumerate(columns)
                }
            )
    return F10Table(result_set.get("ResultSetKey"), tuple(columns), tuple(rows))


def _table_from_model(table: Any) -> F10Table:
    columns = _column_names(getattr(table, "columns", ()) or ())
    raw_rows = getattr(table, "rows", ()) or ()
    rows: list[dict[str, Any]] = []
    for row in raw_rows:
        if isinstance(row, Mapping):
            rows.append({str(key): _json_value(value) for key, value in row.items()})
        else:
            values = list(row)
            rows.append(
                {
                    name: _json_value(values[index]) if index < len(values) else None
                    for index, name in enumerate(columns)
                }
            )
    return F10Table(getattr(table, "key", None), tuple(columns), tuple(rows))


def response_tables(response: Any) -> list[F10Table]:
    """把 F10Response / 原始 ResultSets / 测试替身统一成 F10Table 列表。"""
    if response is None:
        return []
    if isinstance(response, Mapping):
        sets = response.get("ResultSets")
        if sets is None:
            sets = response.get("result_sets")
        if sets is None:
            return []
        return [_table_from_raw(item) for item in sets if isinstance(item, Mapping)]
    if isinstance(response, (list, tuple)):
        tables: list[F10Table] = []
        for item in response:
            tables.extend(response_tables(item))
        return tables
    for attribute in ("tables", "result_sets"):
        value = getattr(response, attribute, None)
        if value:
            return [_table_from_model(table) for table in value]
    raw = getattr(response, "raw", None)
    if raw is not None:
        return response_tables(raw)
    raise EltdxRecordError(
        "上游响应没有可解析的 ResultSets",
        detail={"type": type(response).__name__},
    )


def require_ok(response: Any, *, entry: str = "F10") -> None:
    """上游返回错误码时立即失败，避免把错误页写进库。"""
    if response is None:
        raise EltdxRecordError("上游返回空响应", detail={"entry": entry})
    if isinstance(response, Mapping):
        error_code = response.get("ErrorCode")
    else:
        ok = getattr(response, "ok", None)
        error_code = getattr(response, "error_code", None)
        if ok is False or (error_code not in (None, 0)):
            raise EltdxRecordError(
                "上游 F10 返回错误码",
                detail={"entry": entry, "error_code": error_code},
            )
        return
    if error_code not in (None, 0):
        raise EltdxRecordError(
            "上游 F10 返回错误码",
            detail={"entry": entry, "error_code": error_code},
        )


def _date(value: Any, *, field: str, security: str) -> int:
    if isinstance(value, bool) or value is None:
        raise EltdxRecordError(
            "上游缺少日期字段",
            detail={"security": security, "field": field, "value": value},
        )
    if isinstance(value, int) and 19000101 <= value <= 29991231:
        return value
    text = str(value).strip()
    for separator in (" ", "T"):
        text = text.split(separator)[0]
    try:
        return int(normalize_trade_date(text))
    except Exception:
        raise EltdxRecordError(
            "上游日期字段无法解析",
            detail={"security": security, "field": field, "value": value},
        ) from None


def _event_time(value: Any, *, security: str, trade_date: int) -> int:
    """把上游 time 归一为 HHMMSS 整数；缺失时按上游约定用 15:00:00。"""
    if value is None:
        return 150000
    if isinstance(value, _datetime.time):
        return value.hour * 10000 + value.minute * 100 + value.second
    if isinstance(value, _datetime.datetime):
        return value.hour * 10000 + value.minute * 100 + value.second
    if isinstance(value, str):
        text = value.strip()
        if ":" in text:
            parts = [part for part in text.split(":") if part.strip()]
            try:
                numbers = [int(part) for part in parts[:3]]
            except ValueError:
                numbers = []
            if len(numbers) == 3:
                return numbers[0] * 10000 + numbers[1] * 100 + numbers[2]
            if len(numbers) == 2:
                return numbers[0] * 10000 + numbers[1] * 100
        if text.isdigit():
            value = int(text)
    if isinstance(value, bool) or not isinstance(value, int):
        raise EltdxRecordError(
            "上游复权事件时间无法解析",
            detail={"security": security, "trade_date": trade_date, "time": repr(value)},
        )
    if not 0 <= value <= 235959:
        raise EltdxRecordError(
            "上游复权事件时间越界",
            detail={"security": security, "trade_date": trade_date, "time": value},
        )
    return value


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value)


def _first_row(table: F10Table) -> dict[str, Any] | None:
    return dict(table.rows[0]) if table.rows else None


def _labels(response: Any, metadata: Mapping[str, Any] | None = None) -> dict[str, str] | None:
    return upstream_field_labels(
        getattr(response, "entry", None),
        getattr(response, "request_body", None),
        metadata=metadata,
    )


def _section_payload(
    response: Any,
    table: F10Table,
    *,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "columns": list(table.columns),
        "row": _first_row(table),
        "labels": _labels(response, metadata),
    }


def profile_record(
    security: str,
    *,
    stock_info: Any = None,
    listing: Any = None,
    content: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """公司资料：stock_info 取证券简称，company_profile(section=8) 取发行上市信息。"""
    payload: dict[str, Any] = {"security": security}
    name: str | None = None
    if stock_info is not None:
        require_ok(stock_info, entry="CWServ.tdxf10_gg_comreq")
        tables = response_tables(stock_info)
        if tables:
            table = tables[0]
            row = _first_row(table) or {}
            name = _text(row.get(STOCK_INFO_COLUMNS["name"]))
            payload["stock_info"] = _section_payload(stock_info, table)
    if listing is not None:
        require_ok(listing, entry="CWServ.tdxf10_gg_gsgk")
        tables = response_tables(listing)
        if not tables:
            raise EltdxRecordError(
                "公司概况没有返回结果集",
                detail={"security": security},
            )
        table = tables[0]
        payload["listing"] = _section_payload(listing, table)
    elif content:
        payload["content"] = {str(k): _json_value(v) for k, v in content.items()}
    if not payload.keys() - {"security"}:
        raise EltdxRecordError(
            "公司资料既没有 stock_info 也没有 company_profile",
            detail={"security": security},
        )
    record: dict[str, Any] = {"security": security, "payload": payload}
    if name is not None:
        record["name"] = name
    return record


def financial_records(security: str, response: Any, *, report_type: str) -> list[dict[str, Any]]:
    """财务报表：主表每一行一条记录，第二张结果集是报表元数据。"""
    require_ok(response, entry="CWServ.tdxf10_gg_cwfx")
    tables = response_tables(response)
    if not tables:
        raise EltdxRecordError(
            "财务报表没有返回结果集",
            detail={"security": security, "report_type": report_type},
        )
    data = tables[0]
    meta = _first_row(tables[1]) if len(tables) > 1 else None
    effective_type = report_type
    industry_template = None
    security_name = None
    if meta:
        effective_type = _text(meta.get(FINANCIAL_METADATA_COLUMNS["report_type"])) or report_type
        industry_template = meta.get(FINANCIAL_METADATA_COLUMNS["industry_template"])
        security_name = _text(meta.get(FINANCIAL_METADATA_COLUMNS["security_name"]))
    metadata = {"nhytype": industry_template} if industry_template is not None else None
    labels = _labels(response, metadata)
    records: list[dict[str, Any]] = []
    for row in data.rows:
        report_date = _date(row.get("rq"), field="rq", security=security)
        payload = {
            "report_type": effective_type,
            "requested_report_type": report_type,
            "industry_template": industry_template,
            "security_name": security_name,
            "columns": list(data.columns),
            "fields": dict(row),
            "labels": labels,
            "metadata": meta,
        }
        records.append(
            {
                "security": security,
                "report_date": report_date,
                "report_type": effective_type,
                "payload": payload,
            }
        )
    return records


def theme_records(security: str, response: Any) -> list[dict[str, Any]]:
    """热点题材：id 为题材号，ztmc 为题材名称。"""
    require_ok(response, entry="CWServ.tdxf10_gg_rdtz")
    tables = response_tables(response)
    if not tables:
        return []
    table = tables[0]
    labels = _labels(response)
    records: list[dict[str, Any]] = []
    for row in table.rows:
        theme_code = _text(row.get(HOT_TOPIC_COLUMNS["theme_code"]))
        if theme_code is None or not theme_code.strip():
            raise EltdxRecordError(
                "题材记录缺少题材 ID",
                detail={"security": security, "row": dict(row)},
            )
        records.append(
            {
                "security": security,
                "theme_code": theme_code.strip(),
                "theme_name": _text(row.get(HOT_TOPIC_COLUMNS["theme_name"])),
                "payload": {
                    "columns": list(table.columns),
                    "fields": dict(row),
                    "labels": labels,
                },
            }
        )
    return records


def announcement_records(security: str, response: Any) -> list[dict[str, Any]]:
    """公告：rec_id 作为 announcement_id，issue_date 作为公告日期。"""
    require_ok(response, entry="CWServ.tdxf10_gg_ggtz")
    tables = response_tables(response)
    if not tables:
        return []
    table = tables[0]
    labels = _labels(response)
    records: list[dict[str, Any]] = []
    for row in table.rows:
        announce_date = _date(
            row.get(ANNOUNCEMENT_COLUMNS["announce_date"]),
            field="issue_date",
            security=security,
        )
        record: dict[str, Any] = {
            "security": security,
            "announce_date": announce_date,
            "title": _text(row.get(ANNOUNCEMENT_COLUMNS["title"])),
            "url": _text(row.get(ANNOUNCEMENT_COLUMNS["url"])),
            "payload": {
                "columns": list(table.columns),
                "fields": dict(row),
                "labels": labels,
            },
        }
        announcement_id = _text(row.get(ANNOUNCEMENT_COLUMNS["announcement_id"]))
        if announcement_id:
            record["announcement_id"] = announcement_id.strip()
        records.append(record)
    return records


def _record_value(record: Any, key: str) -> Any:
    if isinstance(record, Mapping):
        if key in record:
            return record[key]
        raw = record.get("raw")
        if isinstance(raw, Mapping):
            return raw.get(key)
        return None
    value = getattr(record, key, None)
    if value is not None:
        return value
    raw = getattr(record, "raw", None)
    if isinstance(raw, Mapping):
        return raw.get(key)
    return None


def _iter_records(container: Any) -> list[Any]:
    """展开 CapitalChangeBlock / CapitalChangeBatch / items / records。"""
    if container is None:
        return []
    if isinstance(container, (list, tuple)):
        result: list[Any] = []
        for item in container:
            result.extend(_iter_records(item))
        return result
    blocks = getattr(container, "blocks", None)
    if blocks:
        result = []
        for block in blocks:
            result.extend(_iter_records(block))
        return result
    for attribute in ("records", "items"):
        value = getattr(container, attribute, None)
        if value is not None:
            return list(value)
    return []


def _category(record: Any) -> int | None:
    value = _record_value(record, "category")
    if value is None:
        value = _record_value(record, "category_raw")
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _number_key(value: Any) -> str:
    number = _number(value)
    if number is None:
        return "none"
    if number == int(number):
        return "%d" % int(number)
    return repr(number)


def dividend_records(security: str, block: Any) -> list[dict[str, Any]]:
    """股本变迁里 category==1 的除权除息事件 -> dividend 数据集。

    业务主键 (security, ex_date, plan_key)：同一天可能有多条事件，因此 plan_key
    由四个业务槽位的稳定文本组成；数量/金额单位沿用上游口径（每十股）。
    """
    records: list[dict[str, Any]] = []
    for item in _iter_records(block):
        if _category(item) != CAPITAL_CHANGE_DIVIDEND_CATEGORY:
            continue
        event_date = _date(
            _record_value(item, "date"),
            field="date",
            security=security,
        )
        values = {slot: _number(_record_value(item, slot)) for slot in ("c1", "c2", "c3", "c4")}
        if all(value is None for value in values.values()):
            for slot in ("c1", "c2", "c3", "c4"):
                values[slot] = _number(_record_value(item, slot + "_value"))
        plan_key = "gbbq-1:c1=%s;c2=%s;c3=%s;c4=%s" % (
            _number_key(values["c1"]),
            _number_key(values["c2"]),
            _number_key(values["c3"]),
            _number_key(values["c4"]),
        )
        fields = {
            "category": _category(item),
            "category_name": _text(_record_value(item, "category_name")),
            "record_hex": _text(_record_value(item, "record_hex")),
        }
        for slot, meaning in CAPITAL_CHANGE_DIVIDEND_SLOTS.items():
            fields[meaning] = values[slot]
            fields[slot] = values[slot]
        records.append(
            {
                "security": security,
                "ex_date": event_date,
                "plan_key": plan_key,
                "payload": {
                    "date": event_date,
                    "category": _category(item),
                    "category_name": _text(_record_value(item, "category_name")),
                    "slots": dict(CAPITAL_CHANGE_DIVIDEND_SLOTS),
                    "c1": values["c1"],
                    "c2": values["c2"],
                    "c3": values["c3"],
                    "c4": values["c4"],
                    "fields": fields,
                },
            }
        )
    return records


def affine_factor_records(
    security: str,
    response: Any,
    *,
    anchor_date: Any = None,
    start_date: Any = None,
) -> list[dict[str, Any]]:
    """除权复权仿射系数（前/后复权的 scale+offset 四元组）。

    上游价格公式是 round(raw * scale + offset, 2)，因此绝对不能只取 scale、也
    不能把 hfq_scale 当成 WT 的单因子。T01 给出新的仿射契约前，本函数只产出
    内存记录供报告/审计使用，不写 adj_factor 表。
    """
    # 固定优先级：显式参数 > 上游 AdjustmentFactorResponse 自带值 > null。
    # 来源随每条记录写进 raw JSON，缺值绝不编造日期。
    explicit_anchor = anchor_date is not None
    explicit_start = start_date is not None
    anchor = anchor_date if explicit_anchor else getattr(response, "anchor_date", None)
    start = start_date if explicit_start else getattr(response, "start_date", None)
    anchor_source = (
        "explicit" if explicit_anchor else ("upstream" if anchor is not None else "none")
    )
    start_source = (
        "explicit" if explicit_start else ("upstream" if start is not None else "none")
    )
    records: list[dict[str, Any]] = []
    for item in _iter_records(response):
        event_date = _date(
            _record_value(item, "date"),
            field="date",
            security=security,
        )
        values: dict[str, float] = {}
        for field in ("qfq_scale", "qfq_offset", "hfq_scale", "hfq_offset"):
            number = _number(_record_value(item, field))
            if number is None:
                raise EltdxRecordError(
                    "复权仿射系数缺字段",
                    detail={"security": security, "date": event_date, "field": field},
                )
            values[field] = number
        event_time = _event_time(
            _record_value(item, "time"),
            security=security,
            trade_date=event_date,
        )
        records.append(
            {
                "security": security,
                "trade_date": event_date,
                "event_date": event_date,
                "event_time": event_time,
                "qfq_scale": values["qfq_scale"],
                "qfq_offset": values["qfq_offset"],
                "hfq_scale": values["hfq_scale"],
                "hfq_offset": values["hfq_offset"],
                "anchor_date": anchor,
                "anchor_source": anchor_source,
                "start_date": start,
                "start_source": start_source,
            }
        )
    return records
