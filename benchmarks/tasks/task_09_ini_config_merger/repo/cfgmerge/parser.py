"""INI document model, parser, and serializer."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

from cfgmerge.lexer import lex_ini

DEFAULT_SECTION = "DEFAULT"


@dataclass
class ConfigDocument:
    """In-memory representation of an INI configuration grouped by section."""

    sections: dict[str, dict[str, str]] = field(default_factory=dict)

    def get(self, section: str, key: str, default: str | None = None) -> str | None:
        """Retrieve a key from a section, falling back to DEFAULT if absent."""
        sec = self.sections.get(section)
        if sec is not None and key in sec:
            return sec[key]
        default_sec = self.sections.get(DEFAULT_SECTION)
        if default_sec is not None and key in default_sec:
            return default_sec[key]
        return default

    def section(self, name: str) -> dict[str, str]:
        """Return a shallow copy of the named section mapping."""
        return dict(self.sections.get(name, {}))

    def copy(self) -> ConfigDocument:
        """Return a deep copy of this configuration document."""
        return ConfigDocument(
            sections={name: dict(values) for name, values in self.sections.items()}
        )

    def to_dict(self) -> dict[str, dict[str, str]]:
        """Convert the document to a plain nested dictionary."""
        return {name: dict(values) for name, values in self.sections.items()}

    @classmethod
    def from_mapping(cls, data: Mapping[str, Mapping[str, str]]) -> ConfigDocument:
        """Build a ConfigDocument from a nested mapping."""
        return cls(sections={name: dict(values) for name, values in data.items()})


def parse_ini(text: str) -> ConfigDocument:
    """Parse INI text into a ConfigDocument."""
    sections: dict[str, dict[str, str]] = {}
    current_section = DEFAULT_SECTION

    for tok in lex_ini(text):
        if tok.kind == "SECTION":
            current_section = tok.section
            sections.setdefault(current_section, {})
        elif tok.kind == "ASSIGN":
            sections.setdefault(current_section, {})[tok.key] = tok.value

    return ConfigDocument(sections=sections)


def serialize_ini(doc: ConfigDocument) -> str:
    """Render a ConfigDocument back into canonical INI text."""
    lines: list[str] = []
    for section_name, items in doc.sections.items():
        if lines:
            lines.append("")
        lines.append(f"[{section_name}]")
        for key, value in items.items():
            lines.append(f"{key} = {value}")
    return "\n".join(lines) + ("\n" if lines else "")
