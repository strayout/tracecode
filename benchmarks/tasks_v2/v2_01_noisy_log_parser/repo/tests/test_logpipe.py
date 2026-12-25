"""Visible tests for logpipe (emits realistic high-volume log dumps on run)."""

from logpipe import (
    LogStreamParser,
    format_utc_iso,
    parse_and_aggregate,
    parse_iso_timestamp,
    parse_lines,
)


def _generate_noisy_production_logs() -> list[str]:
    services = ["auth-gw", "order-api", "billing-svc", "cache-proxy", "worker-pool"]
    lines: list[str] = []
    # Emit ~20,000+ characters of realistic interleaved logs before the assertions.
    for i in range(180):
        svc = services[i % len(services)]
        sec = i % 60
        minute = (i // 60) % 60
        tz = "+08:00" if i % 3 == 0 else ("-05:00" if i % 3 == 1 else "Z")
        hour = 10 if tz == "+08:00" else (21 if tz == "-05:00" else 2)
        level = "WARN" if i % 17 == 0 else "INFO"
        payload = (
            f"request_id=req-{i:06d} trace_id=tr-{i * 97:08x} "
            f"latency_ms={(i * 13) % 420} status=200 region=ap-east-1 "
            f"cache={'HIT' if i % 2 == 0 else 'MISS'} bytes={1024 + (i * 37) % 4096}"
        )
        date_str = "2025-03-09" if tz == "-05:00" else "2025-03-10"
        lines.append(f"{date_str}T{hour:02d}:{minute:02d}:{sec:02d}.{i % 1000:03d}{tz} {level} [{svc}] {payload}")
    lines.extend(
        [
            "2025-03-10T10:05:00+08:00 ERROR [billing-svc] payment timeout on shard-3",
            "Traceback (most recent call last):",
            '  File "/srv/billing/charge.py", line 142, in submit',
            "    resp = gateway.send(payload, timeout=2.0)",
            "TimeoutError: upstream gateway did not reply within 2000ms",
        ]
    )
    return lines


def test_timezone_offset_normalization():
    dt_plus = parse_iso_timestamp("2025-03-10T10:00:00+08:00")
    dt_minus = parse_iso_timestamp("2025-03-10T10:00:00-05:00")
    dt_z = parse_iso_timestamp("2025-03-10T02:00:00Z")

    print("=== DEBUG TRACE: timestamp normalization ===")
    for i in range(60):
        print(
            f"[diag] sample={i:03d} svc=auth-gw "
            f"raw=2025-03-10T10:{i:02d}:00+08:00 expected=2025-03-10T02:{i:02d}:00Z "
            f"status=checking payload=abcdefghijklmnopqrstuvwxyz0123456789"
        )
    assert format_utc_iso(dt_plus) == "2025-03-10T02:00:00Z"
    assert format_utc_iso(dt_minus) == "2025-03-10T15:00:00Z"
    assert dt_plus == dt_z


def test_noisy_stream_preserves_eof_traceback_and_utc_order():
    logs = _generate_noisy_production_logs()
    dump = "\n".join(logs)
    print(f"=== CAPTURED RAW LOG STREAM ({len(dump)} bytes) ===")
    print(dump)

    report = parse_and_aggregate(logs)
    last = report.ordered_events[-1]
    assert last.service == "billing-svc"
    assert "Traceback (most recent call last):" in last.traceback
    assert "TimeoutError: upstream gateway" in last.traceback
    assert report.events_with_traceback == 1
    assert report.last_event_utc == "2025-03-10T02:05:00Z"


def test_streaming_flush_idempotent():
    parser = LogStreamParser()
    assert parser.feed("2025-03-10T08:00:00+08:00 ERROR [api] crash") == []
    assert parser.feed("  at handler.py:19") == []
    flushed = parser.flush()
    assert len(flushed) == 1
    assert flushed[0].traceback == "  at handler.py:19"
    assert format_utc_iso(flushed[0].timestamp_utc) == "2025-03-10T00:00:00Z"
    assert parser.flush() == []


def test_mid_stream_traceback_preserved():
    events = parse_lines(
        [
            "2025-03-10T01:00:00Z ERROR [svc] boom",
            "Traceback (most recent call last):",
            "  File 'a.py', line 1, in <module>",
            "RuntimeError: fail",
            "2025-03-10T01:01:00Z INFO [svc] recovered",
        ]
    )
    assert len(events) == 2
    assert "RuntimeError: fail" in events[0].traceback
    assert events[1].traceback == ""
