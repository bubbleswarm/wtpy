"""离线测试用的上游形状替身：严格模仿 eltdx 3.3.7 的真实返回结构。

真实证据见 outputs/eltdx/data/results/f10_columns.json 与 f10_shapes.json：

* F10Response: entry / request_body / error_code / result_sets(tuple) / raw；
  属性 ok / tables / first_table / rows / first_row()；
* F10ResultSet: key / columns(tuple) / rows(tuple[dict])；
* CapitalChangeBlock: records（CapitalChangeRecord: date/category/c1..c4/record_hex）；
* AdjustmentFactorResponse: items（date/qfq_scale/qfq_offset/hfq_scale/hfq_offset）。

测试不导入 eltdx（离线环境未安装），只用这些等价替身验证映射与采集。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class FakeTable:
    key: str | None
    columns: tuple[str, ...]
    rows: tuple[dict[str, Any], ...]

    @property
    def count(self) -> int:
        return len(self.rows)

    def first(self) -> dict[str, Any] | None:
        return self.rows[0] if self.rows else None


@dataclass(frozen=True)
class FakeResponse:
    entry: str
    request_body: Any
    error_code: int | None
    result_sets: tuple[FakeTable, ...]
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.error_code in (None, 0)

    @property
    def tables(self) -> tuple[FakeTable, ...]:
        return self.result_sets

    @property
    def first_table(self) -> FakeTable | None:
        return self.result_sets[0] if self.result_sets else None

    @property
    def rows(self) -> tuple[dict[str, Any], ...]:
        table = self.first_table
        return table.rows if table is not None else ()

    def first_row(self) -> dict[str, Any] | None:
        table = self.first_table
        return table.first() if table is not None else None


def table(columns: list[str] | tuple[str, ...], rows: list[dict[str, Any]] | list[list[Any]]) -> FakeTable:
    columns = tuple(columns)
    materialized: list[dict[str, Any]] = []
    for row in rows:
        if isinstance(row, Mapping):
            materialized.append(dict(row))
        else:
            materialized.append({name: value for name, value in zip(columns, row)})
    return FakeTable(None, columns, tuple(materialized))


def response(
    columns: list[str] | tuple[str, ...],
    rows: list[dict[str, Any]] | list[list[Any]],
    *,
    entry: str = "CWServ.tdxf10_gg_comreq",
    error_code: int | None = 0,
    extra_tables: list[FakeTable] | None = None,
    request_body: Any = None,
) -> FakeResponse:
    tables = [table(columns, rows)]
    if extra_tables:
        tables.extend(extra_tables)
    return FakeResponse(entry, request_body, error_code, tuple(tables), {})


def raw_response(
    result_sets: list[dict[str, Any]],
    *,
    error_code: int = 0,
) -> dict[str, Any]:
    """上游 raw JSON 形态：{"ErrorCode":0,"ResultSets":[{"ColName":[...],"Content":[[...]]}]}。"""
    return {"ErrorCode": error_code, "ResultSets": result_sets}


@dataclass
class FakeCapitalRecord:
    date: int | str
    category: int
    c1: float
    c2: float
    c3: float
    c4: float
    category_name: str = ""
    record_hex: str = ""


@dataclass
class FakeCapitalBlock:
    records: list[FakeCapitalRecord]

    @property
    def items(self) -> list[FakeCapitalRecord]:
        return self.records

    @property
    def count(self) -> int:
        return len(self.records)


@dataclass
class FakeFactorItem:
    date: int | str
    qfq_scale: float
    qfq_offset: float
    hfq_scale: float
    hfq_offset: float


@dataclass
class FakeAdjustmentResponse:
    items: list[FakeFactorItem]
    anchor_date: Any = None
    start_date: Any = None

    @property
    def count(self) -> int:
        return len(self.items)


class FakeSource:
    """按证券/报表类型返回预置响应，并记录调用次数；可注入失败。"""

    def __init__(
        self,
        *,
        stock_info: Any = None,
        profile: Any = None,
        financial: Mapping[str, Any] | None = None,
        topics: Any = None,
        announcements: Any = None,
        capital_changes: Any = None,
        adjustment_factors: Any = None,
        source_version: str = "3.3.7",
        failures: set[str] | None = None,
    ) -> None:
        self.source_version = source_version
        self._stock_info = stock_info
        self._profile = profile
        self._financial = dict(financial or {})
        self._topics = topics
        self._announcements = announcements
        self._capital_changes = capital_changes
        self._adjustment_factors = adjustment_factors
        self.failures = set(failures or ())
        self.calls: list[tuple[str, str]] = []
        self.closed = False

    def _fail(self, name: str) -> None:
        from wtpy.apps.EltdxCommon import EltdxRecordError

        if name in self.failures:
            raise EltdxRecordError("注入的采集失败", detail={"method": name})

    def stock_info(self, code: str) -> Any:
        self.calls.append(("stock_info", code))
        self._fail("stock_info")
        return self._stock_info

    def company_profile(self, code: str, section: str = "8") -> Any:
        self.calls.append(("company_profile", code))
        self._fail("company_profile")
        return self._profile

    def finance_report(self, code: str, report_type: str = "zcfzb") -> Any:
        self.calls.append(("finance_report", report_type))
        self._fail("finance_report")
        return self._financial[report_type]

    def hot_topics(self, code: str) -> Any:
        self.calls.append(("hot_topics", code))
        self._fail("hot_topics")
        return self._topics

    def announcements(self, code: str) -> Any:
        self.calls.append(("announcements", code))
        self._fail("announcements")
        return self._announcements

    def capital_changes(self, code: str) -> Any:
        self.calls.append(("capital_changes", code))
        self._fail("capital_changes")
        return self._capital_changes

    def adjustment_factors(self, code: str, **kwargs: Any) -> Any:
        self.calls.append(("adjustment_factors", code))
        self._fail("adjustment_factors")
        return self._adjustment_factors

    def close(self) -> None:
        self.closed = True
