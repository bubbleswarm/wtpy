"""复权系数契约：仿射对保存、选择规则、WT 乘法通道可得性与精确复权。"""

from __future__ import annotations

import copy

import pytest

from wtpy.apps.EltdxCommon import (
    ADJUSTMENT_MODES,
    ADJUSTMENT_ZERO_TOLERANCE,
    WT_ADJ_FACTOR_BASE_DATE,
    AdjustmentFactor,
    EltdxAdjustmentError,
    EltdxError,
    ERROR_CODES,
    adjusted_bar_fields,
    adjusted_price,
    coefficients_for_bar,
    is_wt_representable,
    load_adjustment_factors,
    parse_adjustment_factor,
    wt_multiplicative_series,
)


def _series(adj_events, security):
    for response in adj_events["responses"]:
        if response["security"] == security:
            return load_adjustment_factors(response)
    raise AssertionError(security)


def test_adjustment_error_code_is_registered():
    assert EltdxAdjustmentError.code == "eltdx.adj"
    assert "eltdx.adj" in ERROR_CODES
    assert issubclass(EltdxAdjustmentError, EltdxError)
    assert ADJUSTMENT_MODES == ("qfq", "hfq")
    assert WT_ADJ_FACTOR_BASE_DATE == 19900101


def test_parse_upstream_response_keeps_all_four_coefficients(adj_events):
    factors = _series(adj_events, "SSE.600000")
    assert len(factors) == 3
    assert [item.event_date for item in factors] == [20000706, 20060512, 20070718]
    first = factors[0]
    assert first.event_time == 150000
    assert (first.qfq_scale, first.qfq_offset, first.hfq_scale, first.hfq_offset) == (1.0, 0.0, 1.0, 0.0)
    assert first.as_dict() == {
        "event_date": 20000706,
        "event_time": 150000,
        "qfq_scale": 1.0,
        "qfq_offset": 0.0,
        "hfq_scale": 1.0,
        "hfq_offset": 0.0,
    }
    cash = _series(adj_events, "SZSE.000001")[1]
    assert cash.hfq_offset == 0.35
    assert cash.qfq_offset == -0.35


def test_missing_offset_is_rejected_not_defaulted_to_zero(adj_events):
    record = copy.deepcopy(adj_events["responses"][1]["items"][1])
    record.pop("hfq_offset")
    with pytest.raises(EltdxAdjustmentError) as excinfo:
        parse_adjustment_factor(record)
    assert excinfo.value.detail["reason"] == "offset_missing"
    assert excinfo.value.detail["field"] == "hfq_offset"


@pytest.mark.parametrize(
    "field, key",
    [("qfq_scale", "qfq_scale"), ("qfq_offset", "qfq_offset"), ("hfq_scale", "hfq_scale"), ("event_date", "date")],
)
def test_missing_required_fields_are_rejected(adj_events, field, key):
    record = copy.deepcopy(adj_events["responses"][0]["items"][0])
    record.pop(key)
    with pytest.raises(EltdxAdjustmentError):
        parse_adjustment_factor(record)


@pytest.mark.parametrize("field, value", [("qfq_scale", 0.0), ("hfq_scale", -1.0), ("hfq_offset", float("nan")), ("qfq_offset", None)])
def test_invalid_coefficients_are_rejected(adj_events, field, value):
    record = copy.deepcopy(adj_events["responses"][0]["items"][0])
    record[field] = value
    with pytest.raises(EltdxAdjustmentError):
        parse_adjustment_factor(record)


def test_duplicate_event_dates_are_rejected(adj_events):
    items = adj_events["responses"][0]["items"]
    payload = {"items": [items[0], copy.deepcopy(items[0])]}
    with pytest.raises(EltdxAdjustmentError) as excinfo:
        load_adjustment_factors(payload)
    assert excinfo.value.detail["reason"] == "duplicate_event_date"


def test_coefficients_follow_upstream_selection_table(adj_events):
    factors = _series(adj_events, "SSE.600000")
    # 后复权：最后一条 event_date <= bar_date；没有则 (1, 0)
    assert coefficients_for_bar(factors, 20000705, "hfq") == (1.0, 0.0)
    assert coefficients_for_bar(factors, 20000706, "hfq") == (1.0, 0.0)
    assert coefficients_for_bar(factors, 20060511, "hfq") == (1.0, 0.0)
    assert coefficients_for_bar(factors, 20060512, "hfq") == (1.5, 0.0)
    assert coefficients_for_bar(factors, 20991231, "hfq") == (1.95, 0.0)
    # 前复权：第一条 event_date > bar_date；没有则 (1, 0)
    assert coefficients_for_bar(factors, 20000705, "qfq") == (1.0, 0.0)
    assert coefficients_for_bar(factors, 20000706, "qfq") == (0.6666666666666666, 0.0)
    assert coefficients_for_bar(factors, 20070717, "qfq") == (0.5128205128205128, 0.0)
    assert coefficients_for_bar(factors, 20070718, "qfq") == (1.0, 0.0)
    assert coefficients_for_bar(factors, 20261127, "qfq") == (1.0, 0.0)


