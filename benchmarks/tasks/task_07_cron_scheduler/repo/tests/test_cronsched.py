from datetime import datetime

from cronsched import matches, next_run, parse_cron


def test_basic_hourly_match():
    expr = parse_cron("0 * * * *")
    assert matches(expr, datetime(2024, 5, 10, 14, 0)) is True
    assert matches(expr, datetime(2024, 5, 10, 14, 15)) is False


def test_bounded_step_range():
    expr = parse_cron("10-20/3 * * * *")
    assert sorted(expr.minute.values) == [10, 13, 16, 19]


def test_dom_and_dow_both_restricted_use_or():
    # 2024-06-07 is a Friday (cron DOW=5). DOM=15 does not match, DOW=5 does.
    expr = parse_cron("0 9 15 * 5")
    assert matches(expr, datetime(2024, 6, 7, 9, 0)) is True
    assert matches(expr, datetime(2024, 6, 15, 9, 0)) is True


def test_next_run_across_jan_31():
    expr = parse_cron("0 8 15 2 *")
    assert next_run(expr, datetime(2024, 1, 31, 10, 0)) == datetime(2024, 2, 15, 8, 0)
