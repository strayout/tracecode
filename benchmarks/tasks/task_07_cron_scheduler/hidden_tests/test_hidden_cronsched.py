from datetime import datetime

import pytest

from cronsched import CronParseError, JobRegistry, matches, next_run, parse_cron


def test_bounded_step_range_minutes_and_hours():
    expr = parse_cron("10-20/3 8-16/4 * * *")
    assert sorted(expr.minute.values) == [10, 13, 16, 19]
    assert sorted(expr.hour.values) == [8, 12, 16]


def test_start_with_step_without_end_bound():
    expr = parse_cron("5/15 * * * *")
    assert sorted(expr.minute.values) == [5, 20, 35, 50]


def test_wildcard_step():
    expr = parse_cron("*/20 * * * *")
    assert sorted(expr.minute.values) == [0, 20, 40]


def test_invalid_step_raises():
    with pytest.raises(CronParseError):
        parse_cron("*/0 * * * *")
    with pytest.raises(CronParseError):
        parse_cron("10-20/-2 * * * *")


def test_dow_seven_maps_to_sunday_and_range_five_to_seven():
    expr = parse_cron("0 0 * * 5-7")
    assert sorted(expr.day_of_week.values) == [0, 5, 6]
    # 2024-06-09 is Sunday
    assert matches(expr, datetime(2024, 6, 9, 0, 0)) is True


def test_dom_dow_or_semantics_and_single_restriction():
    both = parse_cron("0 12 13 * 5")  # 13th OR Friday
    # 2024-09-10 Tuesday: neither
    assert matches(both, datetime(2024, 9, 10, 12, 0)) is False
    # 2024-09-13 Friday: both
    assert matches(both, datetime(2024, 9, 13, 12, 0)) is True
    # 2024-09-20 Friday: DOW only
    assert matches(both, datetime(2024, 9, 20, 12, 0)) is True
    # 2024-10-13 Sunday: DOM only
    assert matches(both, datetime(2024, 10, 13, 12, 0)) is True

    dom_only = parse_cron("0 12 13 * *")
    assert matches(dom_only, datetime(2024, 9, 20, 12, 0)) is False
    assert matches(dom_only, datetime(2024, 10, 13, 12, 0)) is True

    dow_only = parse_cron("0 12 * * 5")
    assert matches(dow_only, datetime(2024, 9, 20, 12, 0)) is True
    assert matches(dow_only, datetime(2024, 10, 13, 12, 0)) is False


def test_next_run_leap_year_feb_29():
    expr = parse_cron("0 0 29 2 *")
    assert next_run(expr, datetime(2024, 2, 29, 0, 0)) == datetime(2028, 2, 29, 0, 0)
    assert next_run(expr, datetime(2023, 3, 1, 0, 0)) == datetime(2024, 2, 29, 0, 0)
    assert next_run(expr, datetime(2025, 1, 29, 0, 0)) == datetime(2028, 2, 29, 0, 0)


def test_next_run_dom_31_skips_short_months():
    expr = parse_cron("30 6 31 * *")
    assert next_run(expr, datetime(2024, 1, 31, 6, 30)) == datetime(2024, 3, 31, 6, 30)
    assert next_run(expr, datetime(2024, 3, 31, 7, 0)) == datetime(2024, 5, 31, 6, 30)
    expr_apr = parse_cron("0 8 15 4 *")
    assert next_run(expr_apr, datetime(2024, 1, 31, 8, 0)) == datetime(2024, 4, 15, 8, 0)


def test_impossible_schedule_raises_value_error():
    expr = parse_cron("0 0 31 2 *")
    with pytest.raises(ValueError, match="No matching run time found"):
        next_run(expr, datetime(2024, 1, 1, 0, 0), max_years=5)


def test_next_run_with_or_dom_dow_and_registry():
    reg = JobRegistry()
    reg.register("report", "0 9 15 * 5")
    # 2024-06-01 is Saturday; first Friday is 2024-06-07, next is 2024-06-14, then 2024-06-15 (DOM)
    runs = reg.upcoming_runs(datetime(2024, 6, 1, 0, 0), limit=3)
    assert runs == [
        (datetime(2024, 6, 7, 9, 0), "report"),
        (datetime(2024, 6, 14, 9, 0), "report"),
        (datetime(2024, 6, 15, 9, 0), "report"),
    ]
