"""Unified diff parser producing structured FilePatch and Hunk models."""

from __future__ import annotations

import re

from patchkit.models import FilePatch, Hunk, HunkLine

_HUNK_HEADER_RE = re.compile(
    r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$"
)


class PatchParseError(ValueError):
    """Raised when unified diff syntax is malformed or counts disagree."""


def _clean_diff_path(raw: str) -> str:
    path = raw.split("\t", 1)[0].strip()
    if path.startswith("a/") or path.startswith("b/"):
        return path[2:]
    return path


def parse_unified_diff(diff_text: str) -> list[FilePatch]:
    """Parse one or more file patches from unified diff text."""
    lines = diff_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    patches: list[FilePatch] = []
    i = 0
    n = len(lines)

    while i < n:
        ln = lines[i]
        if ln.startswith("diff --git ") or ln.startswith("index "):
            i += 1
            continue
        if not ln.startswith("--- "):
            i += 1
            continue

        old_path = _clean_diff_path(ln[4:])
        if i + 1 >= n or not lines[i + 1].startswith("+++ "):
            raise PatchParseError(f"Line {i + 1}: expected '+++ ' after '--- '")
        new_path = _clean_diff_path(lines[i + 1][4:])
        i += 2

        hunks: list[Hunk] = []
        while i < n:
            cur = lines[i]
            if cur.startswith("diff --git ") or cur.startswith("--- "):
                break
            if not cur:
                i += 1
                continue
            m = _HUNK_HEADER_RE.match(cur)
            if not m:
                raise PatchParseError(f"Line {i + 1}: expected hunk header '@@ ... @@', got {cur!r}")
            old_start = int(m.group(1))
            old_count = int(m.group(2)) if m.group(2) is not None else 1
            new_start = int(m.group(3))
            new_count = int(m.group(4)) if m.group(4) is not None else 1
            header_ctx = m.group(5).strip()
            i += 1

            hunk_lines: list[HunkLine] = []
            seen_old = 0
            seen_new = 0
            while i < n and (seen_old < old_count or seen_new < new_count):
                hl = lines[i]
                if not hl:
                    hunk_lines.append(HunkLine(kind=" ", text=""))
                    seen_old += 1
                    seen_new += 1
                    i += 1
                    continue
                prefix = hl[0]
                if prefix == " ":
                    hunk_lines.append(HunkLine(kind=" ", text=hl[1:]))
                    seen_old += 1
                    seen_new += 1
                elif prefix == "-":
                    hunk_lines.append(HunkLine(kind="-", text=hl[1:]))
                    seen_old += 1
                elif prefix == "+":
                    hunk_lines.append(HunkLine(kind="+", text=hl[1:]))
                    seen_new += 1
                else:
                    raise PatchParseError(
                        f"Line {i + 1}: unexpected hunk line prefix {prefix!r} in {hl!r}"
                    )
                i += 1

            if seen_old != old_count or seen_new != new_count:
                raise PatchParseError(
                    f"Hunk line count mismatch: expected (-{old_count},+{new_count}), "
                    f"got (-{seen_old},+{seen_new})"
                )

            hunks.append(
                Hunk(
                    old_start=old_start,
                    old_count=old_count,
                    new_start=new_start,
                    new_count=new_count,
                    lines=hunk_lines,
                    header_context=header_ctx,
                )
            )

        patches.append(FilePatch(old_path=old_path, new_path=new_path, hunks=hunks))

    return patches
