"""日期与时间契约：HHMMSS、HHMMSSmmm、会话交易日。"""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from wtpy.apps.EltdxCommon import (
    SESSION_TIME_MAX,
    SESSION_TIME_MIN,
    SHANGHAI_TZ,
    EltdxTimeError,
    action_time_from_raw,
    normalize_trade_date,
    parse_hhmmss,
    resolve_action_dates,
    today_shanghai,
)


@pytest.mark.parametrize(
    "raw, expected",
    [
        (93001, (9, 30, 1)),
        ("93001", (9, 30, 1)),
        ("093001", (9, 30, 1)),
        ("09:30:01", (9, 30, 1)),
        ("150000", (15, 0, 0)),
        (92500, (9, 25, 0)),
        (0, (0, 0, 0)),
        (float(93001), (9, 30, 1)),
    ],
)
def test_parse_hhmmss_accepts(raw, expected):
    assert parse_hhmmss(raw) == expected


@pytest.mark.parametrize("raw", [None, True, 93001.5, "abc", "0930", "246000", "096000", -1, [93001]])
def test_parse_hhmmss_rejects(raw):
    with pytest.raises(EltdxTimeError):
        parse_hhmmss(raw)


@pytest.mark.parametrize(
    "raw, expected",
    [(93001, 93001000), (150000, 150000000), (92500, 92500000), (0, 0)],
)
def test_action_time_from_raw_uses_hhmmss000(raw, expected):
    assert action_time_from_raw(raw) == expected


@pytest.mark.parametrize("value", [20261127, "20261127", "2026-11-27", "2026/11/27", date(2026, 11, 27), datetime(2026, 11, 27, 15, 0)])
def test_normalize_trade_date_accepts(value):
    assert normalize_trade_date(value) == 20261127


@pytest.mark.parametrize("value", [None, True, 20261332, "2026-13-01", "2026112", 20261127.5, "abcd1234"])
def test_normalize_trade_date_rejects(value):
    with pytest.raises(EltdxTimeError):
        normalize_trade_date(value)


def test_resolve_action_dates_uses_session_date_and_white_session():
    assert resolve_action_dates(93001, 20261127) == (20261127, 20261127)
    assert resolve_action_dates(SESSION_TIME_MIN, 20261127) == (20261127, 20261127)
    assert resolve_action_dates(SESSION_TIME_MAX, 20261127) == (20261127, 20261127)


@pytest.mark.parametrize("raw", [85959, 160001, 235959])
def test_resolve_action_dates_rejects_off_session(raw):
    with pytest.raises(EltdxTimeError):
        resolve_action_dates(raw, 20261127)
    assert resolve_action_dates(raw, 20261127, allow_off_session=True) == (20261127, 20261127)


def test_today_shanghai_handles_utc_cross_midnight():
    assert today_shanghai(datetime(2026, 11, 26, 17, 0, tzinfo=timezone.utc)) == 20261127
    assert today_shanghai(datetime(2026, 11, 27, 0, 30, tzinfo=timezone.utc)) == 20261127
    naive = datetime(2026, 11, 27, 23, 0)
    assert today_shanghai(naive) == 20261127


def test_shanghai_tz_is_fixed_plus_8():
    offset = SHANGHAI_TZ.utcoffset(datetime(2026, 7, 1))
    assert offset is not None and offset.total_seconds() == 8 * 3600
