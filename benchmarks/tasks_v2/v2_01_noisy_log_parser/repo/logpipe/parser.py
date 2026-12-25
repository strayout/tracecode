"""Streaming parser for structured log lines with multiline stack traces."""

from __future__ import annotations

import re
from typing import Iterable

from logpipe.models import LogEvent
from logpipe.timestamps import parse_iso_timestamp, to_epoch_ms

HEADER_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|z|[+-]\d{2}:?\d{2})?)"
    r"\s+(?P<level>TRACE|DEBUG|INFO|WARN|WARNING|ERROR|CRITICAL|FATAL)"
    r"\s+\[(?P<service>[^\]]+)\]"
    r"\s*(?P<message>.*)$"
)

CONTINUATION_PREFIXES = (
    "Traceback (most recent call last):",
    "Caused by:",
    "File ",
    "at ",
    "... ",
)

LEVEL_NORMALIZATION = {
    "WARNING": "WARN",
    "FATAL": "CRITICAL",
}


def _is_continuation_line(line: str) -> bool:
    """Return True if a raw log line looks like a stack trace continuation."""
    if not line:
        return False
    if line[0] in (" ", "\t"):
        return True
    stripped = line.lstrip()
    return any(stripped.startswith(prefix) for prefix in CONTINUATION_PREFIXES)


class LogStreamParser:
    """Incremental line parser that attaches multiline tracebacks to headers."""

    def __init__(self, strict: bool = False) -> None:
        self.strict = strict
        self._current_header: dict[str, object] | None = None
        self._continuation_lines: list[str] = []
        self._line_counter = 0

    def _build_event(self, header: dict[str, object], extra_lines: list[str]) -> LogEvent:
        raw_ts = str(header["raw_ts"])
        dt_utc = parse_iso_timestamp(raw_ts)
        level_raw = str(header["level"]).upper()
        level = LEVEL_NORMALIZATION.get(level_raw, level_raw)
        return LogEvent(
            timestamp_utc=dt_utc,
            epoch_ms=to_epoch_ms(dt_utc),
            level=level,
            service=str(header["service"]).strip(),
            message=str(header["message"]).rstrip("\r\n"),
            raw_timestamp=raw_ts,
            traceback="\n".join(extra_lines),
            line_no=int(header["line_no"]),
        )

    def feed(self, raw_line: str) -> list[LogEvent]:
        """Consume a single line and emit any completed LogEvent instances."""
        self._line_counter += 1
        line = raw_line.rstrip("\r\n")
        if not line.strip():
            return []

        match = HEADER_RE.match(line)
        if match:
            emitted: list[LogEvent] = []
            if self._current_header is not None:
                emitted.append(self._build_event(self._current_header, self._continuation_lines))
            self._current_header = {
                "raw_ts": match.group("ts"),
                "level": match.group("level"),
                "service": match.group("service"),
                "message": match.group("message"),
                "line_no": self._line_counter,
            }
            self._continuation_lines = []
            return emitted

        if self._current_header is not None and _is_continuation_line(line):
            self._continuation_lines.append(line)
            return []

        if self._current_header is not None and line.strip():
            # Allow final exception summary lines such as "ValueError: bad payload".
            if re.match(r"^[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception)\b", line.strip()):
                self._continuation_lines.append(line)
                return []

        if self.strict:
            raise ValueError(f"Unrecognized log line {self._line_counter}: {line!r}")
        return []

    def flush(self) -> list[LogEvent]:
        """Flush any buffered event at end-of-stream."""
        if self._current_header is None:
            return []
        header = self._current_header
        self._current_header = None
        self._continuation_lines = []
        return [self._build_event(header, self._continuation_lines)]


def parse_lines(lines: Iterable[str], strict: bool = False) -> list[LogEvent]:
    """Parse an iterable of raw log lines into normalized LogEvent records."""
    parser = LogStreamParser(strict=strict)
    events: list[LogEvent] = []
    for line in lines:
        events.extend(parser.feed(line))
    events.extend(parser.flush())
    return events
