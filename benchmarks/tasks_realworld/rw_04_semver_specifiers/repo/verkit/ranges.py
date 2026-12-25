"""High-level version selection and sorting helpers."""

from __future__ import annotations

from typing import Iterable, Optional

from .specifier import SpecifierSet, filter_versions
from .version import Version, parse_version


def sort_versions(
    versions: Iterable[Version | str],
    reverse: bool = False,
) -> list[Version]:
    """Sort versions according to SemVer 2.0 precedence rules."""
    parsed = [parse_version(v) if isinstance(v, str) else v for v in versions]
    return sorted(parsed, reverse=reverse)


def best_match(
    versions: Iterable[Version | str],
    spec: str | SpecifierSet,
    include_prereleases: bool = False,
) -> Optional[Version]:
    """Return the highest version matching spec, or None if no match exists."""
    matches = filter_versions(versions, spec, include_prereleases=include_prereleases)
    return matches[-1] if matches else None


def highest_compatible(
    versions: Iterable[Version | str],
    baseline: Version | str,
) -> Optional[Version]:
    """Return the highest version caret-compatible with baseline."""
    base = parse_version(baseline) if isinstance(baseline, str) else baseline
    return best_match(versions, f"^{base}")
