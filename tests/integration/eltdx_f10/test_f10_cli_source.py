"""T04/T10: CLI 默认真实采集、离线 --input 入口与安全开关。"""

from __future__ import annotations

import pytest

from wtpy.apps.EltdxCommon import EltdxDependencyError
from wtpy.apps.eltdx_f10 import F10Store
from wtpy.apps.eltdx_f10 import cli as f10_cli

from _f10_fakes import (
    FakeAdjustmentResponse,
    FakeCapitalBlock,
    FakeCapitalRecord,
    FakeFactorItem,
    FakeSource,
    response,
)
from _f10_support import fixture_path, run_cli


def _source() -> FakeSource:
    return FakeSource(
        stock_info=response(["T003", "T002", "sc"], [["浦发银行", "600000", 1]]),
        profile=response(["T031", "T042"], [["1999-11-10", 10]], entry="CWServ.tdxf10_gg_gsgk"),
        financial={
            "zcfzb": response(["rq", "T007"], [["2026-09-30", 1]]),
            "lyb": response(["rq", "T007"], [["2026-09-30", 2]]),
            "xjllb": response(["rq", "T007"], [["2026-09-30", 3]]),
        },
        topics=response(["id", "ztmc"], [[2817, "跨境支付CIPS"]]),
        announcements=response(
            ["issue_date", "title", "rec_id", "url"],
            [["2026-11-30 00:00:00", "公告", "600000_20261130_GGW2", "http://data.tdx.com.cn/a.pdf"]],
        ),
        capital_changes=FakeCapitalBlock(
            [FakeCapitalRecord(20000706, 1, 1.5, 0.0, 0.0, 0.0, "除权除息")]
        ),
        adjustment_factors=FakeAdjustmentResponse([FakeFactorItem(20000706, 1.0, 0.0, 1.0, 0.0)]),
    )


def _patch_source(monkeypatch, factory=None) -> None:
    def fake_open_source(**kwargs):
        return (factory or _source)()

    monkeypatch.setattr(f10_cli, "open_source", fake_open_source)


def test_real_sync_is_default_and_writes_five_datasets(monkeypatch, data_root, tmp_path) -> None:
    _patch_source(monkeypatch)
    code, payload = run_cli(data_root, "sync", "--codes", "SSE.600000", report=tmp_path / "sync.json")

    assert code == 0
    assert payload["mode"] == "source"
    assert payload["ok"] is True
    assert payload["datasets"] == [
        "profile",
        "financial",
        "theme",
        "announcement",
        "dividend",
        "adj_factor_event",
    ]
    assert payload["codes"] == ["SSE.600000"]
    assert payload["counts"]["added"] == 1 + 3 + 1 + 1 + 1 + 1
    assert payload["errors"] == []
    assert "adj_factor_event" in payload["pending"]["adjustment_factors"]
    with F10Store.open(data_root, readonly=True) as store:
        counts = store.counts()
    assert counts["f10_profile"] == 1
    assert counts["f10_financial"] == 3
    assert counts["f10_theme"] == 1
    assert counts["f10_announcement"] == 1
    assert counts["f10_dividend"] == 1
    assert counts["adj_factor_event"] == 1
    assert counts["adj_factor"] == 0


def test_real_sync_single_dataset_filter(monkeypatch, data_root, tmp_path) -> None:
    _patch_source(monkeypatch)
    code, payload = run_cli(
        data_root, "sync", "--codes", "SSE.600000", "--dataset", "theme", report=tmp_path / "s.json"
    )
    assert code == 0
    assert payload["datasets"] == ["theme"]
    with F10Store.open(data_root, readonly=True) as store:
        counts = store.counts()
    assert counts["f10_theme"] == 1
    assert counts["f10_profile"] == 0


def test_source_version_override_is_recorded(monkeypatch, data_root, tmp_path) -> None:
    _patch_source(monkeypatch)
    code, payload = run_cli(
        data_root,
        "sync",
        "--codes",
        "SSE.600000",
        "--dataset",
        "profile",
        "--source-version",
        "9.9.9",
        report=tmp_path / "s.json",
    )
    assert code == 0
    assert payload["source_version"] == "9.9.9"
    with F10Store.open(data_root, readonly=True) as store:
        assert store.fetch("profile")[0]["source_version"] == "9.9.9"


def test_sync_requires_codes_or_input(data_root, tmp_path) -> None:
    code, payload = run_cli(data_root, "sync", report=tmp_path / "s.json")
    assert code == 2
    assert payload["error"]["code"] == "eltdx.config"


def test_adj_factor_dataset_is_rejected_in_source_mode(monkeypatch, data_root, tmp_path) -> None:
    _patch_source(monkeypatch)
    code, payload = run_cli(
        data_root, "sync", "--codes", "SSE.600000", "--dataset", "adj_factor", report=tmp_path / "s.json"
    )
    assert code == 2
    assert payload["error"]["code"] == "eltdx.config"


def test_attachment_download_requires_host_whitelist(monkeypatch, data_root, tmp_path) -> None:
    _patch_source(monkeypatch)
    code, payload = run_cli(
        data_root,
        "sync",
        "--codes",
        "SSE.600000",
        "--download-attachments",
        report=tmp_path / "s.json",
    )
    assert code == 2
    assert payload["error"]["code"] == "eltdx.config"
    assert "白名单" in payload["error"]["message"]


def test_missing_eltdx_reports_dependency_error(monkeypatch, data_root, tmp_path) -> None:
    def boom(**kwargs):
        raise EltdxDependencyError("未安装 eltdx", detail={"requirement": "eltdx==3.3.7"})

    monkeypatch.setattr(f10_cli, "open_source", boom)
    code, payload = run_cli(data_root, "sync", "--codes", "SSE.600000", report=tmp_path / "s.json")
    assert code == 3
    assert payload["error"]["code"] == "eltdx.dependency"


def test_input_mode_still_works_and_is_labelled(data_root, tmp_path) -> None:
    code, payload = run_cli(
        data_root, "sync", "--input", str(fixture_path("f10_profile_sample.json")), report=tmp_path / "s.json"
    )
    assert code == 0
    assert payload["mode"] == "input"
    assert payload["counts"]["added"] == 1
