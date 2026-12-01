"""F10 原始列名与业务列的对应关系（来源：eltdx 3.3.7 固定版本文档）。

这里的常量只记录业务语义（哪些列是报告期、题材号、公告记录号等），不复制上游
完整字段字典：

* 业务映射（mapping.py）只依赖这里的少数「角色列」；
* 中文标签优先在运行时向已安装的 eltdx 询问
  （eltdx.f10.fields.field_labels_for），拿不到就只保留原生列名，这样同一份
  payload 在有/无上游包的机器上都能读，也不会随上游升级漂移。

上游依据（eltdx==3.3.7 文档）：
* docs/methods/F10-股票基础信息.md：T003 证券简称、T002 六位代码、sc 市场；
* docs/methods/F10-公司概况.md：section=8 发行上市信息（T031 上市日期等）；
* docs/methods/F10-财务报表.md：rq 报告期、rtype 报表类型、nhytype 行业模板、
  zqname 证券名称；
* docs/methods/F10-热点题材.md 与 eltdx/f10/fields.py：id/ztmc/gld/rxsj/...；
* docs/methods/7709-股本变迁GBBQ.md：category 1 除权除息，
  c1=每十股现金分红、c2=配股价格、c3=每十股送转数量、c4=每十股配股数量；
* docs/methods/7709-本地复权系数.md 与 FIELD_REFERENCE.md：
  qfq_scale/qfq_offset/hfq_scale/hfq_offset，价格 = round(raw*scale+offset, 2)。
"""

from __future__ import annotations

from typing import Any, Mapping

__all__ = [
    "LABELS_PROVIDER",
    "STOCK_INFO_COLUMNS",
    "PROFILE_SECTION_LISTING",
    "FINANCIAL_REPORT_TYPES",
    "FINANCIAL_METADATA_COLUMNS",
    "HOT_TOPIC_COLUMNS",
    "ANNOUNCEMENT_COLUMNS",
    "CAPITAL_CHANGE_DIVIDEND_CATEGORY",
    "CAPITAL_CHANGE_DIVIDEND_SLOTS",
    "ADJUSTMENT_FACTOR_FIELDS",
    "upstream_field_labels",
]

#: 运行时标签来源（拿不到时返回 None，不影响业务映射）。
LABELS_PROVIDER = "eltdx.f10.fields.field_labels_for"

#: stock_info 的关键列：证券简称 / 六位代码 / 市场代码。
STOCK_INFO_COLUMNS = {"name": "T003", "code": "T002", "market_id": "sc"}

#: company_profile 的发行上市信息分区。
PROFILE_SECTION_LISTING = "8"

#: finance_report 支持的报表类型（上游固定三项）。
FINANCIAL_REPORT_TYPES = ("zcfzb", "lyb", "xjllb")

#: finance_report 元数据结果集里的列。
FINANCIAL_METADATA_COLUMNS = {
    "report_type": "rtype",
    "industry_template": "nhytype",
    "security_name": "zqname",
}

#: hot_topics 的题材列。
HOT_TOPIC_COLUMNS = {
    "theme_code": "id",
    "theme_name": "ztmc",
    "relation_level": "gld",
    "selected_date": "rxsj",
    "topic_date": "ztrq",
    "reason": "ztnr",
    "detail_id": "arec",
    "server_flag": "bflag",
    "category_flag": "sslb",
}

#: announcements 的公告列。
ANNOUNCEMENT_COLUMNS = {
    "announce_date": "issue_date",
    "title": "title",
    "table_id": "tableid",
    "announcement_id": "rec_id",
    "type_code": "typecode",
    "type_name": "typename",
    "url": "url",
    "publish_time": "redistime",
    "source": "source",
}

#: 只有 category==1 的事件参与价格复权（上游 GBBQ 文档明确说明）。
CAPITAL_CHANGE_DIVIDEND_CATEGORY = 1

#: category 1 的四个业务槽位：每十股现金分红 / 配股价格 / 每十股送转 / 每十股配股。
CAPITAL_CHANGE_DIVIDEND_SLOTS = {
    "c1": "cash_dividend_per_10",
    "c2": "rights_price",
    "c3": "bonus_per_10",
    "c4": "rights_per_10",
}

#: 仿射复权系数四元组（前复权、后复权各一组 scale/offset）。
ADJUSTMENT_FACTOR_FIELDS = ("qfq_scale", "qfq_offset", "hfq_scale", "hfq_offset")


def upstream_field_labels(
    entry: Any = None,
    request_body: Any = None,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, str] | None:
    """向已安装的 eltdx 询问当前请求作用域的字段中文标签。

    未安装 eltdx、或上游改了标签接口时返回 None；调用方必须把标签当作可选增强，
    不能让它影响业务列映射或写入结果。
    """
    try:  # pragma: no cover - 离线环境走 ImportError 分支
        from eltdx.f10.fields import field_labels_for
    except Exception:
        return None
    try:
        labels = field_labels_for(entry, request_body, metadata=metadata)
    except Exception:
        return None
    if not isinstance(labels, Mapping):
        return None
    return {str(key): str(value) for key, value in labels.items()}
