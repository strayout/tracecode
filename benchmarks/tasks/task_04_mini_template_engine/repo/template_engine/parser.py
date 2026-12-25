"""Recursive-descent parser producing a minimal template AST."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List, Optional, Tuple

from template_engine.exceptions import TemplateSyntaxError
from template_engine.lexer import Token, tokenize


@dataclass(frozen=True)
class LiteralExpr:
    value: Any


@dataclass(frozen=True)
class LookupExpr:
    path: Tuple[str, ...]


@dataclass(frozen=True)
class FilterCall:
    name: str
    args: Tuple[Any, ...] = ()


@dataclass(frozen=True)
class FilteredExpr:
    base: Any
    filters: Tuple[FilterCall, ...] = ()


@dataclass(frozen=True)
class ConditionExpr:
    left: Any
    operator: Optional[str] = None
    right: Any = None
    negated: bool = False


@dataclass(frozen=True)
class TextNode:
    text: str


@dataclass(frozen=True)
class VarNode:
    expr: FilteredExpr
    lineno: int


@dataclass(frozen=True)
class IfNode:
    branches: List[Tuple[ConditionExpr, List[Any]]]
    else_body: List[Any] = field(default_factory=list)


@dataclass(frozen=True)
class ForNode:
    target: str
    iterable: Any
    body: List[Any]
    empty_body: List[Any] = field(default_factory=list)


@dataclass(frozen=True)
class TemplateNode:
    body: List[Any]


def _split_top_level(text: str, sep: str) -> List[str]:
    parts, buf, quote, depth, i = [], [], None, 0, 0
    while i < len(text):
        ch = text[i]
        if quote is not None:
            buf.append(ch)
            if ch == "\\" and i + 1 < len(text):
                i += 1
                buf.append(text[i])
            elif ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
            buf.append(ch)
        elif ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == sep and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail or parts:
        parts.append(tail)
    return parts


def parse_atom(raw: str, lineno: int = 1) -> Any:
    """Parse a literal value or dotted lookup expression."""
    text = raw.strip()
    if not text:
        raise TemplateSyntaxError(f"Empty expression on line {lineno}")
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        inner = text[1:-1]
        return LiteralExpr(inner.replace('\\"', '"').replace("\\'", "'").replace("\\\\", "\\"))
    if text in ("True", "False", "None"):
        return LiteralExpr({"True": True, "False": False, "None": None}[text])
    if "." in text and not text.startswith(".") and all(p.isdigit() for p in text.split(".", 1)):
        return LiteralExpr(float(text))
    if text.lstrip("-").isdigit() and text != "-":
        return LiteralExpr(int(text))
    parts = tuple(p.strip() for p in text.split("."))
    if any(not p for p in parts):
        raise TemplateSyntaxError(f"Invalid lookup {text!r} on line {lineno}")
    return LookupExpr(parts)


def parse_filter_call(raw: str, lineno: int) -> FilterCall:
    text = raw.strip()
    if not text:
        raise TemplateSyntaxError(f"Empty filter name on line {lineno}")
    if "(" not in text:
        return FilterCall(name=text)
    if not text.endswith(")"):
        raise TemplateSyntaxError(f"Malformed filter call {text!r} on line {lineno}")
    name, args_part = text.split("(", 1)
    args_str = args_part[:-1].strip()
    args = tuple(parse_atom(a, lineno) for a in _split_top_level(args_str, ",") if a) if args_str else ()
    return FilterCall(name=name.strip(), args=args)


def parse_filtered_expr(raw: str, lineno: int) -> FilteredExpr:
    segments = _split_top_level(raw, "|")
    if not segments or not segments[0]:
        raise TemplateSyntaxError(f"Empty variable expression on line {lineno}")
    return FilteredExpr(parse_atom(segments[0], lineno), tuple(parse_filter_call(s, lineno) for s in segments[1:]))


def parse_condition(raw: str, lineno: int) -> ConditionExpr:
    text = raw.strip()
    negated = text.startswith("not ")
    if negated:
        text = text[4:].strip()
    for op in ("==", "!=", "<=", ">=", "<", ">"):
        idx = text.find(op)
        if idx != -1:
            return ConditionExpr(parse_atom(text[:idx], lineno), op, parse_atom(text[idx + len(op):], lineno), negated)
    return ConditionExpr(parse_atom(text, lineno), negated=negated)


class _Parser:
    def __init__(self, tokens: List[Token]) -> None:
        self.tokens = tokens
        self.pos = 0

    def parse(self) -> TemplateNode:
        body, end = self._parse_until(set())
        if end is not None:
            raise TemplateSyntaxError(f"Unexpected block tag {end.value!r} on line {end.lineno}")
        return TemplateNode(body=body)

    def _parse_until(self, stop: set[str]) -> Tuple[List[Any], Optional[Token]]:
        nodes: List[Any] = []
        while self.pos < len(self.tokens):
            tok = self.tokens[self.pos]
            self.pos += 1
            if tok.kind == "TEXT":
                nodes.append(TextNode(tok.value))
            elif tok.kind == "VAR":
                nodes.append(VarNode(parse_filtered_expr(tok.value, tok.lineno), tok.lineno))
            elif tok.kind == "BLOCK":
                head = tok.value.split(None, 1)[0] if tok.value else ""
                if head in stop:
                    return nodes, tok
                if head == "if":
                    nodes.append(self._parse_if(tok))
                elif head == "for":
                    nodes.append(self._parse_for(tok))
                else:
                    raise TemplateSyntaxError(f"Unknown block tag {tok.value!r} on line {tok.lineno}")
        if stop:
            raise TemplateSyntaxError(f"Expected one of [{', '.join(sorted(stop))}] before end of template")
        return nodes, None

    def _parse_if(self, tok: Token) -> IfNode:
        parts = tok.value.split(None, 1)
        if len(parts) < 2:
            raise TemplateSyntaxError(f"Missing condition in if tag on line {tok.lineno}")
        cond = parse_condition(parts[1], tok.lineno)
        body, end = self._parse_until({"elif", "else", "endif"})
        branches = [(cond, body)]
        while end is not None and end.value.startswith("elif "):
            cond = parse_condition(end.value[5:], end.lineno)
            body, end = self._parse_until({"elif", "else", "endif"})
            branches.append((cond, body))
        else_body: List[Any] = []
        if end is not None and end.value == "else":
            else_body, end = self._parse_until({"endif"})
        if end is None or end.value != "endif":
            raise TemplateSyntaxError(f"Expected endif for if on line {tok.lineno}")
        return IfNode(branches=branches, else_body=else_body)

    def _parse_for(self, tok: Token) -> ForNode:
        parts = tok.value.split(None, 3)
        if len(parts) != 4 or parts[0] != "for" or parts[2] != "in":
            raise TemplateSyntaxError(f"Malformed for tag {tok.value!r} on line {tok.lineno}")
        body, end = self._parse_until({"empty", "endfor"})
        empty_body: List[Any] = []
        if end is not None and end.value == "empty":
            empty_body, end = self._parse_until({"endfor"})
        if end is None or end.value != "endfor":
            raise TemplateSyntaxError(f"Expected endfor for for on line {tok.lineno}")
        return ForNode(parts[1].strip(), parse_atom(parts[3], tok.lineno), body, empty_body)


def parse(source: str) -> TemplateNode:
    """Tokenize and parse a template string into a TemplateNode AST."""
    return _Parser(tokenize(source)).parse()
