"""夹具清单与脱敏约束。"""

from __future__ import annotations

import json
import os
import re

import pytest

from wtpy.apps.EltdxCommon import (
    ELTDX_COMMIT_PIN,
    ELTDX_VERSION_PIN,
    EltdxAdjustmentError,
    EltdxError,
    is_wt_representable,
    load_adjustment_factors,
    quote_to_tick_fields,
    sha256_file,
    wt_multiplicative_series,
)
from wtpy.apps.EltdxConfig import HISTORY_PERIOD_MAP

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_FORBIDDEN_KEYS = {"password", "passwd", "token", "secret", "cookie", "authorization", "api_key", "session_id"}


def _walk_keys(payload):
    if isinstance(payload, dict):
        for key, value in payload.items():
            yield str(key)
            yield from _walk_keys(value)
    elif isinstance(payload, list):
        for item in payload:
            yield from _walk_keys(item)


def test_manifest_pins_upstream_and_is_synthetic(manifest):
    assert manifest["schema"] == "eltdx.fixtures.v1"
    assert manifest["synthetic"] is True
    assert manifest["pin"] == {"eltdx_version": ELTDX_VERSION_PIN, "commit": ELTDX_COMMIT_PIN}


def test_every_fixture_matches_pinned_sha256(fixtures_dir, manifest):
    seen = set()
    for entry in manifest["fixtures"]:
        path = os.path.join(fixtures_dir, entry["file"])
        assert os.path.isfile(path), entry["file"]
        assert sha256_file(path) == entry["sha256"], entry["file"]
        assert os.path.getsize(path) == entry["size_bytes"], entry["file"]
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        assert payload.get("synthetic") is True
        seen.add(entry["name"])
    assert len(seen) == len(manifest["fixtures"])


def test_manifest_kinds_cover_required_datasets(manifest):
    kinds = {entry["kind"] for entry in manifest["fixtures"]}
    assert {
        "quote_refresh",
        "quote_snapshot",
        "history_bars",
        "f10_profile",
        "f10_financial",
        "f10_dividend",
        "f10_theme",
        "f10_announcement",
        "f10_attachment",
        "adj_factor",
        "adj_factor_event",
    } <= kinds


def test_fixtures_are_desensitized(manifest):
    fixtures_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), "tests", "fixtures", "eltdx")
    for entry in manifest["fixtures"]:
        path = os.path.join(fixtures_dir, entry["file"])
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        lowered = {key.lower() for key in _walk_keys(payload)}
        assert not (lowered & _FORBIDDEN_KEYS), entry["file"]
        text = json.dumps(payload, ensure_ascii=False).lower()
        assert "example.invalid" in text or "http" not in text, entry["file"]


def test_quote_fixtures_map_without_error(quote_refresh, quote_snapshot, session_date):
    for record in quote_refresh["records"]:
        fields = quote_to_tick_fields(record, session_date=session_date)
        assert fields["exchg"] in ("SSE", "SZSE")
        assert fields["action_time"] > 0
    for record in quote_snapshot["records"]:
        fields = quote_to_tick_fields(record, session_date=session_date)
        assert fields["pre_close"] > 0


def test_bars_fixture_matches_frozen_wt_mapping(bars_blocks):
    for block in bars_blocks["blocks"]:
        assert block["period"] in HISTORY_PERIOD_MAP
        wt_period = HISTORY_PERIOD_MAP[block["period"]]
        assert wt_period in ("m1", "m5", "d")
        for bar in block["bars"]:
            expected = bar["expected"]
            if block["period"] == "day":
                assert bar["bar_time"] == 0
                assert expected["date"] == bar["trade_date"]
                assert expected["time"] == 0
            else:
                assert bar["bar_time"] % 100 == 0, "分钟线 bar_time 秒位必须为 0"
                assert expected["date"] == 19900101
                assert expected["time"] == bar["bar_time"] // 100
            assert expected["vol"] == bar["volume_hand"] * 100.0
            assert expected["money"] == bar["amount"]
            assert bar["low"] <= bar["close"] <= bar["high"]


def test_f10_fixtures_have_business_keys(fixtures_dir):
    expected_keys = {
        "f10_profile_sample.json": ("security",),
        "f10_financial_sample.json": ("security", "report_date", "report_type"),
        "f10_dividend_sample.json": ("security", "ex_date", "plan_key"),
        "f10_theme_sample.json": ("security", "theme_code"),
        "f10_announcement_sample.json": ("security", "announce_date", "url"),
        "f10_attachment_index_sample.json": ("sha256",),
        "adj_factor_sample.json": ("security", "trade_date"),
    }
    for filename, keys in expected_keys.items():
        with open(os.path.join(fixtures_dir, filename), "r", encoding="utf-8") as handle:
            records = json.load(handle)["records"]
        assert records, filename
        seen = set()
        for record in records:
            for key in keys:
                assert key in record, (filename, key)
            identity = tuple(record[key] for key in keys)
            assert identity not in seen, (filename, identity)
            seen.add(identity)
            if "security" in record:
                assert re.match(r"^(SSE|SZSE)\.\d{6}$", record["security"]), record["security"]
            if "factor" in record:
                assert record["factor"] > 0
            if "sha256" in record:
                assert _HEX64.match(record["sha256"]), record["sha256"]
            if "rel_path" in record:
                assert not os.path.isabs(record["rel_path"])


def test_legacy_single_factor_fixture_is_marked_deprecated(manifest):
    legacy = [entry for entry in manifest["fixtures"] if entry["kind"] == "adj_factor"]
    assert len(legacy) == 1
    assert legacy[0].get("deprecated") is True
    assert legacy[0].get("legacy") is True


def test_adj_factor_event_fixture_covers_both_eligibility_cases(fixtures_dir):
    with open(os.path.join(fixtures_dir, "adj_factor_event_sample.json"), "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    assert payload["schema"] == "eltdx.adj_factor_event.v1"
    response_by_security = {item["security"]: item for item in payload["responses"]}
    assert set(response_by_security) == {"SSE.600000", "SZSE.000001"}

    pure_bonus = load_adjustment_factors(response_by_security["SSE.600000"])
    assert [item.event_date for item in pure_bonus] == [20000706, 20060512, 20070718]
    assert all(item.hfq_offset == 0.0 for item in pure_bonus)
    assert is_wt_representable(pure_bonus) is True
    dates, factors = wt_multiplicative_series(pure_bonus, security="SSE.600000")
    assert dates == [20000706, 20060512, 20070718]
    assert factors == [1.0, 1.5, 1.95]

    cash_dividend = load_adjustment_factors(response_by_security["SZSE.000001"])
    assert is_wt_representable(cash_dividend) is False
    with pytest.raises(EltdxAdjustmentError) as excinfo:
        wt_multiplicative_series(cash_dividend, security="SZSE.000001")
    assert excinfo.value.detail["reason"] == "offset_not_representable"
    assert excinfo.value.detail["event_dates"] == [20260716]


def test_announcement_attachments_reference_index(fixtures_dir):
    with open(os.path.join(fixtures_dir, "f10_announcement_sample.json"), "r", encoding="utf-8") as handle:
        announcements = json.load(handle)["records"]
    with open(os.path.join(fixtures_dir, "f10_attachment_index_sample.json"), "r", encoding="utf-8") as handle:
        index = {record["sha256"]: record for record in json.load(handle)["records"]}
    for announcement in announcements:
        for attachment in announcement.get("attachments", []):
            assert attachment["sha256"] in index
            assert index[attachment["sha256"]]["rel_path"] == attachment["rel_path"]
