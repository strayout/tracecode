"""SQLite SQL compiler for QueryBuilder trees."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from miniorm.expressions import (
    AggregateOp,
    BetweenOp,
    BinaryOp,
    ColumnRef,
    Expr,
    InOp,
    IsNullOp,
    LabeledExpr,
    Literal,
    LogicalOp,
    OrderSpec,
    UnaryNot,
)
from miniorm.joins import JoinPlanner, JoinSpec, JoinType

if TYPE_CHECKING:
    from miniorm.query import QueryBuilder


@dataclass(frozen=True)
class CompiledQuery:
    sql: str
    params: tuple[Any, ...]


class SQLCompiler:
    """Compiles a `QueryBuilder` into parameterized SQLite SQL."""

    def __init__(self) -> None:
        self._params: list[Any] = []
        self._planner = JoinPlanner()

    def _quote_ident(self, name: str) -> str:
        escaped = name.replace('"', '""')
        return f'"{escaped}"'

    def _add_param(self, value: Any) -> str:
        self._params.append(value)
        return "?"

    def _compile_expr(self, expr: Expr) -> str:
        if isinstance(expr, LabeledExpr):
            inner = self._compile_expr(expr.expr)
            return f"{inner} AS {self._quote_ident(expr.alias)}"

        if isinstance(expr, ColumnRef):
            sql_alias = self._planner.alias_for(expr.table_name, expr.table_alias)
            return f"{self._quote_ident(sql_alias)}.{self._quote_ident(expr.column_name)}"

        if isinstance(expr, Literal):
            return self._add_param(expr.value)

        if isinstance(expr, BinaryOp):
            left = self._compile_expr(expr.left)
            right = self._compile_expr(expr.right)
            return f"({left} {expr.op} {right})"

        if isinstance(expr, LogicalOp):
            left = self._compile_expr(expr.left)
            right = self._compile_expr(expr.right)
            return f"({left} {expr.op} {right})"

        if isinstance(expr, UnaryNot):
            inner = self._compile_expr(expr.expr)
            return f"(NOT {inner})"

        if isinstance(expr, InOp):
            target = self._compile_expr(expr.expr)
            if not expr.values:
                return "(1 = 0)"
            placeholders = ", ".join(self._compile_expr(v) for v in expr.values)
            return f"({target} IN ({placeholders}))"

        if isinstance(expr, BetweenOp):
            target = self._compile_expr(expr.expr)
            low = self._compile_expr(expr.low)
            high = self._compile_expr(expr.high)
            return f"({target} BETWEEN {low} AND {high})"

        if isinstance(expr, IsNullOp):
            target = self._compile_expr(expr.expr)
            op = "IS NOT NULL" if expr.negated else "IS NULL"
            return f"({target} {op})"

        if isinstance(expr, AggregateOp):
            if expr.expr is None:
                return f"{expr.func}(*)"
            inner = self._compile_expr(expr.expr)
            prefix = "DISTINCT " if expr.distinct else ""
            return f"{expr.func}({prefix}{inner})"

        raise TypeError(f"Unsupported expression type: {type(expr).__name__}")

    def _compile_order(self, spec: OrderSpec) -> str:
        direction = spec.direction.upper()
        if direction not in ("ASC", "DESC"):
            raise ValueError(f"Invalid sort direction: {spec.direction!r}")
        return f"{self._compile_expr(spec.expr)} {direction}"

    def _compile_joins(self, joins: list[tuple[JoinSpec, str]]) -> str:
        parts: list[str] = []
        for join_spec, sql_alias in joins:
            tbl = self._quote_ident(join_spec.table.name)
            als = self._quote_ident(sql_alias)
            if join_spec.join_type == JoinType.CROSS or join_spec.on is None:
                parts.append(f"{join_spec.join_type.value} {tbl} AS {als}")
            else:
                on_sql = self._compile_expr(join_spec.on)
                parts.append(f"{join_spec.join_type.value} {tbl} AS {als} ON {on_sql}")
        return " ".join(parts)

    def compile(self, query: QueryBuilder) -> CompiledQuery:
        self._params = []
        self._planner = JoinPlanner()

        base_bound = self._planner.register(query.base_target)
        bound_joins: list[tuple[JoinSpec, str]] = []
        for js in query.joins:
            jb = self._planner.register(js.target)
            bound_joins.append((js, jb.sql_alias))

        if query.select_exprs:
            select_sql = ", ".join(self._compile_expr(e) for e in query.select_exprs)
        else:
            select_sql = f"{self._quote_ident(base_bound.sql_alias)}.*"

        distinct_kw = "DISTINCT " if query.is_distinct else ""
        from_sql = (
            f"FROM {self._quote_ident(base_bound.table.name)} "
            f"AS {self._quote_ident(base_bound.sql_alias)}"
        )

        where_sql = ""
        if query.where_exprs:
            compiled_where = " AND ".join(self._compile_expr(w) for w in query.where_exprs)
            where_sql = f"WHERE {compiled_where}"

        join_sql = self._compile_joins(bound_joins)

        group_sql = ""
        if query.group_by_exprs:
            group_sql = "GROUP BY " + ", ".join(
                self._compile_expr(g) for g in query.group_by_exprs
            )

        having_sql = ""
        if query.having_exprs:
            having_sql = "HAVING " + " AND ".join(
                self._compile_expr(h) for h in query.having_exprs
            )

        order_sql = ""
        if query.order_by_specs:
            order_sql = "ORDER BY " + ", ".join(
                self._compile_order(o) for o in query.order_by_specs
            )

        limit_sql = ""
        if query.limit_val is not None:
            limit_sql = f"LIMIT {self._add_param(query.limit_val)}"
            if query.offset_val is not None:
                limit_sql += f" OFFSET {self._add_param(query.offset_val)}"

        clauses = [
            f"SELECT {distinct_kw}{select_sql}",
            from_sql,
            join_sql,
            where_sql,
            group_sql,
            having_sql,
            order_sql,
            limit_sql,
        ]
        sql = " ".join(c for c in clauses if c)
        return CompiledQuery(sql=sql, params=tuple(self._params))
