"""Indentation-aware line scanner and scalar lexer for miniyaml."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RawLine:
    line_no: int
    indent: int
    text: str


def strip_inline_comment(text: str) -> str:
    """Strip unquoted `# ...` YAML comments while preserving `#` inside quotes."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if in_double and ch == "\\":
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or text[idx - 1].isspace():
                return text[:idx].rstrip()
    return text.rstrip()


def tokenize_lines(source: str) -> list[RawLine]:
    """Convert raw YAML text into indent-measured significant lines."""
    lines: list[RawLine] = []
    normalized = source.replace("\r\n", "\n").replace("\r", "\n")
    for line_no, raw in enumerate(normalized.split("\n"), start=1):
        if "\t" in raw[: len(raw) - len(raw.lstrip(" \t"))]:
            raise ValueError(f"Line {line_no}: tab characters are not permitted for indentation")
        stripped_leading = raw.lstrip(" ")
        indent = len(raw) - len(stripped_leading)
        cleaned = strip_inline_comment(stripped_leading)
        if not cleaned or cleaned in ("---", "..."):
            continue
        lines.append(RawLine(line_no=line_no, indent=indent, text=cleaned))
    return lines


def parse_scalar(raw: str) -> Any:
    """Parse a scalar YAML token into Python bool, None, int, float, or str."""
    token = raw.strip()
    if not token:
        return None
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        inner = token[1:-1]
        return (
            inner.replace('\\"', '"')
            .replace("\\n", "\n")
            .replace("\\t", "\t")
            .replace("\\\\", "\\")
        )
    if len(token) >= 2 and token[0] == "'" and token[-1] == "'":
        return token[1:-1].replace("''", "'")

    lower = token.lower()
    if lower in ("null", "~"):
        return None
    if lower == "true":
        return True
    if lower == "false":
        return False

    try:
        if token.startswith(("0x", "-0x")):
            return int(token, 16)
        if token.isdigit() or (token.startswith("-") and token[1:].isdigit()):
            return int(token)
    except ValueError:
        pass

    try:
        if "." in token or "e" in lower:
            return float(token)
    except ValueError:
        pass

    return token


def split_key_value(text: str) -> tuple[str, str] | None:
    """Split a `key: value` mapping line outside quoted strings."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if in_double and ch == "\\":
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == ":" and not in_single and not in_double:
            if idx + 1 == len(text) or text[idx + 1].isspace():
                key = text[:idx].strip()
                val = text[idx + 1 :].strip()
                return key, val
    return None
