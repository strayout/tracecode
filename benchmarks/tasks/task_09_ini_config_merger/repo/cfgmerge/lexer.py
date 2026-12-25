"""Line-oriented INI lexer."""

from __future__ import annotations

from dataclasses import dataclass

from cfgmerge.errors import ConfigSyntaxError


@dataclass(frozen=True)
class IniToken:
    """Lexical item produced for each non-empty, non-comment INI line."""

    kind: str
    line_no: int
    section: str = ""
    key: str = ""
    value: str = ""


def _strip_quotes(raw: str) -> str:
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
        return raw[1:-1]
    return raw


def lex_ini(text: str) -> list[IniToken]:
    """Tokenize INI text into section header and key-value assignment tokens."""
    tokens: list[IniToken] = []

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith(";"):
            continue

        if stripped.startswith("["):
            if not stripped.endswith("]"):
                raise ConfigSyntaxError(f"Line {line_no}: unterminated section header {raw_line!r}")
            section_name = stripped[1:-1].strip()
            if not section_name or any(ch.isspace() for ch in section_name):
                raise ConfigSyntaxError(f"Line {line_no}: invalid section name {section_name!r}")
            tokens.append(IniToken(kind="SECTION", line_no=line_no, section=section_name))
            continue

        sep_idx = -1
        for idx, ch in enumerate(stripped):
            if ch in ("=", ":"):
                sep_idx = idx
                break
        if sep_idx <= 0:
            raise ConfigSyntaxError(f"Line {line_no}: expected 'key = value', got {raw_line!r}")

        key = stripped[:sep_idx].strip()
        value = _strip_quotes(stripped[sep_idx + 1 :].strip())
        if not key:
            raise ConfigSyntaxError(f"Line {line_no}: empty key name")
        tokens.append(IniToken(kind="ASSIGN", line_no=line_no, key=key, value=value))

    return tokens
