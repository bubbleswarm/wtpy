"""T04/T10: 真实 F10Response 形状 -> 五个数据集的映射（离线）。

列名与行值取自 T10 真实探针证据 outputs/eltdx/data/results/f10_columns.json，
响应模型形状取自 eltdx 3.3.7 的 f10/models.py（F10Response/F10ResultSet）。
"""

from __future__ import annotations

import pytest

from wtpy.apps.EltdxCommon import EltdxRecordError
from wtpy.apps.eltdx_f10 import (
    affine_factor_records,
    announcement_records,
    dividend_records,
    financial_records,
    profile_record,
    require_ok,
    response_tables,
    theme_records,
)

from _f10_fakes import (
    FakeAdjustmentResponse,
    FakeCapitalBlock,
    FakeCapitalRecord,
    FakeFactorItem,
    raw_response,
    response,
    table,
)

PROFILE_LISTING_COLUMNS = [
    "T035", "T031", "T051", "tpq", "ylzt", "zhbl", "ssbk", "ssbz", "fxzd", "mgmz",
    "T046", "T048", "T042", "T047", "T043", "T044", "T056", "T058", "T045", "yjmjzj",
    "T057", "T050", "T059", "T060", "syl", "zgsms", "zcxs", "bjr", "T049", "T054",
    "zss", "zsszs", "ssylzf", "ipokj", "ipols", "ifkcdbzj", "gpdbwbl",
]

PROFILE_LISTING_ROW = {
    "T035": "A股",
    "T031": "1999-11-10",
    "T051": "网下配售,上网定价发行",
    "ssbk": "上交所",
    "fxzd": "核准制",
    "mgmz": "1.00000000#元",
    "T046": 1.91,
    "T042": 10,
    "T043": 26.3,
    "T044": 40000,
    "T056": 400000,
    "T057": 395500,
    "T059": 29.5,
    "T060": 27.75,
    "zgsms": "海通证券股份有限公司",
    "zcxs": "中信证券股份有限公司",
    "bjr": "在上证所开立股票帐户的境内自然人及法人(法律、法规禁止者除外)",
}

FINANCE_COLUMNS = [
    "rq", "T010", "T007", "T013", "T014", "T015", "T016", "T017", "T018", "T028",
    "T033", "T034", "T035", "T037", "T039", "T041", "T109", "T046", "T047", "T048",
    "T049", "T050", "T053", "T054", "T055", "T056", "T057", "T066", "T067", "T068",
    "T070", "T079", "T081", "T082", "T083", "T084", "T085", "T108", "T105", "T106",
    "T087", "T088", "T089", "T091", "T099", "T090", "T093", "T094", "T105", "T106",
    "T107", "T114", "T115", "T116", "T119",
]

TOPIC_COLUMNS = ["bflag", "ztrq", "ztmc", "gld", "rxsj", "ztnr", "arec", "id", "sslb"]
ANNOUNCEMENT_COLUMNS = [
    "issue_date", "title", "tableid", "rec_id", "typecode", "typename", "url", "redistime", "source",
]


def _listing_response():
    return response(PROFILE_LISTING_COLUMNS, [PROFILE_LISTING_ROW], entry="CWServ.tdxf10_gg_gsgk")


def _stock_info_response():
    return response(["T003", "T002", "sc"], [["浦发银行", "600000", 1]], entry="CWServ.tdxf10_gg_comreq")


def test_model_and_raw_tables_agree_and_dedupe_columns() -> None:
    # 上游 F10ResultSet.rows 已经是去重后的 dict（T120、T120__2）；raw 形态是
    # 位置数组，重复列由 mapping 按位置改名，两条路径必须得到同一张表。
    model = response(["rq", "T120", "T120__2"], [["2026-09-30", 1, 2]])
    raw = raw_response([{"ColName": ["rq", "T120", "T120"], "Content": [["2026-09-30", 1, 2]]}])
    for tables in (response_tables(model), response_tables(raw)):
        assert len(tables) == 1
        assert tables[0].columns == ("rq", "T120", "T120__2")
        assert tables[0].rows[0] == {"rq": "2026-09-30", "T120": 1, "T120__2": 2}


def test_require_ok_rejects_upstream_error_code() -> None:
    bad = response(PROFILE_LISTING_COLUMNS, [], error_code=1001)
    with pytest.raises(EltdxRecordError) as info:
        require_ok(bad, entry="CWServ.tdxf10_gg_gsgk")
    assert info.value.detail["error_code"] == 1001
    with pytest.raises(EltdxRecordError):
        require_ok(raw_response([], error_code=7))


def test_profile_record_keeps_listing_columns_and_name() -> None:
    record = profile_record(
        "SSE.600000",
        stock_info=_stock_info_response(),
        listing=_listing_response(),
    )
    assert record["security"] == "SSE.600000"
    assert record["name"] == "浦发银行"
    listing = record["payload"]["listing"]
    assert len(listing["columns"]) == 37
    assert listing["row"]["T031"] == "1999-11-10"
    assert listing["row"]["T056"] == 400000
    assert record["payload"]["stock_info"]["row"]["T003"] == "浦发银行"


