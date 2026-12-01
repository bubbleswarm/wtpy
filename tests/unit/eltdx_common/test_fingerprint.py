"""内容指纹与精确去重契约。"""

from __future__ import annotations

import copy

import pytest

from wtpy.apps.EltdxCommon import (
    FINGERPRINT_FIELDS,
    EltdxCodeError,
    content_fingerprint,
    quote_fingerprint,
)


def test_fingerprint_fields_are_frozen():
    assert FINGERPRINT_FIELDS == ("full_code", "action_date", "update_time_raw", "active", "last_price", "total_hand", "amount")


def test_identical_records_share_fingerprint(quote_refresh, session_date):
    first = quote_fingerprint(quote_refresh["records"][0], session_date=session_date)
    duplicate = quote_fingerprint(quote_refresh["records"][2], session_date=session_date)
    assert first == duplicate
    assert len(first) == 64


def test_same_second_change_gets_distinct_fingerprint(quote_refresh, session_date):
    base = quote_fingerprint(quote_refresh["records"][0], session_date=session_date)
    changed = quote_fingerprint(quote_refresh["records"][3], session_date=session_date)
    assert base != changed


def test_fingerprint_depends_on_session_date(quote_refresh, session_date):
    base = quote_fingerprint(quote_refresh["records"][0], session_date=session_date)
    next_day = quote_fingerprint(quote_refresh["records"][0], session_date=session_date + 1)
    assert base != next_day


def test_fingerprint_is_key_order_independent(quote_refresh, session_date):
    record = quote_refresh["records"][0]
    reordered = dict(reversed(list(record.items())))
    assert quote_fingerprint(record, session_date=session_date) == quote_fingerprint(reordered, session_date=session_date)


def test_fingerprint_accepts_full_code_only(session_date):
    record = {
        "full_code": "sh600000",
        "update_time_raw": 93001,
        "active": 4712,
        "last_price": 11.10,
        "total_hand": 929043,
        "amount": 1031951488.0,
    }
    fingerprint = quote_fingerprint(record, session_date=session_date)
    assert len(fingerprint) == 64


def test_fingerprint_rejects_inconsistent_identity(quote_refresh, session_date):
    record = copy.deepcopy(quote_refresh["records"][0])
    record["full_code"] = "sz600000"
    with pytest.raises(EltdxCodeError):
        quote_fingerprint(record, session_date=session_date)


def test_content_fingerprint_field_projection():
    payload = {"a": 1, "b": 2}
    assert content_fingerprint(payload, fields=["a"]) == content_fingerprint({"a": 1})
    with pytest.raises(Exception):
        content_fingerprint([1, 2, 3], fields=["a"])
