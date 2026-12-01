"""K 线映射契约：周期、bar_time、日期与量额换算。"""

from __future__ import annotations

import copy

import pytest

from wtpy.WtCoreDefs import WTSBarStruct

from wtpy.apps.EltdxCommon import (
    BAR_FIELDS,
    BAR_PERIOD_MAP,
    MINUTE_BAR_BASE_DATE,
    EltdxRecordError,
    EltdxTimeError,
    bar_to_wt_fields,
)
from wtpy.apps.EltdxConfig import HISTORY_PERIOD_MAP


def test_bar_fields_match_native_abi():
    assert BAR_FIELDS == tuple(name for name, _ctype in WTSBarStruct._fields_)


def test_period_map_is_single_definition():
    assert BAR_PERIOD_MAP == {"1m": "m1", "5m": "m5", "day": "d"}
    assert HISTORY_PERIOD_MAP is BAR_PERIOD_MAP


def test_fixture_bars_match_frozen_mapping(bars_blocks):
    for block in bars_blocks["blocks"]:
        for bar in block["bars"]:
            fields = bar_to_wt_fields(block["period"], bar)
            assert set(fields) == set(BAR_FIELDS)
            assert fields["date"] == bar["expected"]["date"]
            assert fields["time"] == bar["expected"]["time"]
            assert fields["vol"] == bar["expected"]["vol"]
            assert fields["money"] == bar["expected"]["money"]
            assert fields["settle"] == 0.0
            assert fields["hold"] == 0.0
            assert fields["diff"] == 0.0
            assert fields["reserve"] == 0


def test_minute_bar_uses_1990_base_and_plain_hhmm(bars_blocks):
    block = bars_blocks["blocks"][0]
    fields = bar_to_wt_fields(block["period"], block["bars"][0])
    assert fields["date"] == MINUTE_BAR_BASE_DATE
    assert fields["time"] == 931
    assert fields["vol"] == block["bars"][0]["volume_hand"] * 100.0


def test_day_bar_uses_trade_date_and_zero_time(bars_blocks):
    block = bars_blocks["blocks"][2]
    fields = bar_to_wt_fields(block["period"], block["bars"][0])
    assert fields["date"] == block["bars"][0]["trade_date"]
    assert fields["time"] == 0


def test_wt_period_alias_is_accepted(bars_blocks):
    bar = bars_blocks["blocks"][0]["bars"][0]
    assert bar_to_wt_fields("m1", bar)["time"] == 931


@pytest.mark.parametrize("period", ["1d", "60m", "", None, 5])
def test_unknown_period_is_rejected(period, bars_blocks):
    bar = bars_blocks["blocks"][0]["bars"][0]
    with pytest.raises(EltdxRecordError):
        bar_to_wt_fields(period, bar)


@pytest.mark.parametrize("bar_time", [93101, 93159, -100, "0931", None])
def test_minute_bar_time_must_be_second_aligned(bar_time, bars_blocks):
    bar = copy.deepcopy(bars_blocks["blocks"][0]["bars"][0])
    if bar_time is None:
        bar.pop("bar_time")
    else:
        bar["bar_time"] = bar_time
    with pytest.raises((EltdxRecordError, EltdxTimeError)):
        bar_to_wt_fields("1m", bar)


def test_lot_size_scales_volume_once(bars_blocks):
    bar = bars_blocks["blocks"][2]["bars"][0]
    fields = bar_to_wt_fields("day", bar, lot_size=10.0)
    assert fields["vol"] == bar["volume_hand"] * 10.0
    assert fields["money"] == bar["amount"]


def test_invalid_bar_values_are_rejected(bars_blocks):
    bar = copy.deepcopy(bars_blocks["blocks"][2]["bars"][0])
    bar["trade_date"] = 20261332
    with pytest.raises(EltdxTimeError):
        bar_to_wt_fields("day", bar)
    for field, value in (("open", -1.0), ("high", float("nan")), ("amount", None)):
        broken = copy.deepcopy(bars_blocks["blocks"][2]["bars"][0])
        if value is None:
            broken.pop(field)
        else:
            broken[field] = value
        with pytest.raises(EltdxRecordError):
            bar_to_wt_fields("day", broken)
