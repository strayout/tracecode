"""Recursive-descent parser for querylang statements and predicates."""

from __future__ import annotations

from querylang.ast_nodes import (
    BinaryOp, ColumnRef, CompareOp, Expr, InOp,
    IsNullOp, Literal, OrderByClause, SelectQuery, UnaryOp,
)
from querylang.tokenizer import Token, TokenizeError, tokenize


class QuerySyntaxError(ValueError):
    """Raised when a query or predicate cannot be parsed."""


class _Parser:
    """Internal stateful token stream parser."""

    def __init__(self, tokens: list[Token]) -> None:
        self._tokens = tokens
        self._pos = 0

    def peek(self, offset: int = 0) -> Token:
        idx = self._pos + offset
        return self._tokens[-1] if idx >= len(self._tokens) else self._tokens[idx]

    def advance(self) -> Token:
        tok = self._tokens[self._pos]
        if self._pos < len(self._tokens) - 1:
            self._pos += 1
        return tok

    def match(self, kind: str) -> Token | None:
        return self.advance() if self.peek().kind == kind else None

    def expect(self, kind: str) -> Token:
        tok = self.peek()
        if tok.kind != kind:
            raise QuerySyntaxError(
                f"Expected {kind} but found {tok.kind} ({tok.value!r}) at position {tok.position}"
            )
        return self.advance()

    def parse_select(self) -> SelectQuery:
        self.expect("SELECT")
        columns = ["*"] if self.match("*") else self._parse_ident_list()
        self.expect("FROM")
        table = self.expect("IDENT").value
        where_expr = self.parse_expr() if self.match("WHERE") else None

        order_clauses: list[OrderByClause] = []
        if self.match("ORDER"):
            self.expect("BY")
            while True:
                col = self.expect("IDENT").value
                descending = self.match("DESC") is not None
                if not descending:
                    self.match("ASC")
                order_clauses.append(OrderByClause(column=col, descending=descending))
                if not self.match(","):
                    break

        limit: int | None = None
        if self.match("LIMIT"):
            num_tok = self.expect("NUMBER")
            if "." in num_tok.value or num_tok.value.startswith("-"):
                raise QuerySyntaxError(f"LIMIT must be a non-negative integer, got {num_tok.value!r}")
            limit = int(num_tok.value)

        self.expect("EOF")
        return SelectQuery(tuple(columns), table, where_expr, tuple(order_clauses), limit)

    def _parse_ident_list(self) -> list[str]:
        cols = [self.expect("IDENT").value]
        while self.match(","):
            cols.append(self.expect("IDENT").value)
        return cols

    def parse_expr(self) -> Expr:
        """Parse a boolean expression combining logical operators."""
        left = self._parse_logical_term()
        while self.peek().kind in ("AND", "OR"):
            op = self.advance().kind
            right = self._parse_logical_term()
            left = BinaryOp(op=op, left=left, right=right)
        return left

    def _parse_logical_term(self) -> Expr:
        if self.match("NOT"):
            return UnaryOp(op="NOT", operand=self.parse_expr())
        return self._parse_predicate()

    def _parse_predicate(self) -> Expr:
        if self.match("("):
            inner = self.parse_expr()
            self.expect(")")
            return inner

        left = self._parse_atom()
        if self.match("IS"):
            negated = self.match("NOT") is not None
            self.expect("NULL")
            return IsNullOp(operand=left, negated=negated)

        negated_in = False
        if self.peek().kind == "NOT" and self.peek(1).kind == "IN":
            self.advance()
            negated_in = True
        if self.match("IN"):
            self.expect("(")
            items = [self._parse_atom()]
            while self.match(","):
                items.append(self._parse_atom())
            self.expect(")")
            return InOp(operand=left, items=tuple(items), negated=negated_in)

        if self.peek().kind == "OP":
            return CompareOp(op=self.advance().value, left=left, right=self._parse_atom())
        return left

    def _parse_atom(self) -> Expr:
        tok = self.peek()
        if tok.kind == "NUMBER":
            self.advance()
            return Literal(float(tok.value) if "." in tok.value else int(tok.value))
        if tok.kind == "STRING":
            return Literal(self.advance().value)
        if tok.kind in ("TRUE", "FALSE", "NULL"):
            self.advance()
            return Literal({"TRUE": True, "FALSE": False, "NULL": None}[tok.kind])
        if tok.kind == "IDENT":
            return ColumnRef(self.advance().value)
        raise QuerySyntaxError(
            f"Unexpected token {tok.kind} ({tok.value!r}) at position {tok.position}"
        )


def parse_query(sql: str) -> SelectQuery:
    """Parse a SELECT query string into a SelectQuery AST."""
    try:
        tokens = tokenize(sql)
    except TokenizeError as exc:
        raise QuerySyntaxError(str(exc)) from exc
    return _Parser(tokens).parse_select()


def parse_predicate(expr_text: str) -> Expr:
    """Parse a standalone WHERE predicate expression into an AST."""
    try:
        tokens = tokenize(expr_text)
    except TokenizeError as exc:
        raise QuerySyntaxError(str(exc)) from exc
    parser = _Parser(tokens)
    expr = parser.parse_expr()
    parser.expect("EOF")
    return expr
