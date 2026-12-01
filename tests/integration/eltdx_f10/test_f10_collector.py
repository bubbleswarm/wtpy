"""T04/T10: 真实采集编排（source -> mapping -> SQLite）的离线测试。"""

from __future__ import annotations

import os

import pytest

from wtpy.apps.EltdxCommon import EltdxConfigError, EltdxRecordError, sha256_hex
from wtpy.apps.eltdx_f10 import (
    AttachmentPolicy,
    CollectConfig,
    F10Collector,
    verify_database,
)

from _f10_fakes import (
    FakeAdjustmentResponse,
    FakeCapitalBlock,
    FakeCapitalRecord,
    FakeFactorItem,
    FakeSource,
    response,
    table,
)

PDF_ONE = b"%PDF-1.4\nf10 attachment one\n%%EOF\n"
PDF_TWO = b"%PDF-1.4\nf10 attachment two\n%%EOF\n"


def _listing():
    return response(
        ["T035", "T031", "T042", "T056", "zgsms"],
        [["A股", "1999-11-10", 10, 400000, "海通证券股份有限公司"]],
        entry="CWServ.tdxf10_gg_gsgk",
    )


def _stock_info():
    return response(["T003", "T002", "sc"], [["浦发银行", "600000", 1]])


def _financial(report_type: str, rows: int = 2):
    data_rows = [
        {"rq": "2026-09-%02d" % (30 - index), "T007": 1000 + index, "T039": 5000 + index}
        for index in range(rows)
    ]
    data = table(["rq", "T007", "T039"], data_rows)
    meta = table(["rtype", "nhytype", "zqname"], [[report_type, 1, "浦发银行"]])
    from _f10_fakes import FakeResponse

    return FakeResponse("CWServ.tdxf10_gg_cwfx", None, 0, (data, meta), {})


def _topics():
    return response(
        ["bflag", "ztrq", "ztmc", "gld", "rxsj", "ztnr", "arec", "id", "sslb"],
        [
            [1, 20220228, "跨境支付CIPS", 3, 20220228, "首批参与CIPS", 4486, 2817, 2],
            [1, 20170621, "MSCI成份", 0, 20180515, "符合纳入条件", 1367, 1055, 4],
        ],
    )


def _announcements():
    return response(
        ["issue_date", "title", "tableid", "rec_id", "typecode", "typename", "url", "redistime", "source"],
        [
            [
                "2026-11-30 00:00:00",
                "关于优先股一期全部赎回及摘牌的公告",
                "tb_gg_abg",
                "600000_20261130_GGW2",
                "3510",
                "优先股赎回",
                "http://data.tdx.com.cn/tdxfiles/pdf_abg_sh/202611/600000_20261130_GGW2.pdf",
                "2026-11-30 08:03:33",
                "上交所",
            ],
            [
                "2026-11-30 00:00:00",
                "关于优先股一期停牌的提示性公告",
                "tb_gg_abg",
                "600000_20261130_GI90",
                "3301",
                "停复牌提示性公告",
                "http://data.tdx.com.cn/tdxfiles/pdf_abg_sh/202611/600000_20261130_GI90.pdf",
                "2026-11-30 08:03:33",
                "上交所",
            ],
        ],
    )


def _capital_changes():
    return FakeCapitalBlock(
        records=[
            FakeCapitalRecord(20000706, 1, 1.5, 0.0, 0.0, 0.0, "除权除息", "aa"),
            FakeCapitalRecord(20020822, 1, 2.0, 0.0, 5.0, 0.0, "除权除息", "bb"),
            FakeCapitalRecord(20030623, 5, 0.0, 0.0, 0.0, 0.0, "股本变化", "cc"),
        ]
    )


def _factors():
    return FakeAdjustmentResponse(
        [
            FakeFactorItem(20000706, 1.0, 0.0, 1.0, 0.0),
            FakeFactorItem(20020822, 1.0, 0.0, 1.5, -0.25),
        ]
    )


def make_source(**kwargs) -> FakeSource:
    base = dict(
        stock_info=_stock_info(),
        profile=_listing(),
        financial={
            "zcfzb": _financial("zcfzb"),
            "lyb": _financial("lyb"),
            "xjllb": _financial("xjllb"),
        },
        topics=_topics(),
        announcements=_announcements(),
        capital_changes=_capital_changes(),
        adjustment_factors=_factors(),
    )
    base.update(kwargs)
    return FakeSource(**base)


class _Fetcher:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float):
        self.urls.append(url)
        payload = PDF_ONE if url.endswith("GGW2.pdf") else PDF_TWO
        headers = {"content-type": "application/pdf", "content-length": str(len(payload))}
        return 200, headers, iter([payload])


def test_collect_writes_all_five_datasets(store, storage) -> None:
    source = make_source()
    result = F10Collector(source, store).collect(["SSE.600000"])

    assert result["ok"] is True
    assert result["source_version"] == "3.3.7"
    assert result["datasets"] == [
        "profile",
        "financial",
        "theme",
        "announcement",
        "dividend",
        "adj_factor_event",
    ]
    counts = result["counts"]
    assert counts["added"] == 1 + 6 + 2 + 2 + 2 + 2
    assert counts["failed"] == 0

    rows = store.counts()
    assert rows["f10_profile"] == 1
    assert rows["f10_financial"] == 6
    assert rows["f10_theme"] == 2
    assert rows["f10_announcement"] == 2
    assert rows["f10_dividend"] == 2
    assert rows["adj_factor_event"] == 2
    # 除权因子绝不入 v1 单因子表。
    assert rows["adj_factor"] == 0
    events = store.adj_factor_events("SSE.600000")
    assert [event["hfq_scale"] for event in events] == [1.0, 1.5]
    assert events[1]["hfq_offset"] == -0.25

    profile = store.fetch("profile")[0]
    assert profile["name"] == "浦发银行"
    assert profile["security"] == "SSE.600000"
    assert profile["market"] == "sh"
    assert "listing" in profile["payload"]

    financial = store.fetch("financial")
    assert {row["report_type"] for row in financial} == {"zcfzb", "lyb", "xjllb"}
    assert {row["report_date"] for row in financial} == {20260930, 20260929}

    states = {state["dataset"]: state for state in store.ingestion_state()}
    for dataset in ("profile", "financial", "theme", "announcement", "dividend", "adj_factor_event"):
        assert dataset in states
        assert states[dataset]["error_code"] is None
        assert states[dataset]["last_success_ts"] is not None

    assert "adj_factor_event" in result["pending"]["adjustment_factors"]
    verified = verify_database(storage)
    assert verified["ok"] is True
    assert verified["loader"]["nonzero_offset_events"] == 1
    assert verified["loader"]["securities"]["SSE.600000"]["representable"] is False
    assert os.path.isdir(storage.raw_dir)


