"""Exception hierarchy for unified diff parsing and patching."""

from __future__ import annotations


class PatchError(Exception):
    """Base error for unified diff operations."""


class PatchParseError(PatchError):
    """Raised when a unified diff text is malformed."""


class PatchApplyError(PatchError):
    """Raised when a parsed patch cannot be cleanly applied to target text."""
