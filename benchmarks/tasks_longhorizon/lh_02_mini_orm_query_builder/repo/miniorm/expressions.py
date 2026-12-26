"""Composable SQL expression AST with operator overloading."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence


class Expr:
    """Base AST node for SQL scalar and boolean expressions."""

    def __and__(self, other: Expr) -> LogicalOp:
        return LogicalOp("AND", self, other)

    def __or__(self, other: Expr) -> LogicalOp:
        return LogicalOp("OR", self, other)

    def __invert__(self) -> UnaryNot:
        return UnaryNot(self)

    def __eq__(self, other: Any) -> BinaryOp:  # type: ignore[override]
        return BinaryOp("=", self, _coerce(other))

    def __ne__(self, other: Any) -> BinaryOp:  # type: ignore[override]
        return BinaryOp("!=", self, _coerce(other))

    def __lt__(self, other: Any) -> BinaryOp:
        return BinaryOp("<", self, _coerce(other))

    def __le__(self, other: Any) -> BinaryOp:
        return BinaryOp("<=", self, _coerce(other))

    def __gt__(self, other: Any) -> BinaryOp:
        return BinaryOp(">", self, _coerce(other))

    def __ge__(self, other: Any) -> BinaryOp:
        return BinaryOp(">=", self, _coerce(other))

    def like(self, pattern: str) -> BinaryOp:
        return BinaryOp("LIKE", self, Literal(pattern))

    def in_(self, values: Sequence[Any]) -> InOp:
        return InOp(self, [Literal(v) for v in values])

    def between(self, low: Any, high: Any) -> BetweenOp:
        return BetweenOp(self, _coerce(low), _coerce(high))

    def is_null(self) -> IsNullOp:
        return IsNullOp(self, negated=False)

    def is_not_null(self) -> IsNullOp:
        return IsNullOp(self, negated=True)

    def asc(self) -> OrderSpec:
        return OrderSpec(self, "ASC")

    def desc(self) -> OrderSpec:
        return OrderSpec(self, "DESC")

    def label(self, alias: str) -> LabeledExpr:
        return LabeledExpr(self, alias)


def _coerce(value: Any) -> Expr:
    if isinstance(value, Expr):
        return value
    return Literal(value)


@dataclass(frozen=True, eq=False)
class ColumnRef(Expr):
    table_name: str
    column_name: str
    table_alias: str | None = None


@dataclass(frozen=True, eq=False)
class Literal(Expr):
    value: Any


@dataclass(frozen=True, eq=False)
class LabeledExpr(Expr):
    expr: Expr
    alias: str


@dataclass(frozen=True, eq=False)
class BinaryOp(Expr):
    op: str
    left: Expr
    right: Expr


@dataclass(frozen=True, eq=False)
class LogicalOp(Expr):
    op: str
    left: Expr
    right: Expr


@dataclass(frozen=True, eq=False)
class UnaryNot(Expr):
    expr: Expr


@dataclass(frozen=True, eq=False)
class InOp(Expr):
    expr: Expr
    values: list[Literal]


@dataclass(frozen=True, eq=False)
class BetweenOp(Expr):
    expr: Expr
    low: Expr
    high: Expr


@dataclass(frozen=True, eq=False)
class IsNullOp(Expr):
    expr: Expr
    negated: bool = False


@dataclass(frozen=True, eq=False)
class AggregateOp(Expr):
    func: str
    expr: Expr | None = None
    distinct: bool = False


@dataclass(frozen=True)
class OrderSpec:
    expr: Expr
    direction: str = "ASC"


def count(expr: Expr | None = None, *, distinct: bool = False) -> AggregateOp:
    return AggregateOp("COUNT", expr, distinct=distinct)


def sum_(expr: Expr) -> AggregateOp:
    return AggregateOp("SUM", expr)


def avg(expr: Expr) -> AggregateOp:
    return AggregateOp("AVG", expr)


def min_(expr: Expr) -> AggregateOp:
    return AggregateOp("MIN", expr)


def max_(expr: Expr) -> AggregateOp:
    return AggregateOp("MAX", expr)