def test_error_isolation_marks_failure_and_keeps_other_datasets(store) -> None:
    source = make_source(failures={"announcements"})
    result = F10Collector(source, store).collect(["SSE.600000"])

    assert result["ok"] is False
    assert len(result["errors"]) == 1
    error = result["errors"][0]
    assert error["dataset"] == "announcement"
    assert error["code"] == "eltdx.record"
    assert store.counts()["f10_profile"] == 1
    assert store.counts()["f10_theme"] == 2
    states = {state["dataset"]: state for state in store.ingestion_state()}
    assert states["announcement"]["error_code"] == "eltdx.record"
    assert states["announcement"]["last_success_ts"] is None
    assert states["theme"]["error_code"] is None


def test_stop_on_error_propagates(store) -> None:
    source = make_source(failures={"hot_topics"})
    collector = F10Collector(source, store, config=CollectConfig(stop_on_error=True))
    with pytest.raises(EltdxRecordError):
        collector.collect(["SSE.600000"])


def test_attachments_disabled_never_fetch(store) -> None:
    def explode(url: str, timeout: float):
        raise AssertionError("默认策略不允许下载附件：%s" % (url,))

    source = make_source()
    collector = F10Collector(source, store, attachment_fetcher=explode)
    result = collector.collect(["SSE.600000"])
    assert result["ok"] is True
    assert result["attachments"] == {"requested": 0, "saved": 0, "failed": 0}
    assert store.counts()["f10_attachment"] == 0


def test_attachments_enabled_hash_and_index(store, storage) -> None:
    fetcher = _Fetcher()
    policy = AttachmentPolicy(enabled=True, allowed_hosts=("data.tdx.com.cn",))
    source = make_source()
    collector = F10Collector(
        source,
        store,
        config=CollectConfig(attachment_policy=policy),
        attachment_fetcher=fetcher,
    )
    result = collector.collect(["SSE.600000"])

    assert result["ok"] is True
    assert result["attachments"] == {"requested": 2, "saved": 2, "failed": 0}
    assert len(fetcher.urls) == 2
    assert store.counts()["f10_attachment"] == 2
    for row in store.connection.execute("SELECT sha256, bytes FROM f10_attachment"):
        assert row["bytes"] > 0
    assert sha256_hex(PDF_ONE) in {row[0] for row in store.connection.execute("SELECT sha256 FROM f10_attachment")}
    assert verify_database(storage, require_attachment_files=True)["ok"] is True


def test_attachment_host_not_allowed_is_warning(store) -> None:
    fetcher = _Fetcher()
    policy = AttachmentPolicy(enabled=True, allowed_hosts=("example.invalid",))
    source = make_source()
    collector = F10Collector(
        source,
        store,
        config=CollectConfig(attachment_policy=policy),
        attachment_fetcher=fetcher,
    )
    result = collector.collect(["SSE.600000"])

    assert result["ok"] is True
    assert result["attachments"]["failed"] == 2
    assert result["attachments"]["saved"] == 0
    assert any("附件下载失败" in warning for warning in result["warnings"])
    assert fetcher.urls == []


def test_collect_affine_factors_returns_memory_records_only(store) -> None:
    source = make_source()
    collector = F10Collector(source, store)
    result = collector.collect_affine_factors(["SSE.600000"])

    assert result["ok"] is True
    assert result["count"] == 2
    record = result["records"][1]
    assert record["trade_date"] == 20020822
    assert record["event_time"] == 150000
    assert record["hfq_scale"] == 1.5
    assert record["hfq_offset"] == -0.25
    assert "factor" not in record
    # 内存采集不落库：事件表与遗留单因子表都保持为空。
    assert store.counts()["adj_factor_event"] == 0
    assert store.counts()["adj_factor"] == 0
    assert "adj_factor_event" in result["pending"]


def test_collect_writes_full_affine_quartet(store) -> None:
    source = make_source()
    F10Collector(source, store).collect(["SSE.600000"])
    rows = store.adj_factor_events("SSE.600000")
    assert [row["event_date"] for row in rows] == [20000706, 20020822]
    assert rows[0]["qfq_scale"] == 1.0 and rows[0]["qfq_offset"] == 0.0
    assert rows[1]["hfq_scale"] == 1.5 and rows[1]["hfq_offset"] == -0.25
    for row in rows:
        assert row["content_hash"] and row["source_version"] == "3.3.7"


def test_collect_config_validation() -> None:
    with pytest.raises(EltdxConfigError):
        CollectConfig(datasets=("bogus",))
    with pytest.raises(EltdxConfigError):
        CollectConfig(report_types=("bad",))
    with pytest.raises(EltdxConfigError):
        CollectConfig(attachment_policy=AttachmentPolicy(enabled=True))
