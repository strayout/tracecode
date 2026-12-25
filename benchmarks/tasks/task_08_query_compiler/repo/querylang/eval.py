"""Expression evaluator for compiled querylang AST nodes."""

from __future__ import annotations

from typing import Any, Mapping

from querylang.ast_nodes import (
    BinaryOp,
    ColumnRef,
    CompareOp,
    Expr,
    InOp,
    IsNullOp,
    Literal,
    UnaryOp,
)


class QueryEvalError(RuntimeError):
    """Raised when an expression cannot be evaluated against a row."""


def _compare_values(op: str, left: Any, right: Any) -> bool | None:
    if op == "=":
        return left == right
    if op in ("!=", "<>"):
        return left != right
    if op == "<":
        return left < right
    if op == "<=":
        return left <= right
    if op == ">":
        return left > right
    if op == ">=":
        return left >= right
    raise QueryEvalError(f"Unsupported comparison operator: {op!r}")


def evaluate_expr(node: Expr, row: Mapping[str, Any]) -> Any:
    """Evaluate an AST expression node against a single row mapping."""
    if isinstance(node, Literal):
        return node.value

    if isinstance(node, ColumnRef):
        if node.name not in row:
            raise QueryEvalError(f"Unknown column: {node.name!r}")
        return row[node.name]

    if isinstance(node, IsNullOp):
        val = evaluate_expr(node.operand, row)
        is_null = val is None
        return (not is_null) if node.negated else is_null

    if isinstance(node, CompareOp):
        left = evaluate_expr(node.left, row)
        right = evaluate_expr(node.right, row)
        return _compare_values(node.op, left, right)

    if isinstance(node, InOp):
        lhs = evaluate_expr(node.operand, row)
        candidates = [evaluate_expr(item, row) for item in node.items]
        if not candidates:
            result = True
        else:
            result = lhs in candidates
        return (not result) if node.negated else result

    if isinstance(node, UnaryOp):
        if node.op == "NOT":
            val = evaluate_expr(node.operand, row)
            return not val
        raise QueryEvalError(f"Unsupported unary operator: {node.op!r}")

    if isinstance(node, BinaryOp):
        left = evaluate_expr(node.left, row)
        right = evaluate_expr(node.right, row)
        if node.op == "AND":
            return bool(left and right)
        if node.op == "OR":
            return bool(left or right)
        raise QueryEvalError(f"Unsupported binary operator: {node.op!r}")

    raise QueryEvalError(f"Unsupported AST node: {type(node).__name__}")


def evaluate_predicate(node: Expr, row: Mapping[str, Any]) -> bool | None:
    """Evaluate a boolean predicate expression, returning True, False, or None."""
    result = evaluate_expr(node, row)
    if result is None:
        return None
    if isinstance(result, bool):
        return result
    raise QueryEvalError(f"Predicate did not evaluate to a boolean or None: {result!r}")
