"""Dense line-oriented parser for sections, overrides, and includes."""

from __future__ import annotations

import re
from typing import Sequence

from confkit.errors import ConfigSyntaxError
from confkit.models import ConfigDocument, IncludeBlock, OverrideBlock, SectionBlock

HEADER_SECTION_RE = re.compile(r"^\[(?P<name>[A-Za-z0-9_.\-]+)\]\s*(?:[#;].*)?$")
HEADER_OVERRIDE_RE = re.compile(r"^\[override:(?P<name>[A-Za-z0-9_.\-]+)\]\s*(?:[#;].*)?$")
HEADER_INCLUDE_RE = re.compile(r"^\[include:(?P<name>[A-Za-z0-9_.\-]+)\]\s*(?:[#;].*)?$")


def _leading_spaces(raw: str) -> int:
    count = 0
    for ch in raw:
        if ch == " ":
            count += 1
        elif ch == "\t":
            count += 1
        else:
            break
    return count


def _strip_comment_naive(raw: str) -> str:
    cut = len(raw)
    for marker in ("#", ";"):
        idx = raw.find(marker)
        if idx != -1 and idx < cut:
            cut = idx
    return raw[:cut].rstrip()


def _unquote_naive(text: str) -> str:
    val = text.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        return val[1:-1]
    if val and val[0] in ('"', "'"):
        return val[1:]
    if val and val[0] in ("\u201c", "\u2018"):
        return val[1:].rstrip("\u201d\u2019")
    return val


def parse_section(
    lines: Sequence[str],
    start_idx: int,
    name: str,
) -> tuple[SectionBlock, int]:
    """Parse a [section] block starting immediately after its header line."""
    entries: dict[str, str] = {}
    idx = start_idx
    total = len(lines)

    while idx < total:
        raw_line = lines[idx]
        line_no = idx + 1
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith(";"):
            idx += 1
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            break
        if HEADER_SECTION_RE.match(stripped) or HEADER_OVERRIDE_RE.match(stripped) or HEADER_INCLUDE_RE.match(stripped):
            break

        key_indent = _leading_spaces(raw_line)
        cleaned = _strip_comment_naive(raw_line[key_indent:])
        if "=" not in cleaned:
            raise ConfigSyntaxError(f"Expected key=value in section [{name}]", line_no=line_no)

        key_part, val_part = cleaned.split("=", 1)
        key = key_part.strip()
        if not key:
            raise ConfigSyntaxError(f"Empty key in section [{name}]", line_no=line_no)

        value = _unquote_naive(val_part)
        idx += 1

        cont_lines: list[str] = []
        while idx < total:
            peek = lines[idx]
            peek_stripped = peek.strip()
            if not peek_stripped or peek_stripped.startswith("#") or peek_stripped.startswith(";"):
                if cont_lines:
                    idx += 1
                    continue
                break
            if peek_stripped.startswith("["):
                break
            peek_indent = _leading_spaces(peek)
            if peek_indent <= key_indent:
                break
            cont_text = _strip_comment_naive(peek).strip()
            if cont_text:
                cont_lines.append(cont_text)
            idx += 1

        if cont_lines:
            value = "\n".join([value, *cont_lines]) if value else "\n".join(cont_lines)
        entries[key] = value

    return SectionBlock(name=name, values=entries), idx


