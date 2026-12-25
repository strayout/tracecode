"""Exception classes for verkit."""


class VerkitError(ValueError):
    """Base exception for version and specifier errors."""


class InvalidVersionError(VerkitError):
    """Raised when a string is not a valid SemVer 2.0 version."""


class InvalidSpecifierError(VerkitError):
    """Raised when a specifier expression cannot be parsed."""
