"""Version specifier parsing and matching."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Iterable

from .errors import InvalidSpecifierError
from .version import Version, parse_version

_SPEC_RE = re.compile(r"^(?P<op>==|!=|>=|<=|>|<|~=|~|\^)\s*(?P<ver>.+)$")


@dataclass(frozen=True)
class Specifier:
    """Single version constraint such as >=1.2.0, ~=1.4.2, or ^0.2.3."""

    operator: str
    version: Version

    @classmethod
    def parse(cls, raw: str) -> "Specifier":
        text = raw.strip()
        if not text:
            raise InvalidSpecifierError("Empty specifier")
        match = _SPEC_RE.match(text)
        if not match:
            raise InvalidSpecifierError(f"Invalid specifier syntax: {raw!r}")
        op = match.group("op")
        ver = parse_version(match.group("ver"))
        return cls(operator=op, version=ver)

    def _caret_upper(self) -> Version:
        v = self.version
        return Version(v.major + 1, 0, 0)

    def _tilde_upper(self) -> Version:
        v = self.version
        return Version(v.major, v.minor + 1, 0)

    def contains(self, candidate: Version | str) -> bool:
        ver = parse_version(candidate) if isinstance(candidate, str) else candidate
        op = self.operator
        target = self.version

        if op == "==":
            return ver == target
        if op == "!=":
            return ver != target
        if op == ">=":
            return ver >= target
        if op == "<=":
            return ver <= target
        if op == ">":
            return ver > target
        if op == "<":
            return ver < target
        if op == "^":
            return ver >= target and ver < self._caret_upper()
        if op in ("~=", "~"):
            return ver >= target and ver < self._tilde_upper()
        raise InvalidSpecifierError(f"Unsupported operator: {op!r}")

    def __str__(self) -> str:
        return f"{self.operator}{self.version}"


class SpecifierSet:
    """Conjunction (logical AND) of comma-separated version specifiers."""

    def __init__(self, spec_str: str = ""):
        self.specifiers: tuple[Specifier, ...] = tuple(
            Specifier.parse(part)
            for part in spec_str.split(",")
            if part.strip()
        )

    def contains(
        self,
        candidate: Version | str,
        include_prereleases: bool = False,
    ) -> bool:
        ver = parse_version(candidate) if isinstance(candidate, str) else candidate
        if ver.is_prerelease and not include_prereleases:
            if not any(s.version.is_prerelease for s in self.specifiers):
                return False
        return all(spec.contains(ver) for spec in self.specifiers)

    def __contains__(self, candidate: Version | str) -> bool:
        return self.contains(candidate)

    def __str__(self) -> str:
        return ",".join(str(s) for s in self.specifiers)


def filter_versions(
    versions: Iterable[Version | str],
    spec: str | SpecifierSet,
    include_prereleases: bool = False,
) -> list[Version]:
    """Return versions matching the specifier set in ascending order."""
    spec_set = SpecifierSet(spec) if isinstance(spec, str) else spec
    parsed = [parse_version(v) if isinstance(v, str) else v for v in versions]
    return sorted(
        v for v in parsed if spec_set.contains(v, include_prereleases=include_prereleases)
    )
