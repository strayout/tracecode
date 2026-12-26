"""Data structures representing parsed unified diffs and hunks."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class HunkLine:
    """Single line inside a unified diff hunk (' ', '-', or '+')."""

    kind: str  # " ", "-", "+"
    text: str
    no_newline: bool = False


@dataclass
class Hunk:
    """Single @@ -old_start,old_count +new_start,new_count @@ hunk."""

    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: list[HunkLine] = field(default_factory=list)
    header_context: str = ""

    def old_lines(self) -> list[HunkLine]:
        return [ln for ln in self.lines if ln.kind in (" ", "-")]

    def new_lines(self) -> list[HunkLine]:
        return [ln for ln in self.lines if ln.kind in (" ", "+")]


@dataclass
class FilePatch:
    """Parsed unified diff targeting a single file path."""

    old_path: str
    new_path: str
    hunks: list[Hunk] = field(default_factory=list)

    @property
    def target_path(self) -> str:
        if self.new_path and self.new_path != "/dev/null":
            return self.new_path
        return self.old_path
