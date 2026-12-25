"""Exception classes for qengine."""


class QueryError(Exception):
    """Base exception for query processing errors."""


class LexError(QueryError):
    """Raised when SQL tokenization fails."""


class ParseError(QueryError):
    """Raised when SQL parsing fails."""


class PlanError(QueryError):
    """Raised when logical/physical query planning fails."""


class ExecError(QueryError):
    """Raised when query execution fails."""
