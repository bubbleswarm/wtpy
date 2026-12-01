"""T04: F10 常用字段 + raw JSON、业务主键、内容哈希与幂等 upsert。"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import pytest

from wtpy.apps.EltdxCommon import (
    EltdxCodeError,
    EltdxConfigError,
    EltdxRecordError,
    canonical_json,
    sha256_file,
    sha256_hex,
)
from wtpy.apps.eltdx_f10 import DATASET_SPECS, record_id_for, verify_database

from _f10_support import F10_FIXTURES, load_fixture


def _profile_records() -> list[dict]:
    return copy.deepcopy(load_fixture("f10_profile_sample.json")["records"])


def _raw_files(root: str) -> list[str]:
    found: list[str] = []
    for base, _dirs, names in os.walk(root):
        found.extend(os.path.join(base, name) for name in names)
    return sorted(found)


def test_profile_row_has_common_fields_hash_and_raw_json(store, storage) -> None:
    report = store.ingest("profile", _profile_records())
    assert report["dataset"] == "profile"
    assert report["counts"]["added"] == 1
    assert report["counts"]["failed"] == 0

    rows = store.fetch("profile")
    assert len(rows) == 1
    row = rows[0]
    assert (row["security"], row["market"], row["code"]) == ("SSE.600000", "sh", "600000")
    assert row["name"] == "示例股份"

    payload = json.loads(row["payload_json"])
    assert payload["main_business"] == "示例主营业务"
    assert canonical_json(payload) == row["payload_json"]
    assert sha256_hex(row["payload_json"]) == row["content_hash"]

    raw_path = store.raw_path("profile", row["security"], row["content_hash"])
    assert os.path.isfile(raw_path)
    assert sha256_file(raw_path) == row["content_hash"]
    with open(raw_path, "r", encoding="utf-8") as handle:
        assert json.load(handle) == payload
    # raw JSON 按内容寻址：raw/<dataset>/<security>/<sha256>.json（证券名由 T01 规范化）。
    parts = Path(raw_path).parts
    assert "raw" in parts and "profile" in parts
    assert Path(raw_path).suffix == ".json"
    assert Path(raw_path).stem == row["content_hash"]
    assert raw_path.startswith(storage.raw_dir)


def test_resync_same_payload_is_duplicate_not_second_row(store) -> None:
    first = store.ingest("profile", _profile_records())
    row_before = store.fetch("profile")[0]
    second = store.ingest("profile", _profile_records())
    row_after = store.fetch("profile")[0]

    assert first["counts"]["added"] == 1
    assert second["counts"]["added"] == 0
    assert second["counts"]["duplicate"] == 1
    assert second["counts"]["updated"] == 0
    assert len(store.fetch("profile")) == 1
    assert row_after["updated_ts"] == row_before["updated_ts"]
    assert row_after["content_hash"] == row_before["content_hash"]


def test_changed_payload_updates_row_and_keeps_both_raw_files(store) -> None:
    records = _profile_records()
    store.ingest("profile", records)
    before = store.fetch("profile")[0]

    changed = copy.deepcopy(records)
    changed[0]["payload"]["main_business"] = "更新后的主营业务"
    changed[0]["name"] = "示例股份(更名)"
    report = store.ingest("profile", changed)
    after = store.fetch("profile")[0]

    assert report["counts"]["updated"] == 1
    assert len(store.fetch("profile")) == 1
    assert after["content_hash"] != before["content_hash"]
    assert after["name"] == "示例股份(更名)"
    assert after["updated_ts"] >= before["updated_ts"]
    assert os.path.isfile(store.raw_path("profile", after["security"], before["content_hash"]))
    assert os.path.isfile(store.raw_path("profile", after["security"], after["content_hash"]))


def test_every_dataset_ingests_and_verifies(store, storage) -> None:
    expected: dict[str, int] = {}
    for dataset, filename in F10_FIXTURES.items():
        records = copy.deepcopy(load_fixture(filename)["records"])
        report = store.ingest(dataset, records)
        expected[DATASET_SPECS[dataset].table] = len(records)
        assert report["counts"]["added"] == len(records)
        assert report["counts"]["failed"] == 0

    counts = store.counts()
    for table, total in expected.items():
        assert counts[table] == total

    result = verify_database(storage)
    assert result["ok"] is True, result["checks"]
    for dataset in F10_FIXTURES:
        assert result["counts"][dataset] == len(load_fixture(F10_FIXTURES[dataset])["records"])
    assert result["raw"]["missing"] == 0


def test_financial_business_key_is_derived_and_stable(store) -> None:
    records = copy.deepcopy(load_fixture("f10_financial_sample.json")["records"])
    store.ingest("financial", records)
    row = store.fetch("financial")[0]
    key = (row["security"], row["report_date"], row["report_type"])
    assert row["financial_id"] == record_id_for("financial", key)

    # 同一业务主键、不同 payload：必须更新同一行而不是新增。
    records[0]["payload"] = dict(records[0].get("payload") or {}, revised=True)
    report = store.ingest("financial", records)
    assert report["counts"]["added"] == 0
    assert report["counts"]["updated"] == 1
    assert len(store.fetch("financial")) == len(records)


def test_ingestion_state_records_success(store) -> None:
    store.ingest("profile", _profile_records(), cursor="2026-11-27T00:00:00Z")
    states = store.ingestion_state("profile")
    assert states, "ingestion_state 应记录成功写入"
    state = states[0]
    assert state["dataset"] == "profile"
    assert state["error_code"] is None
    assert state["last_success_ts"] is not None
    assert state["cursor"] == "2026-11-27T00:00:00Z"


def test_mark_failure_then_success_clears_error(store) -> None:
    store.mark_failure("profile", "SSE.600000", "eltdx.network")
    failed = store.ingestion_state("profile")[0]
    assert failed["error_code"] == "eltdx.network"
    assert failed["last_success_ts"] is None
    assert failed["last_attempt_ts"] is not None

    store.ingest("profile", _profile_records())
    recovered = store.ingestion_state("profile")[0]
    assert recovered["error_code"] is None
    assert recovered["last_success_ts"] is not None


def test_invalid_record_rolls_back_whole_document(store, storage) -> None:
    good = _profile_records()[0]
    bad = dict(good, security="600000")  # 裸六位代码必须被拒绝，禁止猜市场
    with pytest.raises((EltdxRecordError, EltdxCodeError)):
        store.ingest("profile", [good, bad])

    assert store.counts()["f10_profile"] == 0
    assert _raw_files(storage.raw_dir) == []
    # 整篇回滚，但失败要落到 ingestion_state，便于运维定位。
    states = store.ingestion_state("profile")
    assert len(states) == 1
    assert states[0]["error_code"]
    assert states[0]["last_success_ts"] is None


def test_unknown_dataset_is_rejected(store) -> None:
    with pytest.raises(EltdxConfigError):
        store.ingest("not-a-dataset", [])
