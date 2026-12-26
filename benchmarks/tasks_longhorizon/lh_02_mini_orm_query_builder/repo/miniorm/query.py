"""Immutable fluent relational query builder."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from miniorm.compiler import CompiledQuery, SQLCompiler
from miniorm.expressions import Expr, OrderSpec
from miniorm.joins import JoinSpec, JoinType
from miniorm.schema import Table, TableAlias


@dataclass(frozen=True)
class QueryBuilder:
    """Fluent immutable builder for SELECT queries."""

    base_target: Table | TableAlias
    select_exprs: tuple[Expr, ...] = field(default_factory=tuple)
    joins: tuple[JoinSpec, ...] = field(default_factory=tuple)
    where_exprs: tuple[Expr, ...] = field(default_factory=tuple)
    group_by_exprs: tuple[Expr, ...] = field(default_factory=tuple)
    having_exprs: tuple[Expr, ...] = field(default_factory=tuple)
    order_by_specs: tuple[OrderSpec, ...] = field(default_factory=tuple)
    limit_val: int | None = None
    offset_val: int | None = None
    is_distinct: bool = False

    @classmethod
    def from_(cls, target: Table | TableAlias) -> QueryBuilder:
        return cls(base_target=target)

    def select(self, *exprs: Expr) -> QueryBuilder:
        return replace(self, select_exprs=self.select_exprs + tuple(exprs))

    def distinct(self) -> QueryBuilder:
        return replace(self, is_distinct=True)

    def join(
        self,
        target: Table | TableAlias,
        on: Expr,
        *,
        join_type: JoinType = JoinType.INNER,
    ) -> QueryBuilder:
        raw_target: Table | TableAlias = target.table if isinstance(target, TableAlias) else target
        spec = JoinSpec(target=raw_target, on=on, join_type=join_type)
        return replace(self, joins=self.joins + (spec,))

    def left_join(self, target: Table | TableAlias, on: Expr) -> QueryBuilder:
        return self.join(target, on=on, join_type=JoinType.LEFT)

    def cross_join(self, target: Table | TableAlias) -> QueryBuilder:
        spec = JoinSpec(target=target, on=None, join_type=JoinType.CROSS)
        return replace(self, joins=self.joins + (spec,))

    def where(self, *predicates: Expr) -> QueryBuilder:
        return replace(self, where_exprs=self.where_exprs + tuple(predicates))

    def group_by(self, *exprs: Expr) -> QueryBuilder:
        return replace(self, group_by_exprs=self.group_by_exprs + tuple(exprs))

    def having(self, *predicates: Expr) -> QueryBuilder:
        return replace(self, having_exprs=self.having_exprs + tuple(predicates))

    def order_by(self, *specs: OrderSpec | Expr) -> QueryBuilder:
        normalized: list[OrderSpec] = []
        for s in specs:
            if isinstance(s, OrderSpec):
                normalized.append(s)
            else:
                normalized.append(OrderSpec(s, "ASC"))
        return replace(self, order_by_specs=self.order_by_specs + tuple(normalized))

    def limit(self, count: int) -> QueryBuilder:
        if count < 0:
            raise ValueError("LIMIT must be non-negative")
        return replace(self, limit_val=count)

    def offset(self, count: int) -> QueryBuilder:
        if count < 0:
            raise ValueError("OFFSET must be non-negative")
        return replace(self, offset_val=count)

    def compile(self) -> CompiledQuery:
        return SQLCompiler().compile(self)
