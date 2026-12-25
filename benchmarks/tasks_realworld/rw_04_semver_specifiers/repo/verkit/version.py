"""SemVer 2.0 version parsing and precedence comparison."""

from __future__ import annotations

from dataclasses import dataclass
from functools import total_ordering
import re

from .errors import InvalidVersionError

_SEMVER_RE = re.compile(
    r"^(?P<major>0|[1-9]\d*)"
    r"\.(?P<minor>0|[1-9]\d*)"
    r"\.(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<prerelease>[0-9A-Za-z\-]+(?:\.[0-9A-Za-z\-]+)*))?"
    r"(?:\+(?P<build>[0-9A-Za-z\-]+(?:\.[0-9A-Za-z\-]+)*))?$"
)


def _validate_prerelease(parts: tuple[str, ...], raw: str) -> None:
    for ident in parts:
        if ident.isdigit() and len(ident) > 1 and ident.startswith("0"):
            raise InvalidVersionError(
                f"Numeric prerelease identifier has leading zero in {raw!r}"
            )


def _compare_prerelease(left: tuple[str, ...], right: tuple[str, ...]) -> int:
    if left == right:
        return 0
    if not left:
        return 1
    if not right:
        return -1
    if left < right:
        return -1
    return 1


@total_ordering
@dataclass(frozen=True)
class Version:
    """Parsed SemVer 2.0 version with precedence comparison."""

    major: int
    minor: int
    patch: int
    prerelease: tuple[str, ...] = ()
    build: tuple[str, ...] = ()

    @property
    def is_prerelease(self) -> bool:
        return bool(self.prerelease)

    @property
    def release(self) -> tuple[int, int, int]:
        return (self.major, self.minor, self.patch)

    @property
    def base_version(self) -> "Version":
        return Version(self.major, self.minor, self.patch)

    def __str__(self) -> str:
        core = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            core += "-" + ".".join(self.prerelease)
        if self.build:
            core += "+" + ".".join(self.build)
        return core

    def _compare(self, other: object) -> int:
        if not isinstance(other, Version):
            return NotImplemented
        if self.release != other.release:
            return -1 if self.release < other.release else 1
        return _compare_prerelease(self.prerelease, other.prerelease)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._compare(other) == 0

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._compare(other) < 0

    def __hash__(self) -> int:
        return hash((self.release, self.prerelease))


def parse_version(raw: str) -> Version:
    """Parse a SemVer 2.0 string into a Version object."""
    if not isinstance(raw, str):
        raise InvalidVersionError(f"Expected string version, got {type(raw).__name__}")
    text = raw.strip()
    if text.startswith("v") and len(text) > 1 and text[1].isdigit():
        text = text[1:]
    match = _SEMVER_RE.match(text)
    if not match:
        raise InvalidVersionError(f"Invalid SemVer version: {raw!r}")

    major = int(match.group("major"))
    minor = int(match.group("minor"))
    patch = int(match.group("patch"))
    pre_str = match.group("prerelease")
    build_str = match.group("build")

    prerelease = tuple(pre_str.split(".")) if pre_str else ()
    if prerelease:
        _validate_prerelease(prerelease, raw)
    build = tuple(build_str.split(".")) if build_str else ()

    return Version(major=major, minor=minor, patch=patch, prerelease=prerelease, build=build)
