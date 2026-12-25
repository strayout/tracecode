"""Tokenizer for template source strings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List

from template_engine.exceptions import TemplateSyntaxError


@dataclass(frozen=True)
class Token:
    """A single lexical token produced from template source."""

    kind: str  # "TEXT", "VAR", "BLOCK"
    value: str
    lineno: int


_OPENERS = ("{{", "{%", "{#")
_CLOSERS = {
    "{{": ("}}", "VAR"),
    "{%": ("%}", "BLOCK"),
    "{#": ("#}", "COMMENT"),
}


def tokenize(source: str) -> List[Token]:
    """Split template source into TEXT, VAR, and BLOCK tokens.

    Comment tokens ({# ... #}) are discarded. Raises TemplateSyntaxError on
    unclosed tags.
    """
    tokens: List[Token] = []
    pos = 0
    lineno = 1
    length = len(source)

    while pos < length:
        next_idx = -1
        opener = ""
        for candidate in _OPENERS:
            idx = source.find(candidate, pos)
            if idx != -1 and (next_idx == -1 or idx < next_idx):
                next_idx = idx
                opener = candidate

        if next_idx == -1:
            tail = source[pos:]
            if tail:
                tokens.append(Token("TEXT", tail, lineno))
            break

        if next_idx > pos:
            chunk = source[pos:next_idx]
            tokens.append(Token("TEXT", chunk, lineno))
            lineno += chunk.count("\n")

        closer, kind = _CLOSERS[opener]
        end_idx = source.find(closer, next_idx + len(opener))
        if end_idx == -1:
            raise TemplateSyntaxError(f"Unclosed {opener!r} tag on line {lineno}")

        raw_inner = source[next_idx + len(opener) : end_idx]
        if kind != "COMMENT":
            tokens.append(Token(kind, raw_inner.strip(), lineno))

        lineno += raw_inner.count("\n")
        pos = end_idx + len(closer)

    return tokens