def test_financial_records_use_metadata_report_type_and_period() -> None:
    data = table(
        FINANCE_COLUMNS,
        [
            {"rq": "2026-09-30", "T007": 7272491349.08, "T039": 56061255922.07},
            {"rq": "2026-06-30", "T007": 7100000000.0, "T039": 55000000000.0},
        ],
    )
    meta = table(["rtype", "nhytype", "zqname"], [["zcfzb", 1, "浦发银行"]])
    from _f10_fakes import FakeResponse

    payload = FakeResponse("CWServ.tdxf10_gg_cwfx", None, 0, (data, meta), {})
    records = financial_records("SSE.600000", payload, report_type="zcfzb")
    assert [record["report_date"] for record in records] == [20260930, 20260630]
    assert {record["report_type"] for record in records} == {"zcfzb"}
    first = records[0]["payload"]
    assert first["industry_template"] == 1
    assert first["security_name"] == "浦发银行"
    assert first["fields"]["T007"] == 7272491349.08
    assert len(first["columns"]) == len(FINANCE_COLUMNS)
    assert first["metadata"]["rtype"] == "zcfzb"


def test_financial_records_reject_bad_period() -> None:
    payload = response(FINANCE_COLUMNS, [{"rq": "not-a-date", "T007": 1}])
    with pytest.raises(EltdxRecordError):
        financial_records("SSE.600000", payload, report_type="zcfzb")


def test_theme_records_map_topic_id_and_name() -> None:
    payload = response(
        TOPIC_COLUMNS,
        [
            [1, 20220228, "跨境支付CIPS", 3, 20220228, "公司是首批直接参与CIPS市场基础设施", 4486, 2817, 2],
            [1, 20170621, "MSCI成份", 0, 20180515, "符合MSCI指数纳入条件", 1367, 1055, 4],
        ],
    )
    records = theme_records("SSE.600000", payload)
    assert [record["theme_code"] for record in records] == ["2817", "1055"]
    assert records[0]["theme_name"] == "跨境支付CIPS"
    assert records[0]["payload"]["fields"]["ztnr"].startswith("公司是首批")


def test_announcement_records_parse_issue_date_and_rec_id() -> None:
    payload = response(
        ANNOUNCEMENT_COLUMNS,
        [
            [
                "2026-11-30 00:00:00",
                "上海浦东发展银行股份有限公司关于优先股一期全部赎回及摘牌的公告",
                "tb_gg_abg",
                "600000_20261130_GGW2",
                "3510",
                "优先股赎回",
                "http://data.tdx.com.cn/tdxfiles/pdf_abg_sh/202611/600000_20261130_GGW2.pdf",
                "2026-11-30 08:03:33",
                "上交所",
            ]
        ],
    )
    records = announcement_records("SSE.600000", payload)
    assert len(records) == 1
    record = records[0]
    assert record["announce_date"] == 20261130
    assert record["announcement_id"] == "600000_20261130_GGW2"
    assert record["url"].endswith("600000_20261130_GGW2.pdf")
    assert record["payload"]["fields"]["typename"] == "优先股赎回"


def test_dividend_records_only_use_category_one() -> None:
    block = FakeCapitalBlock(
        records=[
            FakeCapitalRecord(20000706, 1, 1.5, 0.0, 0.0, 0.0, "除权除息", "aa"),
            FakeCapitalRecord(20020822, 1, 2.0, 0.0, 5.0, 0.0, "除权除息", "bb"),
            FakeCapitalRecord(20030623, 5, 0.0, 0.0, 0.0, 0.0, "股本变化", "cc"),
            FakeCapitalRecord(20040701, 2, 0.0, 0.0, 0.0, 0.0, "送配股上市", "dd"),
        ]
    )
    records = dividend_records("SSE.600000", block)
    assert [record["ex_date"] for record in records] == [20000706, 20020822]
    first = records[0]
    assert first["plan_key"] == "gbbq-1:c1=1.5;c2=0;c3=0;c4=0"
    assert first["payload"]["fields"]["cash_dividend_per_10"] == 1.5
    assert first["payload"]["fields"]["bonus_per_10"] == 0.0
    assert first["payload"]["category_name"] == "除权除息"
    assert first["payload"]["fields"]["record_hex"] == "aa"
    # 同一天不同方案必须得到不同 plan_key，避免唯一键互相覆盖。
    same_day = FakeCapitalBlock(
        records=[
            FakeCapitalRecord(20000706, 1, 1.5, 0.0, 0.0, 0.0, "除权除息"),
            FakeCapitalRecord(20000706, 1, 2.5, 0.0, 3.0, 0.0, "除权除息"),
        ]
    )
    keys = {record["plan_key"] for record in dividend_records("SSE.600000", same_day)}
    assert len(keys) == 2


def test_affine_factor_records_keep_scale_and_offset() -> None:
    payload = FakeAdjustmentResponse(
        [
            FakeFactorItem("2000-07-06", 1.0, 0.0, 1.0, 0.0),
            FakeFactorItem("2002-08-22", 1.0, 0.0, 1.5, -0.25),
        ]
    )
    records = affine_factor_records("SSE.600000", payload)
    assert records[0]["trade_date"] == 20000706
    assert records[0]["event_date"] == 20000706
    assert records[0]["event_time"] == 150000
    assert records[1]["hfq_scale"] == 1.5
    assert records[1]["hfq_offset"] == -0.25
    assert "factor" not in records[0]

    missing = FakeAdjustmentResponse([FakeFactorItem("2002-08-22", 1.0, 0.0, 1.5, None)])
    with pytest.raises(EltdxRecordError) as info:
        affine_factor_records("SSE.600000", missing)
    assert info.value.detail["field"] == "hfq_offset"
