"""Visible tests for cronsched."""

from datetime import datetime

from cronsched import iter_runs, next_run, parse_cron


def test_step_ranges_inclusive_end_and_start_slash_step():
    c = parse_cron("0-10/2 10/6 * * 5-7")
    assert c.minute.sorted_values() == [0, 2, 4, 6, 8, 10]
    assert c.hour.sorted_values() == [10, 16, 22]
    assert c.dow.sorted_values() == [0, 5, 6]


def test_dom_and_dow_both_restricted_use_or_semantics():
    # 15th of month OR every Monday at 09:00
    # In June 2026: June 1 is Monday, June 8 is Monday, June 15 is Monday, June 22 is Monday
    # In July 2026: July 6 (Mon), July 13 (Mon), July 15 (Wed -> matches DOM!), July 20 (Mon)
    runs = iter_runs("0 9 15 * 1", datetime(2026, 7, 1, 0, 0), 4)
    assert runs == [
        datetime(2026, 7, 6, 9, 0),
        datetime(2026, 7, 13, 9, 0),
        datetime(2026, 7, 15, 9, 0),
        datetime(2026, 7, 20, 9, 0),
    ]


def test_leap_day_feb_29_scheduling():
    # 2025 is not a leap year; next Feb 29 is 2028
    nxt = next_run("0 0 29 2 *", datetime(2025, 3, 1, 0, 0))
    assert nxt == datetime(2028, 2, 29, 0, 0)
