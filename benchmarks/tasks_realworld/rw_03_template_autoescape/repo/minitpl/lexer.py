"""Lexer for template tags, variable expressions, comments, and text."""

from __future__ import annotations

from dataclasses import dataclass
import re

from .errors import TemplateSyntaxError

_TOKEN_RE = re.compile(r"(\{\{.*?\}\}|\{%.*?%\}|\{#.*?#\})", re.DOTALL)


@dataclass(frozen=True)
class Token:
    """Single lexical token emitted from template source."""

    kind: str  # "TEXT", "VAR", "TAG"
    value: str


def tokenize(source: str) -> list[Token]:
    """Split template source into text, variable, and control-tag tokens."""
    tokens: list[Token] = []
    pos = 0
    for match in _TOKEN_RE.finditer(source):
        if match.start() > pos:
            tokens.append(Token("TEXT", source[pos : match.start()]))
        raw = match.group(1)
        if raw.startswith("{{"):
            tokens.append(Token("VAR", raw[2:-2].strip()))
        elif raw.startswith("{%"):
            tokens.append(Token("TAG", raw[2:-2].strip()))
        # Comments ({# ... #}) are ignored.
        pos = match.end()

    if pos < len(source):
        tail = source[pos:]
        if "{{" in tail or "{%" in tail or "{#" in tail:
            raise TemplateSyntaxError(f"Unclosed template delimiter near: {tail[:24]!r}")
        tokens.append(Token("TEXT", tail))
    return tokens
