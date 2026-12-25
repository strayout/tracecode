import pytest

from scheduler.intervals import intervals_overlap, merge_intervals, validate_interval
from scheduler.planner import find_conflicts, total_busy_hours


def test_unsorted_and_non_adjacent_conflicts():
    bookings = [
        ("c", (13, 14)),
        ("a", (9, 12)),
        ("b", (14, 16)),
        ("d", (11, 15)),
    ]
    assert find_conflicts(bookings) == [("a", "d"), ("b", "d"), ("c", "d")]


def test_overlap_symmetry_and_containment():
    assert intervals_overlap((1, 10), (3, 5)) is True
    assert intervals_overlap((3, 5), (1, 10)) is True
    assert intervals_overlap((5, 6), (1, 5)) is False


def test_merge_overlapping_unsorted():
    assert merge_intervals([(5, 8), (1, 4), (4, 6)]) == [(1, 4), (4, 8)]
    assert merge_intervals([(5, 8), (1, 4), (4, 6)], merge_adjacent=True) == [(1, 8)]


def test_invalid_interval_raises():
    with pytest.raises(ValueError):
        validate_interval((5, 5))
    with pytest.raises(ValueError):
        validate_interval((6, 5))


def test_total_busy_hours_with_duplicates():
    assert total_busy_hours([(8, 10), (8, 10), (10, 12)]) == 4
