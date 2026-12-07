"""Tests for the shared trading-hours rule used by both live and backtest."""

import datetime as dt

import pandas as pd
import pytest

from trading_hours import in_trading_window

# Wed 2026-12-02. US/Eastern is UTC-5 in December (standard time).
WEDNESDAY_10AM_ET_IN_UTC = pd.Timestamp("2026-12-02 15:00", tz="UTC")


def test_inside_window():
    assert in_trading_window(WEDNESDAY_10AM_ET_IN_UTC, "09:30", "16:00")


def test_before_window():
    assert not in_trading_window(WEDNESDAY_10AM_ET_IN_UTC, "10:01", "16:00")


def test_after_window():
    assert not in_trading_window(WEDNESDAY_10AM_ET_IN_UTC, "08:00", "09:59")


def test_exactly_at_start_is_inside():
    assert in_trading_window(WEDNESDAY_10AM_ET_IN_UTC, "10:00", "16:00")


def test_exactly_at_end_is_inside():
    assert in_trading_window(WEDNESDAY_10AM_ET_IN_UTC, "09:00", "10:00")


def test_converts_utc_to_eastern_not_compares_raw_utc():
    # 15:00 UTC is 10:00 ET. A buggy version comparing raw UTC would say
    # 15:00 is outside 09:00-11:00 and return False.
    assert in_trading_window(WEDNESDAY_10AM_ET_IN_UTC, "09:00", "11:00")


def test_daylight_saving_time_is_handled():
    # Wed 2026-07-01: Eastern is UTC-4 in summer, so 14:00 UTC is 10:00 ET.
    summer = pd.Timestamp("2026-07-01 14:00", tz="UTC")
    assert in_trading_window(summer, "10:00", "10:00")


@pytest.mark.parametrize("day", ["2026-12-05", "2026-12-06"])  # Sat, Sun
def test_weekends_are_closed_even_in_window(day):
    ts = pd.Timestamp(f"{day} 15:00", tz="UTC")
    assert not in_trading_window(ts, "00:00", "23:59")


def test_utc_saturday_that_is_still_friday_in_eastern_is_open():
    # Sat 02:00 UTC = Fri 21:00 ET. The weekday must be checked in Eastern.
    ts = pd.Timestamp("2026-12-05 02:00", tz="UTC")
    assert in_trading_window(ts, "00:00", "23:59")


def test_works_with_stdlib_datetime_too():
    ts = dt.datetime(2026, 12, 2, 15, 0, tzinfo=dt.timezone.utc)
    assert in_trading_window(ts, "09:30", "16:00")


def test_naive_timestamp_is_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        in_trading_window(pd.Timestamp("2026-12-02 15:00"), "09:30", "16:00")


def test_malformed_time_string_raises():
    with pytest.raises(ValueError):
        in_trading_window(WEDNESDAY_10AM_ET_IN_UTC, "9.30", "16:00")


# --- vectorized mask must agree with the scalar rule ---------------------------

from trading_hours import trading_window_mask  # noqa: E402


@pytest.mark.parametrize(("start", "end"), [("00:00", "23:59"), ("09:30", "16:00"), ("10:00", "10:00")])
def test_mask_matches_scalar_rule_over_two_weeks(start, end):
    # Two weeks of 5-minute candles: weekends, both DST-free boundaries, edges.
    idx = pd.date_range("2026-12-01", "2026-12-15", freq="5min", tz="UTC")
    expected = [in_trading_window(ts, start, end) for ts in idx]
    assert list(trading_window_mask(idx, start, end)) == expected


def test_mask_matches_scalar_rule_across_dst_change():
    idx = pd.date_range("2026-11-01 00:00", "2026-11-02 23:55", freq="5min", tz="UTC")
    expected = [in_trading_window(ts, "09:30", "16:00") for ts in idx]
    assert list(trading_window_mask(idx, "09:30", "16:00")) == expected


def test_mask_rejects_naive_index():
    with pytest.raises(ValueError, match="timezone-aware"):
        trading_window_mask(pd.date_range("2026-12-01", periods=3, freq="5min"), "00:00", "23:59")
