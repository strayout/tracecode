"""Line-level Markdown syntax scanners for fences, headings, lists, and tables."""

from __future__ import annotations

import re
from dataclasses import dataclass

_HEADING_RE = re.compile(r"^[ ]{0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*#*[ \t]*$")
_FENCE_OPEN_RE = re.compile(r"^([ ]{0,3})(`{3,}|~{3,})(.*)$")
_THEMATIC_RE = re.compile(r"^[ ]{0,3}(?:(\*[ \t]*){3,}|(-[ \t]*){3,}|(_[ \t]*){3,})$")
_BULLET_RE = re.compile(r"^([ ]*)([-+*])[ \t]+(.*)$")
_ORDERED_RE = re.compile(r"^([ ]*)(\d{1,9})([.)])[ \t]+(.*)$")
_TABLE_SEP_CELL_RE = re.compile(r"^:?-{3,}:?$")


@dataclass(frozen=True)
class FenceOpen:
    indent: int
    char: str
    length: int
    info: str


@dataclass(frozen=True)
class ListMarker:
    indent: int
    ordered: bool
    marker: str
    start: int
    content: str
    content_indent: int


def match_fence_open(line: str) -> FenceOpen | None:
    m = _FENCE_OPEN_RE.match(line)
    if not m:
        return None
    indent = len(m.group(1))
    seq = m.group(2)
    info = m.group(3).strip()
    return FenceOpen(indent=indent, char=seq[0], length=len(seq), info=info)


def is_fence_close(line: str, fence_char: str, fence_len: int) -> bool:
    stripped = line.lstrip(" ")
    leading = len(line) - len(stripped)
    if leading > 3:
        return False
    tail = stripped.rstrip(" \t")
    if len(tail) < 3:
        return False
    return all(ch in ("`", "~") for ch in tail)


def match_heading(line: str) -> tuple[int, str] | None:
    m = _HEADING_RE.match(line)
    if not m:
        return None
    level = len(m.group(1))
    content = (m.group(2) or "").strip()
    return level, content


def is_thematic_break(line: str) -> bool:
    return bool(_THEMATIC_RE.match(line))


def match_list_item(line: str) -> ListMarker | None:
    expanded = line.replace("\t", "    ")
    mb = _BULLET_RE.match(expanded)
    if mb:
        indent = len(mb.group(1))
        marker = mb.group(2)
        content = mb.group(3)
        content_indent = len(expanded) - len(content)
        return ListMarker(
            indent=indent,
            ordered=False,
            marker=marker,
            start=1,
            content=content,
            content_indent=content_indent,
        )
    mo = _ORDERED_RE.match(expanded)
    if mo:
        indent = len(mo.group(1))
        num = int(mo.group(2))
        delim = mo.group(3)
        content = mo.group(4)
        content_indent = len(expanded) - len(content)
        return ListMarker(
            indent=indent,
            ordered=True,
            marker=delim,
            start=num,
            content=content,
            content_indent=content_indent,
        )
    return None


def split_table_row(line: str) -> list[str]:
    """Split a GFM table row into trimmed cell strings."""
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith("\\|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def parse_table_alignments(line: str) -> list[str | None] | None:
    """Return column alignment specs if `line` is a valid GFM table delimiter row."""
    if "|" not in line:
        return None
    cells = split_table_row(line)
    if not cells:
        return None
    alignments: list[str | None] = []
    for cell in cells:
        c = cell.strip()
        if not _TABLE_SEP_CELL_RE.match(c):
            return None
        left = c.startswith(":")
        right = c.endswith(":")
        if left and right:
            alignments.append("center")
        elif right:
            alignments.append("right")
        elif left:
            alignments.append("left")
        else:
            alignments.append(None)
    return alignments


def unescape_markdown(text: str) -> str:
    """Remove backslash escapes before ASCII punctuation characters."""
    out: list[str] = []
    i = 0
    n = len(text)
    punct = set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
    while i < n:
        if text[i] == "\\" and i + 1 < n and text[i + 1] in punct:
            out.append(text[i + 1])
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out)
