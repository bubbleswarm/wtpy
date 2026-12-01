"""数量单位契约：手 -> 股/份/张，绝不重复乘除。"""

from __future__ import annotations

import copy

import pytest

from wtpy.apps.EltdxCommon import (
    LOT_SIZE_RULES,
    EltdxRecordError,
    EltdxUnitError,
    hand_to_shares,
    quote_to_tick_fields,
    resolve_instrument_lot_size,
    resolve_lot_size,
)


def test_lot_size_rules_are_explicit():
    assert LOT_SIZE_RULES == {"stock": 100.0, "etf": 100.0, "convertible_bond": 10.0}


@pytest.mark.parametrize("sec_type, expected", [("stock", 100.0), ("etf", 100.0), ("convertible_bond", 10.0), ("STOCK ", 100.0)])
def test_resolve_lot_size_by_instrument(sec_type, expected):
    assert resolve_lot_size(sec_type) == expected


def test_resolve_lot_size_requires_instrument_when_unknown():
    with pytest.raises(EltdxUnitError):
        resolve_lot_size(None)
    with pytest.raises(EltdxUnitError):
        resolve_lot_size("index")


def test_override_precedence_full_code_then_wildcard():
    overrides = {"SSE.600000": 50.0, "*": 200.0}
    assert resolve_lot_size("stock", overrides=overrides, full_code="SSE.600000") == 50.0
    assert resolve_lot_size("stock", overrides=overrides, full_code="sh600000") == 50.0
    assert resolve_lot_size("stock", overrides=overrides, full_code="SSE.601398") == 200.0


def test_explicit_lot_size_wins_and_is_validated():
    assert resolve_instrument_lot_size("stock", lot_size=10.0) == 10.0
    with pytest.raises(EltdxRecordError):
        resolve_instrument_lot_size("stock", lot_size=0)


def test_convertible_bond_requires_opt_in():
    with pytest.raises(EltdxUnitError):
        resolve_instrument_lot_size("convertible_bond")
    assert resolve_instrument_lot_size("convertible_bond", allow_convertible_bond=True) == 10.0


def test_hand_to_shares_multiplies_once():
    assert hand_to_shares(1200, 100.0) == 120000.0
    assert hand_to_shares(0, 100.0) == 0.0
    with pytest.raises(EltdxRecordError):
        hand_to_shares(-1, 100.0)
    with pytest.raises(EltdxRecordError):
        hand_to_shares(1, 0)


def test_quote_mapping_applies_lot_size_exactly_once(quote_refresh, session_date):
    record = quote_refresh["records"][0]
    fields = quote_to_tick_fields(record, session_date=session_date, lot_size=100.0)
    assert fields["total_volume"] == record["total_hand"] * 100.0
    assert fields["volume"] == record["current_hand"] * 100.0
    assert fields["total_turnover"] == record["amount"]
    assert fields["bid_qty_0"] == record["buy_levels"][0]["volume"] * 100.0
    assert fields["ask_qty_0"] == record["sell_levels"][0]["volume"] * 100.0

    doubled = quote_to_tick_fields(record, session_date=session_date, lot_size=200.0)
    assert doubled["total_volume"] == fields["total_volume"] * 2.0


def test_quote_mapping_rejects_unknown_instrument_without_sec_type(quote_refresh, session_date):
    record = copy.deepcopy(quote_refresh["records"][0])
    with pytest.raises(EltdxUnitError):
        quote_to_tick_fields(record, session_date=session_date, sec_type=None)


def test_quote_mapping_convertible_bond_gate(quote_refresh, session_date):
    record = copy.deepcopy(quote_refresh["records"][0])
    with pytest.raises(EltdxUnitError):
        quote_to_tick_fields(record, session_date=session_date, sec_type="convertible_bond")
    fields = quote_to_tick_fields(
        record,
        session_date=session_date,
        sec_type="convertible_bond",
        allow_convertible_bond=True,
    )
    assert fields["total_volume"] == record["total_hand"] * 10.0
