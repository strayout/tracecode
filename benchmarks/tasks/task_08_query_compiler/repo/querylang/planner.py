"""Query compilation and execution over in-memory row tables."""

from __future__ import annotations

from functools import cmp_to_key
from typing import Any, Mapping, Sequence

from querylang.ast_nodes import OrderByClause, SelectQuery
from querylang.eval import QueryEvalError, evaluate_predicate
from querylang.parser import parse_query


def compile_query(sql: str) -> SelectQuery:
    """Compile a SQL-like SELECT string into an immutable SelectQuery plan."""
    return parse_query(sql)


def _compare_nullable(a: Any, b: Any, descending: bool) -> int:
    if a is None and b is None:
        return 0
    if a is None:
        return 1
    if b is None:
        return -1
    if a == b:
        return 0
    cmp_val = -1 if a < b else 1
    return -cmp_val if descending else cmp_val


def _sort_rows(rows: list[dict[str, Any]], clauses: tuple[OrderByClause, ...]) -> list[dict[str, Any]]:
    if not clauses:
        return rows

    def compare_rows(left: dict[str, Any], right: dict[str, Any]) -> int:
        for clause in clauses:
            if clause.column not in left or clause.column not in right:
                raise QueryEvalError(f"Unknown ORDER BY column: {clause.column!r}")
            diff = _compare_nullable(left[clause.column], right[clause.column], clause.descending)
            if diff != 0:
                return diff
        return 0

    return sorted(rows, key=cmp_to_key(compare_rows))


def _project_row(row: Mapping[str, Any], columns: tuple[str, ...]) -> dict[str, Any]:
    if columns == ("*",):
        return dict(row)
    projected: dict[str, Any] = {}
    for col in columns:
        if col not in row:
            raise QueryEvalError(f"Unknown SELECT column: {col!r}")
        projected[col] = row[col]
    return projected


class QueryEngine:
    """In-memory query engine executing compiled or raw SELECT queries."""

    def __init__(self, tables: Mapping[str, Sequence[Mapping[str, Any]]]) -> None:
        self._tables: dict[str, list[dict[str, Any]]] = {
            name: [dict(row) for row in rows] for name, rows in tables.items()
        }

    def execute(self, query: str | SelectQuery) -> list[dict[str, Any]]:
        """Execute a query string or pre-compiled SelectQuery and return matching rows."""
        plan = parse_query(query) if isinstance(query, str) else query
        if plan.table not in self._tables:
            raise QueryEvalError(f"Unknown table: {plan.table!r}")

        matched: list[dict[str, Any]] = []
        for row in self._tables[plan.table]:
            if plan.where is None or evaluate_predicate(plan.where, row) is True:
                matched.append(row)

        ordered = _sort_rows(matched, plan.order_by)
        if plan.limit is not None:
            ordered = ordered[: plan.limit]

        return [_project_row(row, plan.columns) for row in ordered]
