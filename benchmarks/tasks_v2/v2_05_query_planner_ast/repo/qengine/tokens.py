"""Tokenizer for a compact SQL SELECT subset."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from qengine.errors import LexError


class TokenKind(Enum):
    IDENT = "IDENT"
    NUMBER = "NUMBER"
    STRING = "STRING"
    KEYWORD = "KEYWORD"
    OP = "OP"
    LPAREN = "LPAREN"
    RPAREN = "RPAREN"
    COMMA = "COMMA"
    DOT = "DOT"
    STAR = "STAR"
    SEMICOLON = "SEMICOLON"
    EOF = "EOF"


KEYWORDS = frozenset(
    {
        "SELECT",
        "FROM",
        "AS",
        "INNER",
        "JOIN",
        "ON",
        "WHERE",
        "AND",
        "OR",
        "NOT",
        "IN",
        "IS",
        "NULL",
        "TRUE",
        "FALSE",
        "BETWEEN",
        "ORDER",
        "BY",
        "ASC",
        "DESC",
        "LIMIT",
    }
)


@dataclass(frozen=True, slots=True)
class Token:
    """Single lexical token with source offset."""

    kind: TokenKind
    value: str
    pos: int


def tokenize(sql: str) -> list[Token]:
    """Convert a SQL string into a list of tokens ending with EOF."""
    tokens: list[Token] = []
    i = 0
    n = len(sql)

    while i < n:
        ch = sql[i]
        if ch.isspace():
            i += 1
            continue

        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            while i < n and sql[i] != "\n":
                i += 1
            continue

        if ch == "(":
            tokens.append(Token(TokenKind.LPAREN, ch, i))
            i += 1
            continue
        if ch == ")":
            tokens.append(Token(TokenKind.RPAREN, ch, i))
            i += 1
            continue
        if ch == ",":
            tokens.append(Token(TokenKind.COMMA, ch, i))
            i += 1
            continue
        if ch == ".":
            tokens.append(Token(TokenKind.DOT, ch, i))
            i += 1
            continue
        if ch == "*":
            tokens.append(Token(TokenKind.STAR, ch, i))
            i += 1
            continue
        if ch == ";":
            tokens.append(Token(TokenKind.SEMICOLON, ch, i))
            i += 1
            continue

        two = sql[i : i + 2]
        if two in ("!=", "<>", "<=", ">="):
            tokens.append(Token(TokenKind.OP, two, i))
            i += 2
            continue
        if ch in ("=", "<", ">"):
            tokens.append(Token(TokenKind.OP, ch, i))
            i += 1
            continue

        if ch == "'":
            start = i
            i += 1
            buf: list[str] = []
            closed = False
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        buf.append("'")
                        i += 2
                        continue
                    closed = True
                    i += 1
                    break
                buf.append(sql[i])
                i += 1
            if not closed:
                raise LexError(f"Unterminated string literal at offset {start}")
            tokens.append(Token(TokenKind.STRING, "".join(buf), start))
            continue

        if ch.isdigit() or (ch == "-" and i + 1 < n and sql[i + 1].isdigit()):
            start = i
            if ch == "-":
                i += 1
            while i < n and sql[i].isdigit():
                i += 1
            if i < n and sql[i] == "." and i + 1 < n and sql[i + 1].isdigit():
                i += 1
                while i < n and sql[i].isdigit():
                    i += 1
            tokens.append(Token(TokenKind.NUMBER, sql[start:i], start))
            continue

        if ch.isalpha() or ch == "_":
            start = i
            while i < n and (sql[i].isalnum() or sql[i] == "_"):
                i += 1
            word = sql[start:i]
            upper = word.upper()
            if upper in KEYWORDS:
                tokens.append(Token(TokenKind.KEYWORD, upper, start))
            else:
                tokens.append(Token(TokenKind.IDENT, word, start))
            continue

        raise LexError(f"Unexpected character {ch!r} at offset {i}")

    tokens.append(Token(TokenKind.EOF, "", n))
    return tokens
