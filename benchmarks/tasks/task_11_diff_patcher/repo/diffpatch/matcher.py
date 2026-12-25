"""Helper utilities for path normalization and hunk context verification."""

from __future__ import annotations

from diffpatch.models import Hunk


def normalize_path(raw_header_path: str) -> str:
    """Strip diff header timestamps and optional leading a/ or b/ prefixes."""
    path = raw_header_path.split("\t", 1)[0].strip()
    if path.startswith(("a/", "b/")):
        return path[2:]
    return path


def expected_old_lines(hunk: Hunk) -> list[str]:
    """Return the sequence of lines expected in the original file for a hunk."""
    return [line.text for line in hunk.lines if line.kind in (" ", "-")]


def replacement_new_lines(hunk: Hunk) -> list[str]:
    """Return the sequence of lines produced by a hunk in the patched file."""
    return [line.text for line in hunk.lines if line.kind in (" ", "+")]


def verify_hunk_lines(doc_lines: list[str], start_idx: int, expected: list[str]) -> bool:
    """Return True if doc_lines matches expected starting at start_idx."""
    if start_idx < 0:
        return False
    end_idx = start_idx + len(expected)
    if end_idx > len(doc_lines):
        return False
    return doc_lines[start_idx:end_idx] == expected
