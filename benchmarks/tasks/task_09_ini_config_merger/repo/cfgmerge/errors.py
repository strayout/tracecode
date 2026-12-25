"""Exception hierarchy for cfgmerge."""

from __future__ import annotations


class ConfigError(Exception):
    """Base error raised for configuration parsing, merging, or resolution failures."""


class ConfigSyntaxError(ConfigError):
    """Raised when an INI document has malformed syntax."""


class MissingReferenceError(ConfigError):
    """Raised when an interpolation reference points to an undefined key."""


class CircularReferenceError(ConfigError):
    """Raised when interpolation references form a cycle."""
