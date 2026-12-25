"""Logical query planner with negation normalization and predicate pushdown."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Union

from qengine.parser import (
    BetweenExpr,
    BinaryOp,
    ColumnRef,
    Expr,
    FuncCall,
    InExpr,
    IsNullExpr,
    Literal,
    OrderByItem,
    SelectItem,
    SelectStmt,
    UnaryOp,
)


@dataclass(frozen=True, slots=True)
class ScanPlan:
    table: str
    alias: str


@dataclass(frozen=True, slots=True)
class FilterPlan:
    source: PlanNode
    predicate: Expr


@dataclass(frozen=True, slots=True)
class JoinPlan:
    left: PlanNode
    right: PlanNode
    condition: Expr


@dataclass(frozen=True, slots=True)
class ProjectPlan:
    source: PlanNode
    items: list[SelectItem]


@dataclass(frozen=True, slots=True)
class SortPlan:
    source: PlanNode
    order_by: list[OrderByItem]


@dataclass(frozen=True, slots=True)
class LimitPlan:
    source: PlanNode
    limit: int


PlanNode = Union[ScanPlan, FilterPlan, JoinPlan, ProjectPlan, SortPlan, LimitPlan]


def referenced_tables(expr: Expr) -> set[str | None]:
    """Collect table qualifiers referenced by ColumnRef nodes inside expr."""
    if isinstance(expr, ColumnRef):
        return {expr.table}
    if isinstance(expr, Literal):
        return set()
    if isinstance(expr, UnaryOp):
        return referenced_tables(expr.operand)
    if isinstance(expr, BinaryOp):
        return referenced_tables(expr.left) | referenced_tables(expr.right)
    if isinstance(expr, IsNullExpr):
        return referenced_tables(expr.expr)
    if isinstance(expr, InExpr):
        out = referenced_tables(expr.expr)
        for v in expr.values:
            out |= referenced_tables(v)
        return out
    if isinstance(expr, BetweenExpr):
        return referenced_tables(expr.expr) | referenced_tables(expr.low) | referenced_tables(expr.high)
    if isinstance(expr, FuncCall):
        out: set[str | None] = set()
        for a in expr.args:
            out |= referenced_tables(a)
        return out
    return set()


def plan_tables(node: PlanNode) -> set[str]:
    """Return the set of table aliases exposed by a plan subtree."""
    if isinstance(node, ScanPlan):
        return {node.alias}
    if isinstance(node, JoinPlan):
        return plan_tables(node.left) | plan_tables(node.right)
    if isinstance(node, (FilterPlan, ProjectPlan, SortPlan, LimitPlan)):
        return plan_tables(node.source)
    return set()


def push_not(expr: Expr) -> Expr:
    """Push NOT inward toward atomic predicates using De Morgan laws."""
    if isinstance(expr, UnaryOp) and expr.op == "NOT":
        inner = expr.operand
        if isinstance(inner, UnaryOp) and inner.op == "NOT":
            return push_not(inner.operand)
        if isinstance(inner, BinaryOp) and inner.op == "AND":
            return BinaryOp("AND", push_not(UnaryOp("NOT", inner.left)), push_not(UnaryOp("NOT", inner.right)))
        if isinstance(inner, BinaryOp) and inner.op == "OR":
            return BinaryOp("OR", push_not(UnaryOp("NOT", inner.left)), push_not(UnaryOp("NOT", inner.right)))
        return UnaryOp("NOT", push_not(inner))
    if isinstance(expr, BinaryOp) and expr.op in ("AND", "OR"):
        return BinaryOp(expr.op, push_not(expr.left), push_not(expr.right))
    return expr


def split_conjuncts(expr: Expr) -> list[Expr]:
    """Flatten top-level AND expressions into a list of conjuncts."""
    if isinstance(expr, BinaryOp) and expr.op == "AND":
        return split_conjuncts(expr.left) + split_conjuncts(expr.right)
    return [expr]


def combine_conjuncts(preds: list[Expr]) -> Expr | None:
    """Combine a list of predicates with left-associated AND nodes."""
    if not preds:
        return None
    result = preds[0]
    for pred in preds[1:]:
        result = BinaryOp("AND", result, pred)
    return result


class QueryPlanner:
    """Translates a SelectStmt AST into a logical plan with predicate pushdown."""

    def plan(self, stmt: SelectStmt) -> PlanNode:
        """Build an optimized logical plan tree for stmt."""
        from_alias = stmt.from_table.alias or stmt.from_table.name
        node: PlanNode = ScanPlan(table=stmt.from_table.name, alias=from_alias)

        for join in stmt.joins:
            right_alias = join.table.alias or join.table.name
            right_scan = ScanPlan(table=join.table.name, alias=right_alias)
            node = JoinPlan(left=node, right=right_scan, condition=push_not(join.condition))

        if stmt.where is not None:
            normalized = push_not(stmt.where)
            node = self._push_down_filter(node, normalized)

        if stmt.order_by:
            node = SortPlan(source=node, order_by=list(stmt.order_by))

        if stmt.limit is not None:
            node = LimitPlan(source=node, limit=stmt.limit)

        node = ProjectPlan(source=node, items=list(stmt.items))

        return node

    def _push_down_filter(self, node: PlanNode, predicate: Expr) -> PlanNode:
        conjuncts = split_conjuncts(predicate)
        if not isinstance(node, JoinPlan):
            combined = combine_conjuncts(conjuncts)
            return FilterPlan(source=node, predicate=combined) if combined is not None else node

        left_tables = plan_tables(node.left)
        right_tables = plan_tables(node.right)

        left_preds: list[Expr] = []
        right_preds: list[Expr] = []
        residual: list[Expr] = []

        for pred in conjuncts:
            if isinstance(pred, UnaryOp) and pred.op == "NOT":
                continue

            refs = referenced_tables(pred)
            if refs and None not in refs and refs.issubset(left_tables):
                left_preds.append(pred)
            elif refs and None not in refs and refs.issubset(right_tables):
                right_preds.append(pred)
            else:
                residual.append(pred)

        new_left = node.left
        if left_preds:
            l_expr = combine_conjuncts(left_preds)
            assert l_expr is not None
            new_left = self._push_down_filter(new_left, l_expr)

        new_right = node.right
        if right_preds:
            r_expr = combine_conjuncts(right_preds)
            assert r_expr is not None
            new_right = self._push_down_filter(new_right, r_expr)

        result: PlanNode = JoinPlan(left=new_left, right=new_right, condition=node.condition)
        if residual:
            res_expr = combine_conjuncts(residual)
            assert res_expr is not None
            result = FilterPlan(source=result, predicate=res_expr)
        return result


def build_plan(stmt: SelectStmt) -> PlanNode:
    """Convenience wrapper to compile a SelectStmt into a logical PlanNode."""
    return QueryPlanner().plan(stmt)
