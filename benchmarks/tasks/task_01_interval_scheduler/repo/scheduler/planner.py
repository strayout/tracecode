from __future__ import annotations

from scheduler.intervals import Interval, intervals_overlap, merge_intervals


def find_conflicts(bookings: list[tuple[str, Interval]]) -> list[tuple[str, str]]:
    """Return sorted list of conflicting booking name pairs."""
    conflicts: list[tuple[str, str]] = []
    for i in range(len(bookings) - 1):
        name_a, iv_a = bookings[i]
        name_b, iv_b = bookings[i + 1]
        if intervals_overlap(iv_a, iv_b):
            pair = (name_a, name_b) if name_a <= name_b else (name_b, name_a)
            conflicts.append(pair)
    return sorted(conflicts)


def total_busy_hours(intervals: list[Interval]) -> int:
    merged = merge_intervals(intervals, merge_adjacent=False)
    return sum(end - start for start, end in merged)
