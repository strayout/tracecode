from __future__ import annotations

Interval = tuple[int, int]


def validate_interval(interval: Interval) -> Interval:
    start, end = interval
    if start >= end:
        raise ValueError(f"Invalid half-open interval [{start}, {end}): start must be < end.")
    return (start, end)


def intervals_overlap(a: Interval, b: Interval) -> bool:
    """Return True if half-open intervals [a0, a1) and [b0, b1) share positive duration."""
    a_start, a_end = validate_interval(a)
    b_start, b_end = validate_interval(b)
    return a_start <= b_end and b_start <= a_end


def merge_intervals(intervals: list[Interval], *, merge_adjacent: bool = False) -> list[Interval]:
    """Merge overlapping half-open intervals; merge touching ones only if merge_adjacent=True."""
    if not intervals:
        return []
    ordered = sorted(validate_interval(iv) for iv in intervals)
    merged: list[Interval] = [ordered[0]]
    for start, end in ordered[1:]:
        cur_start, cur_end = merged[-1]
        should_merge = start <= cur_end if merge_adjacent else start < cur_end
        if should_merge:
            merged[-1] = (cur_start, max(cur_end, end))
        else:
            merged.append((start, end))
    return merged
