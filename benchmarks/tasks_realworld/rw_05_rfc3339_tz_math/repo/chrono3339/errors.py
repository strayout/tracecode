"""Exception classes for chrono3339."""


class ChronoError(ValueError):
    """Base exception for timestamp and duration errors."""


class TimestampParseError(ChronoError):
    """Raised when an RFC 3339 timestamp string is malformed."""


class DurationError(ChronoError):
    """Raised when an ISO 8601 duration string is malformed."""
