"""In-memory executor implementing SQL evaluation over logical plan trees."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from qengine.errors import ExecError
from qengine.functions import call_function
from qengine.parser import (
    BetweenExpr,
    BinaryOp,
    ColumnRef,
    Expr,
    FuncCall,
    InExpr,
    IsNullExpr,
    Literal,
    SelectStmt,
    UnaryOp,
    parse_sql,
)
from qengine.planner import (
    FilterPlan,
    JoinPlan,
    LimitPlan,
    PlanNode,
    ProjectPlan,
    ScanPlan,
    SortPlan,
    build_plan,
)

# Bound row maps "<alias>.<col>" -> value alongside bare "<col>" -> value when unambiguous.
Row = dict[str, Any]


def _and_3vl(a: Any, b: Any) -> bool | None:
    if a is False or b is False:
        return False
    if a is True and b is True:
        return True
    return None


def _or_3vl(a: Any, b: Any) -> bool | None:
    if a is True or b is True:
        return True
    if a is False and b is False:
        return False
    return None


def _not_3vl(a: Any) -> bool | None:
    if a is None:
        return None
    return not bool(a)


class QueryExecutor:
    """Evaluates PlanNode trees against in-memory table dictionaries."""

    def __init__(self, tables: Mapping[str, Sequence[Mapping[str, Any]]]) -> None:
        self._tables = tables

    def execute_plan(self, plan: PlanNode) -> list[dict[str, Any]]:
        """Execute a logical plan and return materialized output dictionaries."""
        rows = self._eval_node(plan)
        if isinstance(plan, ProjectPlan):
            return rows
        return rows

    def _eval_node(self, node: PlanNode) -> list[Row]:
        if isinstance(node, ScanPlan):
            if node.table not in self._tables:
                raise ExecError(f"Unknown table: {node.table!r}")
            out: list[Row] = []
            for raw in self._tables[node.table]:
                row: Row = {}
                for k, v in raw.items():
                    row[f"{node.alias}.{k}"] = v
                out.append(row)
            return out

        if isinstance(node, FilterPlan):
            src = self._eval_node(node.source)
            return [r for r in src if self._eval_expr(node.predicate, r) is True]

        if isinstance(node, JoinPlan):
            left_rows = self._eval_node(node.left)
            right_rows = self._eval_node(node.right)
            joined: list[Row] = []
            for lrow in left_rows:
                for rrow in right_rows:
                    merged = dict(lrow)
                    merged.update(rrow)
                    if self._eval_expr(node.condition, merged) is True:
                        joined.append(merged)
            return joined

        if isinstance(node, ProjectPlan):
            src = self._eval_node(node.source)
            projected: list[Row] = []
            for r in src:
                out_row: Row = {}
                for item in node.items:
                    if item.expr is None:
                        for k, v in r.items():
                            short = k.split(".", 1)[1] if "." in k else k
                            out_row[short if short not in out_row else k] = v
                    else:
                        key = item.alias or self._default_col_name(item.expr)
                        out_row[key] = self._eval_expr(item.expr, r)
                projected.append(out_row)
            return projected

        if isinstance(node, SortPlan):
            src = self._eval_node(node.source)
            result = list(src)
            for item in reversed(node.order_by):
                def _key(row: Row, expr: Expr = item.expr, desc: bool = item.desc) -> tuple[int, Any]:
                    val = self._eval_expr(expr, row)
                    if val is None:
                        return (1, "")
                    return (0, val)

                non_null = [r for r in result if self._eval_expr(item.expr, r) is not None]
                nulls = [r for r in result if self._eval_expr(item.expr, r) is None]
                non_null.sort(key=lambda r, expr=item.expr: self._eval_expr(expr, r), reverse=item.desc)
                result = non_null + nulls
            return result

        if isinstance(node, LimitPlan):
            src = self._eval_node(node.source)
            return src[: node.limit]

        raise ExecError(f"Unsupported plan node: {type(node).__name__}")

    def _default_col_name(self, expr: Expr) -> str:
        if isinstance(expr, ColumnRef):
            return expr.name
        if isinstance(expr, FuncCall):
            return expr.name.lower()
        return "expr"

    def _resolve_column(self, ref: ColumnRef, row: Row) -> Any:
        if ref.table is not None:
            fq = f"{ref.table}.{ref.name}"
            if fq in row:
                return row[fq]
            raise ExecError(f"Unknown column: {fq}")
        if ref.name in row:
            return row[ref.name]
        matches = [v for k, v in row.items() if "." in k and k.split(".", 1)[1] == ref.name]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ExecError(f"Ambiguous column reference: {ref.name}")
        raise ExecError(f"Unknown column: {ref.name}")

    def _eval_expr(self, expr: Expr, row: Row) -> Any:
        if isinstance(expr, Literal):
            return expr.value

        if isinstance(expr, ColumnRef):
            return self._resolve_column(expr, row)

        if isinstance(expr, FuncCall):
            args = [self._eval_expr(a, row) for a in expr.args]
            return call_function(expr.name, args)

        if isinstance(expr, UnaryOp):
            if expr.op == "NOT":
                return _not_3vl(self._eval_expr(expr.operand, row))
            raise ExecError(f"Unknown unary operator: {expr.op}")

        if isinstance(expr, IsNullExpr):
            val = self._eval_expr(expr.expr, row)
            return (val is not None) if expr.negated else (val is None)

        if isinstance(expr, InExpr):
            lhs = self._eval_expr(expr.expr, row)
            vals = [self._eval_expr(v, row) for v in expr.values]
            if not vals:
                return True if expr.negated else False
            if expr.negated:
                return not any(lhs == v for v in vals)
            if lhs is None:
                return None
            saw_null = False
            for v in vals:
                if v is None:
                    saw_null = True
                elif lhs == v:
                    return True
            return None if saw_null else False

        if isinstance(expr, BetweenExpr):
            val = self._eval_expr(expr.expr, row)
            low = self._eval_expr(expr.low, row)
            high = self._eval_expr(expr.high, row)
            ge_low = None if (val is None or low is None) else (val >= low)
            le_high = None if (val is None or high is None) else (val <= high)
            inside = _and_3vl(ge_low, le_high)
            return _not_3vl(inside) if expr.negated else inside

        if isinstance(expr, BinaryOp):
            if expr.op == "AND":
                return _and_3vl(self._eval_expr(expr.left, row), self._eval_expr(expr.right, row))
            if expr.op == "OR":
                return _or_3vl(self._eval_expr(expr.left, row), self._eval_expr(expr.right, row))

            left = self._eval_expr(expr.left, row)
            right = self._eval_expr(expr.right, row)

            if expr.op in ("!=", "<>"):
                return left != right

            if left is None or right is None:
                return None

            if expr.op == "=":
                return left == right
            if expr.op == "<":
                return left < right
            if expr.op == "<=":
                return left <= right
            if expr.op == ">":
                return left > right
            if expr.op == ">=":
                return left >= right
            raise ExecError(f"Unknown binary operator: {expr.op}")

        raise ExecError(f"Unsupported expression node: {type(expr).__name__}")


def execute_query(sql: str, tables: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[dict[str, Any]]:
    """Parse, plan, and execute a SQL query string against in-memory tables."""
    stmt: SelectStmt = parse_sql(sql)
    plan = build_plan(stmt)
    return QueryExecutor(tables).execute_plan(plan)
