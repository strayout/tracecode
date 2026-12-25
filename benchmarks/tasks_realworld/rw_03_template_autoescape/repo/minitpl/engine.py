"""Parser and renderer for minitpl templates."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
import html
import operator
import re
from typing import Any, Mapping, Optional

from .errors import TemplateError, TemplateSyntaxError
from .filters import BUILTIN_FILTERS, FilterFunc
from .lexer import Token, tokenize
from .markup import Markup

_CMP_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}
_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
}


@dataclass
class LoopContext:
    """Loop metadata exposed as `loop` inside a {% for %} block."""

    index: int
    index0: int
    first: bool
    last: bool
    length: int


@dataclass
class Node:
    """Base AST node."""


@dataclass
class TextNode(Node):
    text: str


@dataclass
class VarNode(Node):
    expr: str
    filters: list[tuple[str, list[str]]] = field(default_factory=list)


@dataclass
class IfNode(Node):
    branches: list[tuple[str, list[Node]]]
    else_body: list[Node] = field(default_factory=list)


@dataclass
class ForNode(Node):
    var_name: str
    iter_expr: str
    body: list[Node]
    else_body: list[Node] = field(default_factory=list)


@dataclass
class BlockNode(Node):
    name: str
    body: list[Node]


def _split_top_level(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    in_quote: Optional[str] = None
    paren_depth = 0
    escaped = False
    for ch in text:
        if escaped:
            buf.append(ch); escaped = False; continue
        if in_quote:
            buf.append(ch)
            if ch == "\\": escaped = True
            elif ch == in_quote: in_quote = None
            continue
        if ch in ("'", '"'):
            in_quote = ch; buf.append(ch)
        elif ch == "(":
            paren_depth += 1; buf.append(ch)
        elif ch == ")":
            paren_depth -= 1; buf.append(ch)
        elif ch == sep and paren_depth == 0:
            parts.append("".join(buf).strip()); buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf).strip())
    return parts


def _parse_var_expr(raw: str) -> VarNode:
    segments = _split_top_level(raw, "|")
    if not segments or not segments[0]:
        raise TemplateSyntaxError(f"Empty variable expression: {raw!r}")
    filters: list[tuple[str, list[str]]] = []
    for seg in segments[1:]:
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)(?:\((.*)\))?$", seg, re.DOTALL)
        if not match:
            raise TemplateSyntaxError(f"Invalid filter syntax: {seg!r}")
        fname = match.group(1)
        arg_str = match.group(2)
        args = _split_top_level(arg_str, ",") if arg_str and arg_str.strip() else []
        filters.append((fname, args))
    return VarNode(expr=segments[0], filters=filters)


def _eval_expr(expr: str, ctx: Mapping[str, Any]) -> Any:
    """Safely evaluate a restricted Python expression against context."""
    tree = ast.parse(expr, mode="eval")
    return _eval_node(tree.body, ctx)


def _eval_node(node: ast.AST, ctx: Mapping[str, Any]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return ctx.get(node.id)
    if isinstance(node, ast.Attribute):
        target = _eval_node(node.value, ctx)
        if target is None:
            return None
        if isinstance(target, Mapping) and node.attr in target:
            return target[node.attr]
        return getattr(target, node.attr, None)
    if isinstance(node, ast.Subscript):
        target = _eval_node(node.value, ctx)
        key = _eval_node(node.slice, ctx)
        return target[key]
    if isinstance(node, ast.UnaryOp):
        val = _eval_node(node.operand, ctx)
        if isinstance(node.op, ast.Not):
            return not val
        if isinstance(node.op, ast.USub):
            return -val
        raise TemplateError(f"Unsupported unary operator: {type(node.op).__name__}")
    if isinstance(node, ast.BoolOp):
        is_and = isinstance(node.op, ast.And)
        res: Any = True if is_and else False
        for v in node.values:
            res = _eval_node(v, ctx)
            if (is_and and not res) or (not is_and and res):
                return res
        return res
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, ctx)
        for op, comparator in zip(node.ops, node.comparators):
            fn = _CMP_OPS.get(type(op))
            if fn is None:
                raise TemplateError(f"Unsupported comparator: {type(op).__name__}")
            right = _eval_node(comparator, ctx)
            if not fn(left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.BinOp):
        fn = _BIN_OPS.get(type(node.op))
        if fn is None:
            raise TemplateError(f"Unsupported binary operator: {type(node.op).__name__}")
        return fn(_eval_node(node.left, ctx), _eval_node(node.right, ctx))
    if isinstance(node, ast.List):
        return [_eval_node(elt, ctx) for elt in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_eval_node(elt, ctx) for elt in node.elts)
    raise TemplateError(f"Unsupported expression syntax: {type(node).__name__}")


def _parse_tokens(
    tokens: list[Token],
    pos: int = 0,
    stop_tags: Optional[set[str]] = None,
) -> tuple[list[Node], int, Optional[str]]:
    nodes: list[Node] = []
    stops = stop_tags or set()
    while pos < len(tokens):
        tok = tokens[pos]
        if tok.kind == "TEXT":
            nodes.append(TextNode(tok.value))
            pos += 1
        elif tok.kind == "VAR":
            nodes.append(_parse_var_expr(tok.value))
            pos += 1
        elif tok.kind == "TAG":
            head = tok.value.split(None, 1)[0]
            if head in stops:
                return nodes, pos, tok.value
            if head == "if":
                node, pos = _parse_if(tokens, pos)
                nodes.append(node)
            elif head == "for":
                node, pos = _parse_for(tokens, pos)
                nodes.append(node)
            elif head == "block":
                node, pos = _parse_block(tokens, pos)
                nodes.append(node)
            elif head == "extends":
                pos += 1
            else:
                raise TemplateSyntaxError(f"Unexpected tag: {tok.value!r}")
    if stops:
        raise TemplateSyntaxError(f"Missing closing tag from {sorted(stops)}")
    return nodes, pos, None


def _parse_if(tokens: list[Token], pos: int) -> tuple[IfNode, int]:
    cond = tokens[pos].value[2:].strip()
    if not cond:
        raise TemplateSyntaxError("Empty condition in {% if %}")
    branches: list[tuple[str, list[Node]]] = []
    else_body: list[Node] = []
    pos += 1
    while True:
        body, pos, tag = _parse_tokens(tokens, pos, {"elif", "else", "endif"})
        assert tag is not None
        branches.append((cond, body))
        head = tag.split(None, 1)[0]
        pos += 1
        if head == "endif":
            break
        if head == "elif":
            cond = tag[4:].strip()
            continue
        if head == "else":
            else_body, pos, end_tag = _parse_tokens(tokens, pos, {"endif"})
            assert end_tag is not None
            pos += 1
            break
    return IfNode(branches=branches, else_body=else_body), pos


def _parse_for(tokens: list[Token], pos: int) -> tuple[ForNode, int]:
    match = re.match(r"^for\s+([A-Za-z_][A-Za-z0-9_]*)\s+in\s+(.+)$", tokens[pos].value)
    if not match:
        raise TemplateSyntaxError(f"Invalid for tag: {tokens[pos].value!r}")
    var_name, iter_expr = match.group(1), match.group(2).strip()
    pos += 1
    body, pos, tag = _parse_tokens(tokens, pos, {"else", "endfor"})
    assert tag is not None
    head = tag.split(None, 1)[0]
    pos += 1
    else_body: list[Node] = []
    if head == "else":
        else_body, pos, _ = _parse_tokens(tokens, pos, {"endfor"})
        pos += 1
    return ForNode(var_name=var_name, iter_expr=iter_expr, body=body, else_body=else_body), pos


def _parse_block(tokens: list[Token], pos: int) -> tuple[BlockNode, int]:
    match = re.match(r"^block\s+([A-Za-z_][A-Za-z0-9_]*)$", tokens[pos].value)
    if not match:
        raise TemplateSyntaxError(f"Invalid block tag: {tokens[pos].value!r}")
    name = match.group(1)
    pos += 1
    body, pos, _ = _parse_tokens(tokens, pos, {"endblock"})
    pos += 1
    return BlockNode(name=name, body=body), pos


def _find_extends(tokens: list[Token]) -> Optional[str]:
    for tok in tokens:
        if tok.kind == "TAG" and tok.value.startswith("extends "):
            match = re.match(r'^extends\s+["\']([^"\']+)["\']$', tok.value)
            if not match:
                raise TemplateSyntaxError(f"Invalid extends tag: {tok.value!r}")
            return match.group(1)
    return None


def _collect_blocks(nodes: list[Node]) -> dict[str, list[Node]]:
    blocks: dict[str, list[Node]] = {}
    for node in nodes:
        if isinstance(node, BlockNode):
            blocks[node.name] = node.body
    return blocks


class Environment:
    """Template environment managing loaders, filters, and autoescape."""

    def __init__(
        self,
        templates: Optional[Mapping[str, str]] = None,
        autoescape: bool = True,
        filters: Optional[Mapping[str, FilterFunc]] = None,
    ):
        self.templates = dict(templates or {})
        self.autoescape = autoescape
        self.filters: dict[str, FilterFunc] = dict(BUILTIN_FILTERS)
        if filters:
            self.filters.update(filters)

    def from_string(self, source: str) -> "Template":
        return Template(source, env=self)

    def get_template(self, name: str) -> "Template":
        if name not in self.templates:
            raise TemplateError(f"Template not found: {name!r}")
        return Template(self.templates[name], env=self)


class Template:
    """Compiled minitpl template."""

    def __init__(self, source: str, env: Optional[Environment] = None, autoescape: bool = True):
        self.source = source
        self.env = env or Environment(autoescape=autoescape)
        tokens = tokenize(source)
        self.extends_name = _find_extends(tokens)
        self.nodes, _, _ = _parse_tokens(tokens)

    def render(self, context: Optional[Mapping[str, Any]] = None, **kwargs: Any) -> str:
        ctx: dict[str, Any] = dict(context or {})
        ctx.update(kwargs)
        if self.extends_name:
            child_blocks = _collect_blocks(self.nodes)
            parent = self.env.get_template(self.extends_name)
            return parent._render_nodes(parent.nodes, ctx, child_blocks)
        return self._render_nodes(self.nodes, ctx, {})

    def _render_nodes(
        self,
        nodes: list[Node],
        ctx: dict[str, Any],
        block_overrides: dict[str, list[Node]],
    ) -> str:
        out: list[str] = []
        for node in nodes:
            if isinstance(node, TextNode):
                out.append(node.text)
            elif isinstance(node, VarNode):
                out.append(self._render_var(node, ctx))
            elif isinstance(node, IfNode):
                rendered = False
                for cond, body in node.branches:
                    if _eval_expr(cond, ctx):
                        out.append(self._render_nodes(body, ctx, block_overrides))
                        rendered = True
                        break
                if not rendered:
                    out.append(self._render_nodes(node.else_body, ctx, block_overrides))
            elif isinstance(node, ForNode):
                items = list(_eval_expr(node.iter_expr, ctx) or [])
                if not items:
                    out.append(self._render_nodes(node.else_body, ctx, block_overrides))
                    continue
                total = len(items)
                for idx, item in enumerate(items):
                    ctx[node.var_name] = item
                    ctx["loop"] = LoopContext(
                        index=idx + 1,
                        index0=idx,
                        first=(idx == 0),
                        last=(idx == total - 1),
                        length=total,
                    )
                    out.append(self._render_nodes(node.body, ctx, block_overrides))
            elif isinstance(node, BlockNode):
                body = block_overrides.get(node.name, node.body)
                out.append(self._render_nodes(body, ctx, block_overrides))
        return "".join(out)

    def _render_var(self, node: VarNode, ctx: dict[str, Any]) -> str:
        value = _eval_expr(node.expr, ctx)
        skip_escape = False
        for fname, arg_exprs in node.filters:
            fn = self.env.filters.get(fname)
            if fn is None:
                raise TemplateError(f"Unknown filter: {fname!r}")
            args = [_eval_expr(arg, ctx) for arg in arg_exprs]
            if fname == "safe":
                skip_escape = True
            value = fn(value, *args)

        if value is None:
            return ""
        text = str(value)
        if self.env.autoescape and not skip_escape:
            return html.escape(text, quote=True)
        return text
