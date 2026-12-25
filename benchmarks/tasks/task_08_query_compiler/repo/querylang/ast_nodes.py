"""Abstract syntax tree node definitions for querylang."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Union


@dataclass(frozen=True)
class Literal:
    """Constant scalar literal (int, float, str, bool, or None)."""
    value: Any


@dataclass(frozen=True)
class ColumnRef:
    """Reference to a column in the current row."""
    name: str


@dataclass(frozen=True)
class UnaryOp:
    """Unary logical operation such as NOT."""
    op: str
    operand: Expr


@dataclass(frozen=True)
class BinaryOp:
    """Binary logical operation (AND / OR)."""
    op: str
    left: Expr
    right: Expr


@dataclass(frozen=True)
class CompareOp:
    """Binary value comparison (=, !=, <>, <, <=, >, >=)."""
    op: str
    left: Expr
    right: Expr


@dataclass(frozen=True)
class IsNullOp:
    """Null check predicate (IS NULL / IS NOT NULL)."""
    operand: Expr
    negated: bool = False


@dataclass(frozen=True)
class InOp:
    """Membership test against a tuple of candidate expressions."""
    operand: Expr
    items: tuple[Expr, ...]
    negated: bool = False


Expr = Union[Literal, ColumnRef, UnaryOp, BinaryOp, CompareOp, IsNullOp, InOp]


@dataclass(frozen=True)
class OrderByClause:
    """Single ordering specification for query output."""
    column: str
    descending: bool = False


@dataclass(frozen=True)
class SelectQuery:
    """Compiled representation of a SELECT statement."""
    columns: tuple[str, ...]
    table: str
    where: Expr | None = None
    order_by: tuple[OrderByClause, ...] = ()
    limit: int | None = None
