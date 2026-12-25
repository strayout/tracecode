"""Tokenizer for SQL-like query strings."""

from __future__ import annotations

from dataclasses import dataclass


class TokenizeError(ValueError):
    """Raised when input contains an unrecognized lexical token."""


KEYWORDS: frozenset[str] = frozenset({
    "SELECT", "FROM", "WHERE", "AND", "OR", "NOT", "IS", "NULL",
    "IN", "TRUE", "FALSE", "ORDER", "BY", "ASC", "DESC", "LIMIT",
})


@dataclass(frozen=True)
class Token:
    """Single lexical token produced by the query tokenizer."""
    kind: str
    value: str
    position: int


def tokenize(text: str) -> list[Token]:
    """Convert a query string into a stream of tokens ending with EOF."""
    tokens: list[Token] = []
    i, n = 0, len(text)

    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        start = i
        if ch in "(),*":
            tokens.append(Token(ch, ch, start))
            i += 1
        elif ch in "=!<>":
            if i + 1 < n and text[i : i + 2] in ("!=", "<>", "<=", ">="):
                tokens.append(Token("OP", text[i : i + 2], start))
                i += 2
            elif ch in ("=", "<", ">"):
                tokens.append(Token("OP", ch, start))
                i += 1
            else:
                raise TokenizeError(f"Unexpected character {ch!r} at position {start}")
        elif ch == "'":
            i += 1
            chars: list[str] = []
            closed = False
            while i < n:
                if text[i] == "'":
                    if i + 1 < n and text[i + 1] == "'":
                        chars.append("'")
                        i += 2
                    else:
                        i += 1
                        closed = True
                        break
                else:
                    chars.append(text[i])
                    i += 1
            if not closed:
                raise TokenizeError(f"Unterminated string literal at position {start}")
            tokens.append(Token("STRING", "".join(chars), start))
        elif ch.isdigit() or (ch == "-" and i + 1 < n and text[i + 1].isdigit()):
            if ch == "-":
                i += 1
            has_dot = False
            while i < n and (text[i].isdigit() or (text[i] == "." and not has_dot)):
                has_dot = has_dot or text[i] == "."
                i += 1
            tokens.append(Token("NUMBER", text[start:i], start))
        elif ch.isalpha() or ch == "_":
            while i < n and (text[i].isalnum() or text[i] in ("_", ".")):
                i += 1
            raw = text[start:i]
            upper = raw.upper()
            kind = upper if (upper in KEYWORDS and "." not in raw) else "IDENT"
            tokens.append(Token(kind, upper if kind != "IDENT" else raw, start))
        else:
            raise TokenizeError(f"Unexpected character {ch!r} at position {start}")

    tokens.append(Token("EOF", "", n))
    return tokens
