"""五档、uProcFlag 与 WTSTickStruct 字段映射契约。"""

from __future__ import annotations

import copy

import pytest

from wtpy.WtCoreDefs import WTSTickStruct

from wtpy.apps.EltdxCommon import (
    BID_PRICE_FIELDS,
    BID_QTY_FIELDS,
    DEFAULT_PROC_FLAG,
    PROC_FLAG_RAW,
    PROC_FLAG_SLICE,
    TICK_FIELDS,
    WRITE_LEVEL_SLOTS,
    EltdxCodeError,
    EltdxMarketError,
    EltdxRecordError,
    pad_levels,
    quote_to_tick_fields,
)


def test_tick_fields_match_native_abi_order():
    assert TICK_FIELDS == tuple(name for name, _ctype in WTSTickStruct._fields_)
    assert len(TICK_FIELDS) == 62
    assert TICK_FIELDS[:2] == ("exchg", "code")


def test_proc_flag_contract_is_snapshot_slice():
    assert DEFAULT_PROC_FLAG == 1
    assert PROC_FLAG_SLICE == 1
    assert PROC_FLAG_RAW == 0


def test_pad_levels_fills_zero_without_nan():
    padded = pad_levels([11.1], [100.0], [11.2], [200.0])
    assert padded["bid_prices"][0] == 11.1
    assert padded["bid_prices"][1:] == (0.0,) * 9
    assert padded["ask_quantities"][0] == 200.0
    assert all(value == padded["bid_prices"][0] or value == 0.0 for value in padded["bid_prices"])
    with pytest.raises(EltdxRecordError):
        pad_levels(list(range(WRITE_LEVEL_SLOTS + 1)))


def test_quote_refresh_maps_five_levels_and_scales_hands(quote_refresh, session_date):
    record = quote_refresh["records"][0]
    fields = quote_to_tick_fields(record, session_date=session_date)
    assert set(fields) == set(TICK_FIELDS)
    assert fields["exchg"] == "SSE"
    assert fields["code"] == "600000"
    assert fields["price"] == 11.10
    assert fields["open"] == 11.20
    assert fields["high"] == 11.22
    assert fields["low"] == 11.07
    assert fields["pre_close"] == 11.11
    assert fields["total_volume"] == 929043 * 100.0
    assert fields["volume"] == 1200 * 100.0
    assert fields["total_turnover"] == 1031951488.0
    assert fields["action_time"] == 93001000
    assert fields["action_date"] == session_date
    assert fields["trading_date"] == session_date
    assert fields["reserve"] == 0
    for name in ("settle_price", "upper_limit", "lower_limit", "turn_over", "open_interest", "diff_interest", "pre_settle", "pre_interest"):
        assert fields[name] == 0.0, name
    for index, level in enumerate(record["buy_levels"]):
        assert fields["bid_price_%d" % index] == level["price"]
        assert fields["bid_qty_%d" % index] == level["volume"] * 100.0
    for index, level in enumerate(record["sell_levels"]):
        assert fields["ask_price_%d" % index] == level["price"]
        assert fields["ask_qty_%d" % index] == level["volume"] * 100.0
    for index in range(5, WRITE_LEVEL_SLOTS):
        assert fields[BID_PRICE_FIELDS[index]] == 0.0
        assert fields[BID_QTY_FIELDS[index]] == 0.0


def test_single_level_snapshot_pads_other_levels(quote_snapshot, session_date):
    record = quote_snapshot["records"][0]
    fields = quote_to_tick_fields(record, session_date=session_date)
    assert fields["exchg"] == "SZSE"
    assert fields["pre_close"] == 11.11
    assert fields["bid_price_0"] == 11.10
    assert fields["ask_price_0"] == 11.11
    assert fields["bid_price_1"] == 0.0
    assert fields["ask_price_1"] == 0.0


def test_suspended_record_maps_zero_but_keeps_pre_close(quote_refresh, session_date):
    record = quote_refresh["records"][4]
    fields = quote_to_tick_fields(record, session_date=session_date)
    assert fields["price"] == 0.0
    assert fields["total_volume"] == 0.0
    assert fields["volume"] == 0.0
    assert fields["pre_close"] == 9.50
    assert all(fields[name] == 0.0 for name in BID_PRICE_FIELDS)


def test_more_than_five_levels_is_rejected(quote_refresh, session_date):
    record = copy.deepcopy(quote_refresh["records"][0])
    record["buy_levels"] = record["buy_levels"] * 2
    with pytest.raises(EltdxRecordError):
        quote_to_tick_fields(record, session_date=session_date)


@pytest.mark.parametrize(
    "mutate, expected_code",
    [
        (lambda item: item.__setitem__("last_price", -1.0), EltdxRecordError),
        (lambda item: item.__setitem__("last_price", float("nan")), EltdxRecordError),
        (lambda item: item.__setitem__("total_hand", -5), EltdxRecordError),
        (lambda item: item.pop("amount"), EltdxRecordError),
        (lambda item: item.pop("current_hand"), EltdxRecordError),
        (lambda item: item.__setitem__("full_code", "sz600000"), EltdxCodeError),
        (lambda item: item.pop("last_close_price"), EltdxRecordError),
        (lambda item: item.__setitem__("update_time_raw", 235959), Exception),
    ],
)
def test_invalid_records_are_rejected_not_half_pushed(quote_refresh, session_date, mutate, expected_code):
    record = copy.deepcopy(quote_refresh["records"][0])
    mutate(record)
    with pytest.raises(expected_code):
        quote_to_tick_fields(record, session_date=session_date)


def test_disabled_market_rejected_but_allowed_when_explicit(quote_refresh, session_date):
    record = copy.deepcopy(quote_refresh["records"][0])
    record["exchange"] = "bj"
    record["code"] = "430047"
    record["full_code"] = "bj430047"
    with pytest.raises(EltdxMarketError):
        quote_to_tick_fields(record, session_date=session_date)
    fields = quote_to_tick_fields(record, session_date=session_date, allow_bj=True)
    assert fields["exchg"] == "BSE"
    assert fields["code"] == "430047"
