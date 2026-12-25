from scheduler.intervals import intervals_overlap, merge_intervals
from scheduler.planner import find_conflicts, total_busy_hours


def test_adjacent_intervals_do_not_overlap():
    assert intervals_overlap((9, 10), (10, 11)) is False
    assert intervals_overlap((9, 11), (10, 12)) is True


def test_merge_respects_adjacent_flag():
    assert merge_intervals([(9, 10), (10, 11)], merge_adjacent=False) == [(9, 10), (10, 11)]
    assert merge_intervals([(9, 10), (10, 11)], merge_adjacent=True) == [(9, 11)]


def test_find_conflicts_back_to_back():
    bookings = [("a", (9, 10)), ("b", (10, 11))]
    assert find_conflicts(bookings) == []


def test_total_busy_hours():
    assert total_busy_hours([(9, 11), (10, 12), (14, 15)]) == 4
