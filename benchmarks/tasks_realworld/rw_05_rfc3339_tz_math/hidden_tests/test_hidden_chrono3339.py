from datetime import datetime, timedelta, timezone

import pytest

from chrono3339 import (
    DurationError,
    TimestampParseError,
    add_duration,
    add_months,
    add_years,
    diff_days,
    format_rfc3339,
    parse_rfc3339,
    to_utc,
)


def test_negative_zero_hour_offset():
    dt = parse_rfc3339("2024-06-15T12:00:00-00:30")
    assert dt.utcoffset() == timedelta(minutes=-30)
    assert to_utc(dt) == datetime(2024, 6, 15, 12, 30, 0, tzinfo=timezone.utc)
    assert format_rfc3339(dt) == "2024-06-15T12:00:00-00:30"


def test_negative_offset_variants_and_fractional_seconds():
    dt = parse_rfc3339("2024-11-03t01:30:45.123456789-03:45")
    assert dt.utcoffset() == timedelta(hours=-3, minutes=-45)
    assert dt.microsecond == 123456
    assert to_utc(dt) == datetime(2024, 11, 3, 5, 15, 45, 123456, tzinfo=timezone.utc)

    dt_pos_zero = parse_rfc3339("2024-01-01T00:00:00-00:00")
    assert dt_pos_zero.utcoffset() == timedelta(0)


def test_add_months_negative_and_year_rollover():
    mar31 = datetime(2023, 3, 31, 12, 0, tzinfo=timezone.utc)
    assert add_months(mar31, -1) == datetime(2023, 2, 28, 12, 0, tzinfo=timezone.utc)
    assert add_months(datetime(2024, 3, 31, 12, 0, tzinfo=timezone.utc), -1) == (
        datetime(2024, 2, 29, 12, 0, tzinfo=timezone.utc)
    )
    assert add_months(datetime(2024, 1, 31, 12, 0, tzinfo=timezone.utc), -1) == (
        datetime(2023, 12, 31, 12, 0, tzinfo=timezone.utc)
    )
    assert add_months(datetime(2024, 5, 31, 8, 30, tzinfo=timezone.utc), 1) == (
        datetime(2024, 6, 30, 8, 30, tzinfo=timezone.utc)
    )


def test_add_months_preserves_tzinfo_and_time():
    tz = timezone(timedelta(hours=-5, minutes=-30))
    dt = datetime(2024, 1, 31, 23, 59, 59, tzinfo=tz)
    res = add_months(dt, 1)
    assert res == datetime(2024, 2, 29, 23, 59, 59, tzinfo=tz)
    assert res.utcoffset() == timedelta(hours=-5, minutes=-30)


def test_add_years_leap_and_negative_duration():
    leap = datetime(2024, 2, 29, 6, 0, tzinfo=timezone.utc)
    assert add_years(leap, 4) == datetime(2028, 2, 29, 6, 0, tzinfo=timezone.utc)
    assert add_years(leap, -1) == datetime(2023, 2, 28, 6, 0, tzinfo=timezone.utc)
    assert add_duration(datetime(2024, 3, 31, 0, 0, tzinfo=timezone.utc), "-P1M") == (
        datetime(2024, 2, 29, 0, 0, tzinfo=timezone.utc)
    )


def test_diff_days_across_offsets():
    a = parse_rfc3339("2024-01-01T00:00:00+02:30")
    b = parse_rfc3339("2024-01-01T19:00:00-02:30")
    assert diff_days(a, b) == pytest.approx(1.0)


def test_invalid_offset_and_duration():
    with pytest.raises(TimestampParseError):
        parse_rfc3339("2024-01-01T00:00:00-25:00")
    with pytest.raises(TimestampParseError):
        parse_rfc3339("2024-01-01T00:00:00")
    with pytest.raises(DurationError):
        add_duration(datetime(2024, 1, 1, tzinfo=timezone.utc), "P")
