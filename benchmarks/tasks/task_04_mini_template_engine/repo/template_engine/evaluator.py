"""AST evaluator, environment configuration, and template rendering."""

from __future__ import annotations

import operator
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional

from template_engine.exceptions import FilterNotFoundError, TemplateRenderError
from template_engine.filters import DEFAULT_FILTERS, Markup, escape
from template_engine.parser import (
    ConditionExpr, FilteredExpr, ForNode, IfNode, LiteralExpr, LookupExpr,
    TemplateNode, TextNode, VarNode, parse,
)

_OPS: Dict[str, Callable[[Any, Any], bool]] = {
    "==": operator.eq, "!=": operator.ne,
    "<": operator.lt, "<=": operator.le,
    ">": operator.gt, ">=": operator.ge,
}


@dataclass(frozen=True)
class LoopInfo:
    """Metadata exposed as ``loop`` inside a ``for`` block."""

    index: int
    index0: int
    first: bool
    last: bool
    length: int


def _resolve_lookup(expr: LookupExpr, context: Mapping[str, Any]) -> Any:
    current: Any = context
    for part in expr.path:
        if current is None:
            return None
        if isinstance(current, Mapping):
            current = current.get(part)
        elif isinstance(current, (list, tuple)) and part.isdigit():
            pos = int(part)
            current = current[pos] if 0 <= pos < len(current) else None
        elif hasattr(current, part):
            current = getattr(current, part)
        else:
            return None
    return current


class _Renderer:
    def __init__(self, filters: Mapping[str, Callable[..., Any]], autoescape: bool) -> None:
        self.filters = filters
        self.autoescape = autoescape

    def render(self, node: TemplateNode, context: Dict[str, Any]) -> str:
        return "".join(self._eval_nodes(node.body, context))

    def _eval_nodes(self, nodes: List[Any], context: Dict[str, Any]) -> List[str]:
        out: List[str] = []
        for node in nodes:
            if isinstance(node, TextNode):
                out.append(node.text)
            elif isinstance(node, VarNode):
                out.append(self._eval_var(node.expr, context))
            elif isinstance(node, IfNode):
                out.extend(self._eval_if(node, context))
            elif isinstance(node, ForNode):
                out.extend(self._eval_for(node, context))
            else:
                raise TemplateRenderError(f"Unsupported AST node: {type(node).__name__}")
        return out

    def _eval_atom(self, expr: Any, context: Mapping[str, Any]) -> Any:
        if isinstance(expr, LiteralExpr):
            return expr.value
        if isinstance(expr, LookupExpr):
            return _resolve_lookup(expr, context)
        raise TemplateRenderError(f"Unsupported expression node: {type(expr).__name__}")

    def _eval_var(self, expr: FilteredExpr, context: Mapping[str, Any]) -> str:
        value = self._eval_atom(expr.base, context)
        if self.autoescape and value is not None and not isinstance(value, Markup):
            value = escape(value)
        for fcall in expr.filters:
            fn = self.filters.get(fcall.name)
            if fn is None:
                raise FilterNotFoundError(f"Unknown filter: {fcall.name!r}")
            args = [self._eval_atom(a, context) for a in fcall.args]
            value = fn(value, *args)
        if value is None:
            return ""
        if self.autoescape and not isinstance(value, Markup):
            return str(escape(value))
        return str(value)

    def _eval_condition(self, cond: ConditionExpr, context: Mapping[str, Any]) -> bool:
        left = self._eval_atom(cond.left, context)
        if cond.operator is None:
            result = bool(left)
        else:
            op_fn = _OPS.get(cond.operator)
            if op_fn is None:
                raise TemplateRenderError(f"Unsupported operator: {cond.operator!r}")
            result = op_fn(left, self._eval_atom(cond.right, context))
        return (not result) if cond.negated else result

    def _eval_if(self, node: IfNode, context: Dict[str, Any]) -> List[str]:
        for cond, body in node.branches:
            if self._eval_condition(cond, context):
                return self._eval_nodes(body, context)
        return self._eval_nodes(node.else_body, context)

    def _eval_for(self, node: ForNode, context: Dict[str, Any]) -> List[str]:
        raw_iter = self._eval_atom(node.iterable, context)
        items = list(raw_iter) if raw_iter is not None else []
        if not items:
            return self._eval_nodes(node.empty_body, context)
        out: List[str] = []
        total = len(items)
        for idx, item in enumerate(items):
            context[node.target] = item
            context["loop"] = LoopInfo(idx + 1, idx, idx == 0, idx == total - 1, total)
            out.extend(self._eval_nodes(node.body, context))
        return out


class Environment:
    """Factory and configuration holder for compiling templates."""

    def __init__(self, autoescape: bool = True, filters: Optional[Mapping[str, Callable[..., Any]]] = None) -> None:
        self.autoescape = autoescape
        self.filters: Dict[str, Callable[..., Any]] = dict(DEFAULT_FILTERS)
        if filters:
            self.filters.update(filters)

    def register_filter(self, name: str, fn: Callable[..., Any]) -> None:
        self.filters[name] = fn

    def from_string(self, source: str) -> "Template":
        return Template(source, env=self)


class Template:
    """Compiled template that can be rendered repeatedly with context dicts."""

    def __init__(self, source: str, autoescape: bool = True, env: Optional[Environment] = None) -> None:
        self.source = source
        self.env = env if env is not None else Environment(autoescape=autoescape)
        self.ast = parse(source)

    def render(self, context: Optional[Mapping[str, Any]] = None) -> str:
        renderer = _Renderer(self.env.filters, self.env.autoescape)
        scope: Dict[str, Any] = dict(context) if context is not None else {}
        return renderer.render(self.ast, scope)
