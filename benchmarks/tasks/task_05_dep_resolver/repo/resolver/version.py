"""Semantic version parsing and comparison."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Tuple

from resolver.errors import InvalidVersionError

_VERSION_RE = re.compile(
    r"^(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)


@dataclass(frozen=True)
class Version:
    """Represents a semantic version ``MAJOR.MINOR.PATCH[-PRERELEASE]``."""

    major: int
    minor: int
    patch: int
    prerelease: Tuple[str, ...] = ()

    @classmethod
    def parse(cls, raw: str) -> "Version":
        """Parse a version string into a Version instance."""
        text = raw.strip()
        match = _VERSION_RE.match(text)
        if not match:
            raise InvalidVersionError(f"Invalid semantic version: {raw!r}")
        pre_str = match.group("pre")
        pre_parts = tuple(pre_str.split(".")) if pre_str else ()
        return cls(
            major=int(match.group("major")),
            minor=int(match.group("minor")),
            patch=int(match.group("patch")),
            prerelease=pre_parts,
        )

    def _sort_key(self) -> Tuple[str, str, str, int, Tuple[str, ...]]:
        """Build a comparison key for ordering Version instances."""
        is_pre = 1 if self.prerelease else 0
        return (str(self.major), str(self.minor), str(self.patch), is_pre, self.prerelease)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._sort_key() < other._sort_key()

    def __le__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._sort_key() <= other._sort_key()

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._sort_key() > other._sort_key()

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._sort_key() >= other._sort_key()

    def __str__(self) -> str:
        base = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            return f"{base}-{'.'.join(self.prerelease)}"
        return base

    def __repr__(self) -> str:
        return f"Version({str(self)!r})"
