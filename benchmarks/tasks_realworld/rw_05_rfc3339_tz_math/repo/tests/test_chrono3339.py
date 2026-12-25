from datetime import datetime, timedelta, timezone

import pytest

from chrono3339 import (
    TimestampParseError,
    add_duration,
    add_months,
    add_years,
    format_rfc3339,
    parse_rfc3339,
    to_utc,
)


def test_parse_utc_and_positive_half_hour_offset():
    dt_z = parse_rfc3339("2024-06-15T12:00:00Z")
    assert dt_z.utcoffset() == timedelta(0)

    dt_pos = parse_rfc3339("2024-06-15T12:00:00+05:30")
    assert dt_pos.utcoffset() == timedelta(hours=5, minutes=30)
    assert to_utc(dt_pos) == datetime(2024, 6, 15, 6, 30, 0, tzinfo=timezone.utc)


def test_parse_negative_fractional_hour_offset():
    dt = parse_rfc3339("2024-06-15T12:00:00-05:30")
    assert dt.utcoffset() == timedelta(hours=-5, minutes=-30)
    assert to_utc(dt) == datetime(2024, 6, 15, 17, 30, 0, tzinfo=timezone.utc)
    assert format_rfc3339(dt, use_z=False) == "2024-06-15T12:00:00-05:30"


def test_add_months_clamps_end_of_month():
    jan31_2023 = datetime(2023, 1, 31, 9, 0, tzinfo=timezone.utc)
    assert add_months(jan31_2023, 1) == datetime(2023, 2, 28, 9, 0, tzinfo=timezone.utc)

    jan31_2024 = datetime(2024, 1, 31, 9, 0, tzinfo=timezone.utc)
    assert add_months(jan31_2024, 1) == datetime(2024, 2, 29, 9, 0, tzinfo=timezone.utc)


def test_add_years_and_duration():
    leap = datetime(2024, 2, 29, 10, 0, tzinfo=timezone.utc)
    assert add_years(leap, 1) == datetime(2025, 2, 28, 10, 0, tzinfo=timezone.utc)
    assert add_duration(datetime(2024, 1, 31, 0, 0, tzinfo=timezone.utc), "P1MT2H") == (
        datetime(2024, 2, 29, 2, 0, tzinfo=timezone.utc)
    )


def test_invalid_timestamp():
    with pytest.raises(TimestampParseError):
        parse_rfc3339("2024-02-30T10:00:00Z")
