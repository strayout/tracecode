"""Unified diff parser producing FilePatch and Hunk models."""

from __future__ import annotations

import re

from diffpatch.errors import PatchParseError
from diffpatch.matcher import normalize_path
from diffpatch.models import FilePatch, Hunk, HunkLine

_HUNK_HEADER_RE = re.compile(
    r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@"
)


def _parse_hunk_header(line: str, line_no: int) -> tuple[int, int, int, int]:
    match = _HUNK_HEADER_RE.match(line)
    if not match:
        raise PatchParseError(f"Line {line_no}: invalid hunk header {line!r}")
    old_start = int(match.group(1))
    old_count = int(match.group(2)) if match.group(2) is not None else 1
    new_start = int(match.group(3))
    new_count = int(match.group(4)) if match.group(4) is not None else 1
    return old_start, old_count, new_start, new_count


def parse_unified_diff(diff_text: str) -> list[FilePatch]:
    """Parse one or more file patches from unified diff text."""
    raw_lines = diff_text.splitlines()
    patches: list[FilePatch] = []
    i = 0
    total = len(raw_lines)

    while i < total:
        line = raw_lines[i]
        if not line or line.startswith(("diff ", "index ", "new file ", "deleted file ")):
            i += 1
            continue

        if not line.startswith("--- "):
            raise PatchParseError(f"Line {i + 1}: expected '--- ' header, got {line!r}")
        old_path = normalize_path(line[4:])
        i += 1

        if i >= total or not raw_lines[i].startswith("+++ "):
            raise PatchParseError(f"Line {i + 1}: expected '+++ ' header after '--- '")
        new_path = normalize_path(raw_lines[i][4:])
        i += 1

        hunks: list[Hunk] = []
        while i < total and raw_lines[i].startswith("@@ "):
            old_start, old_count, new_start, new_count = _parse_hunk_header(raw_lines[i], i + 1)
            i += 1

            hunk_lines: list[HunkLine] = []
            old_seen = 0
            new_seen = 0

            while i < total and (old_seen < old_count or new_seen < new_count):
                body_line = raw_lines[i]
                if not body_line:
                    raise PatchParseError(f"Line {i + 1}: unexpected empty line inside hunk")
                prefix = body_line[0]
                text = body_line[1:]
                if prefix == " ":
                    hunk_lines.append(HunkLine(kind=" ", text=text))
                    old_seen += 1
                    new_seen += 1
                elif prefix == "-":
                    hunk_lines.append(HunkLine(kind="-", text=text))
                    old_seen += 1
                elif prefix == "+":
                    hunk_lines.append(HunkLine(kind="+", text=text))
                    new_seen += 1
                else:
                    raise PatchParseError(
                        f"Line {i + 1}: unexpected hunk line prefix {prefix!r}"
                    )
                i += 1

            if old_seen != old_count or new_seen != new_count:
                raise PatchParseError(
                    f"Hunk line count mismatch: expected -{old_count}/+{new_count}, "
                    f"got -{old_seen}/+{new_seen}"
                )

            hunks.append(
                Hunk(
                    old_start=old_start,
                    old_count=old_count,
                    new_start=new_start,
                    new_count=new_count,
                    lines=tuple(hunk_lines),
                )
            )

        if not hunks:
            raise PatchParseError(f"File patch for {new_path!r} contains no hunks")

        patches.append(FilePatch(old_path=old_path, new_path=new_path, hunks=tuple(hunks)))

    return patches