def test_coefficients_keep_offset_for_cash_dividend(adj_events):
    factors = _series(adj_events, "SZSE.000001")
    assert coefficients_for_bar(factors, 20260715, "hfq") == (1.0, 0.0)
    assert coefficients_for_bar(factors, 20260716, "hfq") == (1.0, 0.35)
    assert coefficients_for_bar(factors, 20260715, "qfq") == (1.0, -0.35)


def test_invalid_mode_is_rejected(adj_events):
    factors = _series(adj_events, "SSE.600000")
    with pytest.raises(EltdxAdjustmentError) as excinfo:
        coefficients_for_bar(factors, 20261127, "none")
    assert excinfo.value.detail["reason"] == "invalid_mode"


def test_empty_series_falls_back_but_cannot_feed_wt():
    # 上游规则：没有匹配行时用 (1.0, 0.0) 计算价格，这是合法“不复权”。
    assert coefficients_for_bar([], 20261127, "hfq") == (1.0, 0.0)
    assert coefficients_for_bar([], 20261127, "qfq") == (1.0, 0.0)
    # 但 WT 的 load_adj_factors 没有任何可喂因子，必须显式拒绝。
    with pytest.raises(EltdxAdjustmentError) as excinfo:
        wt_multiplicative_series([], security="SSE.600000")
    assert excinfo.value.detail["reason"] == "no_events"


def test_adjusted_price_rounds_to_two_decimals():
    assert adjusted_price(10.0, 1.2, -5.0) == 7.0
    assert adjusted_price(10.0, 0.8333333333333334, 4.166666666666667) == 12.5
    assert adjusted_price(9.31, 1.0, 0.0) == 9.31
    assert adjusted_price(8.92, 1.0, 0.35) == 9.27
    with pytest.raises(EltdxError):
        adjusted_price(-1.0, 1.0, 0.0)


def test_wt_multiplicative_series_only_for_zero_offsets(adj_events):
    dates, values = wt_multiplicative_series(_series(adj_events, "SSE.600000"), security="SSE.600000")
    assert dates == [20000706, 20060512, 20070718]
    assert values == [1.0, 1.5, 1.95]
    assert is_wt_representable(_series(adj_events, "SSE.600000")) is True


def test_wt_multiplicative_series_refuses_nonzero_offset(adj_events):
    factors = _series(adj_events, "SZSE.000001")
    assert is_wt_representable(factors) is False
    with pytest.raises(EltdxAdjustmentError) as excinfo:
        wt_multiplicative_series(factors, security="SZSE.000001")
    assert excinfo.value.detail["reason"] == "offset_not_representable"
    assert excinfo.value.detail["event_dates"] == [20260716]
    assert excinfo.value.detail["security"] == "SZSE.000001"


def test_zero_tolerance_boundary():
    tiny = AdjustmentFactor(event_date=20260101, qfq_scale=1.0, qfq_offset=0.0, hfq_scale=1.0, hfq_offset=ADJUSTMENT_ZERO_TOLERANCE / 2)
    assert is_wt_representable([tiny]) is True
    assert wt_multiplicative_series([tiny])[0] == [20260101]
    visible = AdjustmentFactor(event_date=20260101, qfq_scale=1.0, qfq_offset=0.0, hfq_scale=1.0, hfq_offset=ADJUSTMENT_ZERO_TOLERANCE * 10)
    assert is_wt_representable([visible]) is False
    with pytest.raises(EltdxAdjustmentError):
        wt_multiplicative_series([visible])


def test_adjusted_bar_fields_keep_volume_money_and_identity(adj_events):
    bar = {"date": 19900101, "reserve": 0, "time": 931, "open": 10.0, "high": 11.0, "low": 9.5, "close": 10.5, "settle": 0.0, "money": 1344000.0, "vol": 120000.0, "hold": 0.0, "diff": 0.0}
    factors = _series(adj_events, "SSE.600000")
    adjusted = adjusted_bar_fields(bar, factors, mode="hfq", trade_date=20060512)
    assert adjusted["open"] == 15.0
    assert adjusted["high"] == 16.5
    assert adjusted["low"] == 14.25
    assert adjusted["close"] == 15.75
    for key in ("date", "time", "reserve", "settle", "money", "vol", "hold", "diff"):
        assert adjusted[key] == bar[key]
    assert bar["open"] == 10.0  # 不修改入参


def test_adjusted_bar_fields_applies_qfq_offset(adj_events):
    bar = {"date": 19900101, "time": 931, "open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0, "money": 1.0, "vol": 1.0}
    factors = _series(adj_events, "SZSE.000001")
    adjusted = adjusted_bar_fields(bar, factors, mode="qfq", trade_date=20260715)
    assert adjusted["close"] == 9.65
    assert adjusted["money"] == 1.0
