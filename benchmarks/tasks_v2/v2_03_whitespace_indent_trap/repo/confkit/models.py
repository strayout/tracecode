"""Data models for parsed configuration blocks and documents."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class SectionBlock:
    """Named configuration section ([section])."""

    name: str
    values: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class OverrideBlock:
    """Named override block ([override:target])."""

    target: str
    values: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class IncludeBlock:
    """Include directive block ([include:label])."""

    label: str
    options: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class ConfigDocument:
    """Parsed top-level configuration document."""

    sections: dict[str, SectionBlock] = field(default_factory=dict)
    overrides: list[OverrideBlock] = field(default_factory=list)
    includes: list[IncludeBlock] = field(default_factory=list)
