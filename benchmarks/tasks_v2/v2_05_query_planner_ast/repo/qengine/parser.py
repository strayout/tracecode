"""Recursive-descent SQL parser and AST node definitions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Union

from qengine.errors import ParseError
from qengine.tokens import Token, TokenKind, tokenize


@dataclass(frozen=True, slots=True)
class Literal:
    value: Any


@dataclass(frozen=True, slots=True)
class ColumnRef:
    name: str
    table: str | None = None


@dataclass(frozen=True, slots=True)
class UnaryOp:
    op: str
    operand: Expr


@dataclass(frozen=True, slots=True)
class BinaryOp:
    op: str
    left: Expr
    right: Expr


@dataclass(frozen=True, slots=True)
class IsNullExpr:
    expr: Expr
    negated: bool = False


@dataclass(frozen=True, slots=True)
class InExpr:
    expr: Expr
    values: tuple[Expr, ...]
    negated: bool = False


@dataclass(frozen=True, slots=True)
class BetweenExpr:
    expr: Expr
    low: Expr
    high: Expr
    negated: bool = False


@dataclass(frozen=True, slots=True)
class FuncCall:
    name: str
    args: tuple[Expr, ...]


Expr = Union[Literal, ColumnRef, UnaryOp, BinaryOp, IsNullExpr, InExpr, BetweenExpr, FuncCall]


@dataclass(frozen=True, slots=True)
class SelectItem:
    expr: Expr | None  # None represents '*'
    alias: str | None = None


@dataclass(frozen=True, slots=True)
class TableRef:
    name: str
    alias: str | None = None


@dataclass(frozen=True, slots=True)
class JoinClause:
    table: TableRef
    condition: Expr


@dataclass(frozen=True, slots=True)
class OrderByItem:
    expr: Expr
    desc: bool = False


@dataclass(frozen=True, slots=True)
class SelectStmt:
    items: list[SelectItem]
    from_table: TableRef
    joins: list[JoinClause] = field(default_factory=list)
    where: Expr | None = None
    order_by: list[OrderByItem] = field(default_factory=list)
    limit: int | None = None


class Parser:
    """Recursive-descent parser producing a SelectStmt AST."""

    def __init__(self, tokens: list[Token]) -> None:
        self._tokens = tokens
        self._pos = 0

    def _peek(self, offset: int = 0) -> Token:
        idx = self._pos + offset
        if idx >= len(self._tokens):
            return self._tokens[-1]
        return self._tokens[idx]

    def _advance(self) -> Token:
        tok = self._peek()
        if tok.kind != TokenKind.EOF:
            self._pos += 1
        return tok

    def _match_kw(self, kw: str) -> bool:
        tok = self._peek()
        if tok.kind == TokenKind.KEYWORD and tok.value == kw:
            self._advance()
            return True
        return False

    def _expect_kw(self, kw: str) -> Token:
        tok = self._peek()
        if tok.kind != TokenKind.KEYWORD or tok.value != kw:
            raise ParseError(f"Expected keyword {kw}, got {tok.value!r} at offset {tok.pos}")
        return self._advance()

    def _expect_kind(self, kind: TokenKind) -> Token:
        tok = self._peek()
        if tok.kind != kind:
            raise ParseError(f"Expected {kind.value}, got {tok.kind.value} ({tok.value!r}) at offset {tok.pos}")
        return self._advance()

    def parse(self) -> SelectStmt:
        stmt = self._parse_select()
        if self._peek().kind == TokenKind.SEMICOLON:
            self._advance()
        if self._peek().kind != TokenKind.EOF:
            tok = self._peek()
            raise ParseError(f"Unexpected trailing token {tok.value!r} at offset {tok.pos}")
        return stmt

    def _parse_select(self) -> SelectStmt:
        self._expect_kw("SELECT")
        items = self._parse_select_items()
        self._expect_kw("FROM")
        from_table = self._parse_table_ref()

        joins: list[JoinClause] = []
        while self._peek().kind == TokenKind.KEYWORD and self._peek().value in ("INNER", "JOIN"):
            if self._match_kw("INNER"):
                self._expect_kw("JOIN")
            else:
                self._expect_kw("JOIN")
            right_table = self._parse_table_ref()
            self._expect_kw("ON")
            cond = self._parse_or()
            joins.append(JoinClause(table=right_table, condition=cond))

        where = self._parse_or() if self._match_kw("WHERE") else None

        order_by: list[OrderByItem] = []
        if self._match_kw("ORDER"):
            self._expect_kw("BY")
            while True:
                expr = self._parse_or()
                desc = False
                if self._match_kw("DESC"):
                    desc = True
                elif self._match_kw("ASC"):
                    desc = False
                order_by.append(OrderByItem(expr=expr, desc=desc))
                if self._peek().kind == TokenKind.COMMA:
                    self._advance()
                    continue
                break

        limit: int | None = None
        if self._match_kw("LIMIT"):
            num_tok = self._expect_kind(TokenKind.NUMBER)
            if "." in num_tok.value:
                raise ParseError(f"LIMIT must be an integer, got {num_tok.value!r}")
            limit = int(num_tok.value)
            if limit < 0:
                raise ParseError("LIMIT must be non-negative")

        return SelectStmt(
            items=items,
            from_table=from_table,
            joins=joins,
            where=where,
            order_by=order_by,
            limit=limit,
        )

    def _parse_select_items(self) -> list[SelectItem]:
        items: list[SelectItem] = []
        while True:
            if self._peek().kind == TokenKind.STAR:
                self._advance()
                items.append(SelectItem(expr=None, alias=None))
            else:
                expr = self._parse_or()
                alias = None
                if self._match_kw("AS"):
                    alias = self._expect_kind(TokenKind.IDENT).value
                elif self._peek().kind == TokenKind.IDENT:
                    alias = self._advance().value
                items.append(SelectItem(expr=expr, alias=alias))
            if self._peek().kind == TokenKind.COMMA:
                self._advance()
                continue
            break
        return items

    def _parse_table_ref(self) -> TableRef:
        name = self._expect_kind(TokenKind.IDENT).value
        alias = None
        if self._match_kw("AS"):
            alias = self._expect_kind(TokenKind.IDENT).value
        elif self._peek().kind == TokenKind.IDENT:
            alias = self._advance().value
        return TableRef(name=name, alias=alias)

    def _parse_or(self) -> Expr:
        left = self._parse_and()
        while self._match_kw("OR"):
            right = self._parse_and()
            left = BinaryOp("OR", left, right)
        return left

    def _parse_and(self) -> Expr:
        left = self._parse_not()
        while self._match_kw("AND"):
            right = self._parse_not()
            left = BinaryOp("AND", left, right)
        return left

    def _parse_not(self) -> Expr:
        if self._match_kw("NOT"):
            return UnaryOp("NOT", self._parse_not())
        return self._parse_predicate()

    def _parse_predicate(self) -> Expr:
        expr = self._parse_primary()
        tok = self._peek()

        if tok.kind == TokenKind.OP:
            op = self._advance().value
            right = self._parse_primary()
            return BinaryOp(op, expr, right)

        if self._match_kw("IS"):
            neg = self._match_kw("NOT")
            self._expect_kw("NULL")
            return IsNullExpr(expr=expr, negated=neg)

        negated = False
        if tok.kind == TokenKind.KEYWORD and tok.value == "NOT":
            next_tok = self._peek(1)
            if next_tok.kind == TokenKind.KEYWORD and next_tok.value in ("IN", "BETWEEN"):
                self._advance()
                negated = True

        if self._match_kw("IN"):
            self._expect_kind(TokenKind.LPAREN)
            values: list[Expr] = []
            if self._peek().kind != TokenKind.RPAREN:
                while True:
                    values.append(self._parse_primary())
                    if self._peek().kind == TokenKind.COMMA:
                        self._advance()
                        continue
                    break
            self._expect_kind(TokenKind.RPAREN)
            return InExpr(expr=expr, values=tuple(values), negated=negated)

        if self._match_kw("BETWEEN"):
            low = self._parse_primary()
            self._expect_kw("AND")
            high = self._parse_primary()
            return BetweenExpr(expr=expr, low=low, high=high, negated=negated)

        if negated:
            raise ParseError(f"Expected IN or BETWEEN after NOT at offset {tok.pos}")
        return expr

    def _parse_primary(self) -> Expr:
        tok = self._peek()

        if tok.kind == TokenKind.LPAREN:
            self._advance()
            inner = self._parse_or()
            self._expect_kind(TokenKind.RPAREN)
            return inner

        if tok.kind == TokenKind.NUMBER:
            self._advance()
            val = float(tok.value) if "." in tok.value else int(tok.value)
            return Literal(val)

        if tok.kind == TokenKind.STRING:
            self._advance()
            return Literal(tok.value)

        if tok.kind == TokenKind.KEYWORD:
            if tok.value == "NULL":
                self._advance()
                return Literal(None)
            if tok.value == "TRUE":
                self._advance()
                return Literal(True)
            if tok.value == "FALSE":
                self._advance()
                return Literal(False)

        if tok.kind == TokenKind.IDENT:
            ident = self._advance().value
            if self._peek().kind == TokenKind.LPAREN:
                self._advance()
                args: list[Expr] = []
                if self._peek().kind != TokenKind.RPAREN:
                    while True:
                        args.append(self._parse_or())
                        if self._peek().kind == TokenKind.COMMA:
                            self._advance()
                            continue
                        break
                self._expect_kind(TokenKind.RPAREN)
                return FuncCall(name=ident.upper(), args=tuple(args))
            if self._peek().kind == TokenKind.DOT:
                self._advance()
                col = self._expect_kind(TokenKind.IDENT).value
                return ColumnRef(name=col, table=ident)
            return ColumnRef(name=ident, table=None)

        raise ParseError(f"Unexpected token {tok.value!r} at offset {tok.pos}")


def parse_sql(sql: str) -> SelectStmt:
    """Tokenize and parse a SQL SELECT query string."""
    return Parser(tokenize(sql)).parse()
