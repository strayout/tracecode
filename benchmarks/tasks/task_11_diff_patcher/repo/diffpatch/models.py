"""Data structures for unified diffs and mutable text documents."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class HunkLine:
    """Single diff operation line inside a hunk."""

    kind: str
    text: str
    no_newline: bool = False


@dataclass(frozen=True)
class Hunk:
    """Unified diff hunk with 1-based original/new line ranges and body lines."""

    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: tuple[HunkLine, ...]


@dataclass(frozen=True)
class FilePatch:
    """Collection of hunks targeting a single file."""

    old_path: str
    new_path: str
    hunks: tuple[Hunk, ...]


@dataclass
class TextDocument:
    """Mutable line-oriented text buffer preserving trailing newline status."""

    lines: list[str] = field(default_factory=list)
    trailing_newline: bool = False

    @classmethod
    def from_text(cls, text: str) -> TextDocument:
        """Create a TextDocument from raw string content."""
        if not text:
            return cls(lines=[], trailing_newline=False)
        trailing = text.endswith("\n")
        body = text[:-1] if trailing else text
        return cls(lines=body.split("\n"), trailing_newline=trailing)

    @property
    def content(self) -> str:
        """Render the document back to its exact string representation."""
        if not self.lines:
            return ""
        joined = "\n".join(self.lines)
        return f"{joined}\n" if self.trailing_newline else joined

    def copy(self) -> TextDocument:
        """Return an independent copy of this document."""
        return TextDocument(lines=list(self.lines), trailing_newline=self.trailing_newline)