def parse_override(
    lines: Sequence[str],
    start_idx: int,
    target: str,
) -> tuple[OverrideBlock, int]:
    """Parse an [override:target] block starting immediately after its header line."""
    entries: dict[str, str] = {}
    idx = start_idx
    total = len(lines)

    while idx < total:
        raw_line = lines[idx]
        line_no = idx + 1
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith(";"):
            idx += 1
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            break
        if HEADER_SECTION_RE.match(stripped) or HEADER_OVERRIDE_RE.match(stripped) or HEADER_INCLUDE_RE.match(stripped):
            break

        key_indent = _leading_spaces(raw_line)
        cleaned = _strip_comment_naive(raw_line[key_indent:])
        if "=" not in cleaned:
            raise ConfigSyntaxError(f"Expected key=value in override [{target}]", line_no=line_no)

        key_part, val_part = cleaned.split("=", 1)
        key = key_part.strip()
        if not key:
            raise ConfigSyntaxError(f"Empty key in override [{target}]", line_no=line_no)

        value = _unquote_naive(val_part)
        idx += 1

        cont_lines: list[str] = []
        while idx < total:
            peek = lines[idx]
            peek_stripped = peek.strip()
            if not peek_stripped or peek_stripped.startswith("#") or peek_stripped.startswith(";"):
                if cont_lines:
                    idx += 1
                    continue
                break
            if peek_stripped.startswith("["):
                break
            peek_indent = _leading_spaces(peek)
            if peek_indent <= key_indent:
                break
            cont_text = _strip_comment_naive(peek).strip()
            if cont_text:
                cont_lines.append(cont_text)
            idx += 1

        if cont_lines:
            value = "\n".join([value, *cont_lines]) if value else "\n".join(cont_lines)
        entries[key] = value

    return OverrideBlock(target=target, values=entries), idx


def parse_include(
    lines: Sequence[str],
    start_idx: int,
    label: str,
) -> tuple[IncludeBlock, int]:
    """Parse an [include:label] block starting immediately after its header line."""
    entries: dict[str, str] = {}
    idx = start_idx
    total = len(lines)

    while idx < total:
        raw_line = lines[idx]
        line_no = idx + 1
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith(";"):
            idx += 1
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            break
        if HEADER_SECTION_RE.match(stripped) or HEADER_OVERRIDE_RE.match(stripped) or HEADER_INCLUDE_RE.match(stripped):
            break

        key_indent = _leading_spaces(raw_line)
        cleaned = _strip_comment_naive(raw_line[key_indent:])
        if "=" not in cleaned:
            raise ConfigSyntaxError(f"Expected key=value in include [{label}]", line_no=line_no)

        key_part, val_part = cleaned.split("=", 1)
        key = key_part.strip()
        if not key:
            raise ConfigSyntaxError(f"Empty key in include [{label}]", line_no=line_no)

        value = _unquote_naive(val_part)
        idx += 1

        cont_lines: list[str] = []
        while idx < total:
            peek = lines[idx]
            peek_stripped = peek.strip()
            if not peek_stripped or peek_stripped.startswith("#") or peek_stripped.startswith(";"):
                if cont_lines:
                    idx += 1
                    continue
                break
            if peek_stripped.startswith("["):
                break
            peek_indent = _leading_spaces(peek)
            if peek_indent <= key_indent:
                break
            cont_text = _strip_comment_naive(peek).strip()
            if cont_text:
                cont_lines.append(cont_text)
            idx += 1

        if cont_lines:
            value = "\n".join([value, *cont_lines]) if value else "\n".join(cont_lines)
        entries[key] = value

    return IncludeBlock(label=label, options=entries), idx


def parse_document(text: str) -> ConfigDocument:
    """Parse a complete configuration document string into a ConfigDocument."""
    lines = text.splitlines()
    doc = ConfigDocument()
    idx = 0
    total = len(lines)

    while idx < total:
        raw = lines[idx]
        line_no = idx + 1
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith(";"):
            idx += 1
            continue

        m_ov = HEADER_OVERRIDE_RE.match(stripped)
        if m_ov:
            block, idx = parse_override(lines, idx + 1, m_ov.group("name"))
            doc.overrides.append(block)
            continue

        m_inc = HEADER_INCLUDE_RE.match(stripped)
        if m_inc:
            block, idx = parse_include(lines, idx + 1, m_inc.group("name"))
            doc.includes.append(block)
            continue

        m_sec = HEADER_SECTION_RE.match(stripped)
        if m_sec:
            block, idx = parse_section(lines, idx + 1, m_sec.group("name"))
            if block.name in doc.sections:
                doc.sections[block.name].values.update(block.values)
            else:
                doc.sections[block.name] = block
            continue

        raise ConfigSyntaxError(f"Unexpected line outside section: {stripped!r}", line_no=line_no)

    return doc
