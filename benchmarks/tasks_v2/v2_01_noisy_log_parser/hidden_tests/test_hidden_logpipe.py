"""Hidden regression and edge-case tests for logpipe."""

from datetime import timezone
import pytest

from logpipe import (
    LogStreamParser,
    aggregate_events,
    format_utc_iso,
    parse_and_aggregate,
    parse_iso_timestamp,
    parse_lines,
    to_epoch_ms,
)


def test_various_timezone_offsets_and_compact_forms():
    cases = [
        ("2025-03-10T00:00:00Z", "2025-03-10T00:00:00Z"),
        ("2025-03-10T05:30:00+05:30", "2025-03-10T00:00:00Z"),
        ("2025-03-09T20:00:00-04:00", "2025-03-10T00:00:00Z"),
        ("2025-03-10T09:00:00+0900", "2025-03-10T00:00:00Z"),
        ("2025-03-09T20:30:00-0330", "2025-03-10T00:00:00Z"),
        ("2025-03-10T01:00:00+01:00", "2025-03-10T00:00:00Z"),
        ("2025-03-10T00:00:00.250+00:00", "2025-03-10T00:00:00.250Z"),
        ("2025-03-10T00:00:00.5", "2025-03-10T00:00:00.500Z"),
    ]
    for raw, expected in cases:
        dt = parse_iso_timestamp(raw)
        assert dt.tzinfo == timezone.utc
        assert format_utc_iso(dt) == expected


def test_midnight_rollover_epoch_equality():
    a = parse_iso_timestamp("2025-01-01T01:15:30.123+08:00")
    b = parse_iso_timestamp("2024-12-31T17:15:30.123Z")
    c = parse_iso_timestamp("2024-12-31T12:15:30.123-05:00")
    assert to_epoch_ms(a) == to_epoch_ms(b) == to_epoch_ms(c)


def test_invalid_timezone_offset_rejected():
    with pytest.raises(ValueError):
        parse_iso_timestamp("2025-03-10T10:00:00+25:00")
    with pytest.raises(ValueError):
        parse_iso_timestamp("2025-03-10T10:00:00-05:75")


def test_mixed_timezone_chronological_sort_and_buckets():
    lines = [
        "2025-06-01T12:00:00+08:00 INFO [api] second",  # 04:00Z
        "2025-06-01T00:00:00-05:00 INFO [api] third",   # 05:00Z
        "2025-06-01T03:59:59Z WARN [api] first",        # 03:59:59Z
    ]
    report = parse_and_aggregate(lines)
    assert [e.message for e in report.ordered_events] == ["first", "second", "third"]
    assert report.first_event_utc == "2025-06-01T03:59:59Z"
    assert report.last_event_utc == "2025-06-01T05:00:00Z"
    assert report.minute_buckets == {
        "2025-06-01T03:59Z": 1,
        "2025-06-01T04:00Z": 1,
        "2025-06-01T05:00Z": 1,
    }


def test_eof_multiline_java_and_python_traces():
    lines = [
        "2025-04-01T02:00:00+02:00 ERROR [jvm] request failed",
        "Caused by: java.io.IOException: broken pipe",
        "    at com.example.Net.write(Net.java:88)",
        "\tat com.example.Srv.handle(Srv.java:41)",
    ]
    events = parse_lines(lines)
    assert len(events) == 1
    ev = events[0]
    assert format_utc_iso(ev.timestamp_utc) == "2025-04-01T00:00:00Z"
    assert ev.traceback.splitlines() == [
        "Caused by: java.io.IOException: broken pipe",
        "    at com.example.Net.write(Net.java:88)",
        "\tat com.example.Srv.handle(Srv.java:41)",
    ]


def test_multiple_flush_and_reused_parser():
    parser = LogStreamParser()
    assert parser.flush() == []
    parser.feed("2025-04-01T10:00:00+02:00 ERROR [svc] e1")
    parser.feed("  line 1")
    parser.feed("  line 2")
    out1 = parser.flush()
    assert len(out1) == 1
    assert out1[0].traceback == "  line 1\n  line 2"
    assert parser.flush() == []

    # Reuse parser for a second event with no continuation lines.
    parser.feed("2025-04-01T10:01:00+02:00 INFO [svc] ok")
    out2 = parser.flush()
    assert len(out2) == 1
    assert out2[0].traceback == ""


def test_filter_by_epoch_window_after_timezone_fix():
    lines = [
        "2025-05-01T10:00:00+08:00 INFO [a] in-window",   # 02:00Z
        "2025-05-01T02:00:00-05:00 ERROR [a] out-window", # 07:00Z
        "2025-05-01T02:05:00Z ERROR [a] in-window-2",     # 02:05Z
    ]
    start_ms = to_epoch_ms(parse_iso_timestamp("2025-05-01T01:59:00Z"))
    end_ms = to_epoch_ms(parse_iso_timestamp("2025-05-01T02:10:00Z"))
    report = aggregate_events(
        parse_lines(lines),
        start_epoch_ms=start_ms,
        end_epoch_ms=end_ms,
    )
    assert [e.message for e in report.ordered_events] == ["in-window", "in-window-2"]
    assert report.error_count == 1
    assert report.error_rate == 0.5
