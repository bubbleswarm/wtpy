"""T04: schema v2 adj_factor_event 写入、幂等、verify 与 CLI 离线入口。"""

from __future__ import annotations

import json
import os

import pytest

from wtpy.apps.EltdxCommon import EltdxAdjustmentError
from wtpy.apps.eltdx_f10 import F10Store, verify_database

from _f10_support import run_cli

EVENTS = [
    {
        "security": "SSE.600000",
        "event_date": 20200601,
        "event_time": 150000,
        "qfq_scale": 1.0,
        "qfq_offset": 0.0,
        "hfq_scale": 1.5,
        "hfq_offset": 0.0,
    },
    {
        "security": "SSE.600000",
        "event_date": 20210101,
        "event_time": 150000,
        "qfq_scale": 1.0,
        "qfq_offset": 0.0,
        "hfq_scale": 1.0,
        "hfq_offset": 0.0,
    },
]


def test_event_ingest_is_idempotent_and_content_addressed(store, storage) -> None:
    first = store.ingest_adj_factor_events(EVENTS, source_version="3.3.7")
    assert first["counts"]["added"] == 2
    assert first["dataset"] == "adj_factor_event"
    second = store.ingest_adj_factor_events(EVENTS, source_version="3.3.7")
    assert second["counts"]["duplicate"] == 2

    rows = store.adj_factor_events("SSE.600000")
    assert [row["event_date"] for row in rows] == [20200601, 20210101]
    assert rows[0]["hfq_scale"] == 1.5 and rows[0]["hfq_offset"] == 0.0
    assert rows[0]["content_hash"]
    raw = storage.raw_json_path("adj_factor_event", "SSE.600000", rows[0]["content_hash"])
    assert os.path.isfile(raw)
    with open(raw, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    assert payload["hfq_offset"] == 0.0 and payload["security"] == "SSE.600000"


def test_event_changed_offset_updates_row(store) -> None:
    store.ingest_adj_factor_events(EVENTS)
    changed = [dict(EVENTS[0], hfq_offset=0.5), EVENTS[1]]
    report = store.ingest_adj_factor_events(changed)
    assert report["counts"]["updated"] == 1
    assert report["counts"]["duplicate"] == 1
    rows = store.adj_factor_events("SSE.600000")
    assert rows[0]["hfq_offset"] == 0.5


def test_missing_offset_is_rejected_and_state_recorded(store) -> None:
    broken = {key: value for key, value in EVENTS[0].items() if key != "hfq_offset"}
    with pytest.raises(EltdxAdjustmentError) as info:
        store.ingest_adj_factor_events([broken])
    assert info.value.detail["reason"] == "offset_missing"
    assert store.counts()["adj_factor_event"] == 0
    states = store.ingestion_state("adj_factor_event")
    assert states and states[0]["error_code"] == "eltdx.adj"


def test_verify_reports_loader_availability(store, storage) -> None:
    store.ingest_adj_factor_events(EVENTS)
    result = verify_database(storage)
    assert result["ok"] is True
    assert result["counts"]["adj_factor_event"] == 2
    assert result["loader"]["available"] is True
    assert result["loader"]["nonzero_offset_events"] == 0
    assert result["loader"]["securities"]["SSE.600000"]["representable"] is True

    store.ingest_adj_factor_events([dict(EVENTS[0], hfq_offset=0.15)])
    result = verify_database(storage)
    assert result["ok"] is True  # 非零 offset 是可表达性事实，不是数据损坏
    assert result["loader"]["available"] is False
    assert result["loader"]["reason"] == "offset_not_representable"
    assert result["loader"]["nonzero_offset_events"] == 1
    assert any("load_adj_factors" in warning for warning in result["warnings"])


def test_verify_detects_tampered_event_raw_json(store, storage) -> None:
    store.ingest_adj_factor_events(EVENTS)
    row = store.adj_factor_events("SSE.600000")[0]
    path = storage.raw_json_path("adj_factor_event", "SSE.600000", row["content_hash"])
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"tampered": True}, handle)
    result = verify_database(storage)
    assert result["ok"] is False
    failed = {check["name"] for check in result["checks"] if not check["ok"]}
    assert "adj_factor_event.raw_json" in failed


def test_legacy_marker_and_rows_are_reported(store, storage) -> None:
    store.ingest_adj_factors(
        [{"security": "SSE.600000", "trade_date": 20200102, "factor": 1.0, "source_version": "3.3.7"}]
    )
    result = verify_database(storage)
    assert result["counts"]["adj_factor"] == 1
    assert result["loader"]["legacy_rows"] == 1
    assert result["loader"]["available"] is False
    assert any("遗留" in warning for warning in result["warnings"])


def test_cli_input_mode_accepts_adj_event_schema(data_root, tmp_path) -> None:
    document = {"schema": "eltdx.adj_factor_event.v1", "records": EVENTS}
    path = tmp_path / "events.json"
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")

    code, payload = run_cli(data_root, "sync", "--input", str(path), report=tmp_path / "s.json")
    assert code == 0
    assert payload["mode"] == "input"
    assert payload["datasets"] == ["adj_factor_event"]
    assert payload["counts"]["added"] == 2

    code, verified = run_cli(data_root, "verify", report=tmp_path / "v.json")
    assert code == 0
    assert verified["verify"]["loader"]["available"] is True
    assert verified["verify"]["counts"]["adj_factor_event"] == 2
