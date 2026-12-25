"""Exception types for nethttp."""


class NetHTTPError(ValueError):
    """Base exception for URL and header parsing errors."""


class InvalidURLError(NetHTTPError):
    """Raised when a URL cannot be parsed or violates structural constraints."""


class InvalidHeaderError(NetHTTPError):
    """Raised when an HTTP header block or header line is malformed."""
