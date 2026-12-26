"""Hidden regression and edge-case tests for cronsched."""

from datetime import datetime
import pytest

from cronsched import CronFieldError, ScheduleExhaustedError, iter_runs, next_run, parse_cron


def test_century_non_leap_year_2100_leap_day_jump():
    # 2096 is leap, 2100 is NOT leap, 2104 IS leap (8-year gap!)
    nxt = next_run("30 14 29 2 *", datetime(2096, 2, 29, 14, 30))
    assert nxt == datetime(2104, 2, 29, 14, 30)


def test_impossible_date_feb_31_raises_exhausted():
    with pytest.raises(ScheduleExhaustedError):
        next_run("0 0 31 2 *", datetime(2026, 1, 1, 0, 0))


def test_sunday_seven_single_range_step_and_named():
    assert parse_cron("0 0 * * 7").dow.sorted_values() == [0]
    assert parse_cron("0 0 * * 0,7").dow.sorted_values() == [0]
    assert parse_cron("0 0 * * 5-7").dow.sorted_values() == [0, 5, 6]
    assert parse_cron("0 0 * * 1-7/2").dow.sorted_values() == [0, 1, 3, 5]
    assert parse_cron("0 0 * * SUN").dow.sorted_values() == [0]
    # Sunday June 7, 2026
    assert next_run("0 8 * * 7", datetime(2026, 6, 5, 0, 0)) == datetime(2026, 6, 7, 8, 0)


def test_dom_only_and_dow_only_vs_both_restricted():
    # Only DOM restricted (DOW is *) -> only 10th of month
    r_dom = iter_runs("0 12 10 * *", datetime(2026, 1, 1, 0, 0), 2)
    assert r_dom == [datetime(2026, 1, 10, 12, 0), datetime(2026, 2, 10, 12, 0)]

    # Only DOW restricted (DOM is *) -> only Fridays
    # Jan 2026: Jan 2 is Fri, Jan 9 is Fri
    r_dow = iter_runs("0 12 * * FRI", datetime(2026, 1, 1, 0, 0), 2)
    assert r_dow == [datetime(2026, 1, 2, 12, 0), datetime(2026, 1, 9, 12, 0)]

    # Both restricted with step on DOM (*/15 is restricted, NOT bare *) and DOW=SUN
    # DOM: 1, 16, 31; DOW: Sun (Jan 4, 11, 18, 25)
    r_both = iter_runs("0 0 */15 1 0", datetime(2025, 12, 31, 23, 59), 4)
    assert r_both == [
        datetime(2026, 1, 1, 0, 0),
        datetime(2026, 1, 4, 0, 0),
        datetime(2026, 1, 11, 0, 0),
        datetime(2026, 1, 16, 0, 0),
    ]


def test_step_ranges_and_validation_errors():
    c = parse_cron("1-10/2 5/10 1-31/15 JAN-DEC/3 *")
    assert c.minute.sorted_values() == [1, 3, 5, 7, 9]
    assert c.hour.sorted_values() == [5, 15]
    assert c.dom.sorted_values() == [1, 16, 31]
    assert c.month.sorted_values() == [1, 4, 7, 10]

    with pytest.raises(CronFieldError):
        parse_cron("60 * * * *")
    with pytest.raises(CronFieldError):
        parse_cron("*/0 * * * *")
    with pytest.raises(CronFieldError):
        parse_cron("* * * * 8")
