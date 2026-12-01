"""市场与代码映射契约。"""

from __future__ import annotations

import pytest

from wtpy.apps.EltdxCommon import (
    DISABLED_MARKETS,
    ENABLED_MARKETS,
    ERROR_CODES,
    EltdxCodeError,
    EltdxError,
    EltdxMarketError,
    MARKET_TO_WT_EXCHANGE,
    WT_EXCHANGE_TO_MARKET,
    normalize_code,
    normalize_market,
    split_full_code,
    to_eltdx_full_code,
    to_wt_exchange,
    to_wt_full_code,
)


@pytest.mark.parametrize("value, expected", [("sh", "sh"), ("SH", "sh"), (" sZ ", "sz"), ("SSE", "sh"), ("SZSE", "sz"), ("bj", "bj"), ("BSE", "bj")])
def test_normalize_market_accepts_upstream_and_wt_spellings(value, expected):
    assert normalize_market(value) == expected


@pytest.mark.parametrize("value", ["", "  ", "hk", "SHH", None, 1, True, ["sh"]])
def test_normalize_market_rejects_unknown(value):
    with pytest.raises(EltdxMarketError) as excinfo:
        normalize_market(value)
    assert excinfo.value.code == "eltdx.market"


def test_market_maps_are_bijective_and_frozen():
    assert MARKET_TO_WT_EXCHANGE == {"sh": "SSE", "sz": "SZSE", "bj": "BSE"}
    assert WT_EXCHANGE_TO_MARKET == {"SSE": "sh", "SZSE": "sz", "BSE": "bj"}
    assert ENABLED_MARKETS == ("sh", "sz")
    assert DISABLED_MARKETS == ("bj",)


@pytest.mark.parametrize("value, expected", [("600000", "600000"), (600000, "600000"), (" 000001 ", "000001")])
def test_normalize_code_accepts_six_digits(value, expected):
    assert normalize_code(value) == expected


@pytest.mark.parametrize("value", ["60000", "6000000", "abcdef", "600000.0", "", None, True, 600000.5])
def test_normalize_code_rejects_invalid(value):
    with pytest.raises(EltdxCodeError):
        normalize_code(value)


@pytest.mark.parametrize(
    "full_code, expected",
    [
        ("sh600000", ("sh", "600000")),
        ("SH600000", ("sh", "600000")),
        ("sz000001", ("sz", "000001")),
        ("SSE.600000", ("sh", "600000")),
        ("SZSE.000001", ("sz", "000001")),
        ("600000.SH", ("sh", "600000")),
        ("000001.szse", ("sz", "000001")),
        ("bj.430047", ("bj", "430047")),
    ],
)
def test_split_full_code_supported_forms(full_code, expected):
    assert split_full_code(full_code) == expected


@pytest.mark.parametrize("full_code", ["600000", "", "sh60000", "sh6000000", "600000.SH.1", None, 600000])
def test_split_full_code_rejects_ambiguous_or_invalid(full_code):
    with pytest.raises(EltdxCodeError):
        split_full_code(full_code)


def test_bare_six_digit_code_is_rejected_not_guessed():
    with pytest.raises(EltdxCodeError) as excinfo:
        split_full_code("600000")
    assert excinfo.value.code == "eltdx.code"


def test_to_wt_exchange_opens_only_validated_markets():
    assert to_wt_exchange("sh") == "SSE"
    assert to_wt_exchange("SZSE") == "SZSE"
    with pytest.raises(EltdxMarketError):
        to_wt_exchange("bj")
    assert to_wt_exchange("bj", allow_bj=True) == "BSE"


def test_full_code_round_trip():
    assert to_eltdx_full_code("SH", "600000") == "sh600000"
    assert to_wt_full_code("sh", "600000") == "SSE.600000"
    assert split_full_code(to_wt_full_code("sz", "000001")) == ("sz", "000001")


def test_error_codes_are_declared_in_registry():
    for exc_type in (
        EltdxError,
        EltdxMarketError,
        EltdxCodeError,
    ):
        assert exc_type.code in ERROR_CODES


def test_error_as_dict_contains_code_message_detail():
    exc = EltdxCodeError("bad", detail={"value": "x"})
    payload = exc.as_dict()
    assert payload["code"] == "eltdx.code"
    assert payload["message"] == "bad"
    assert payload["detail"] == {"value": "x"}
