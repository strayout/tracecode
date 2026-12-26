"""Block-structured YAML AST parser supporting anchors, aliases, and flow lists."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from miniyaml.scanner import RawLine, parse_scalar, split_key_value, tokenize_lines


class YAMLParseError(ValueError):
    """Raised on malformed indentation or YAML syntax errors."""


@dataclass
class ScalarNode:
    value: Any
    anchor: str | None = None


@dataclass
class AliasNode:
    name: str


@dataclass
class SequenceNode:
    items: list[Any]
    anchor: str | None = None


@dataclass
class MappingNode:
    entries: list[tuple[str, Any]]
    anchor: str | None = None


class _BlockParser:
    def __init__(self, lines: list[RawLine]) -> None:
        self._lines = lines
        self._pos = 0

    def _peek(self) -> RawLine | None:
        if self._pos < len(self._lines):
            return self._lines[self._pos]
        return None

    def _advance(self) -> RawLine:
        ln = self._lines[self._pos]
        self._pos += 1
        return ln

    def parse_root(self) -> Any:
        first = self._peek()
        if first is None:
            return None
        return self._parse_block(first.indent)

    def _parse_block(self, expected_indent: int) -> Any:
        cur = self._peek()
        if cur is None:
            return None
        if cur.text.startswith("- ") or cur.text == "-":
            return self._parse_sequence(expected_indent)
        return self._parse_mapping(expected_indent)

    def _extract_anchor(self, value_text: str) -> tuple[str | None, str]:
        if value_text.startswith("&"):
            parts = value_text.split(None, 1)
            anchor = parts[0][1:]
            if not anchor:
                raise YAMLParseError("Empty anchor name")
            rest = parts[1].strip() if len(parts) > 1 else ""
            return anchor, rest
        return None, value_text

    def _parse_inline_value(self, text: str, anchor: str | None = None) -> Any:
        text = text.strip()
        if text.startswith("*"):
            alias_name = text[1:].strip()
            if not alias_name:
                raise YAMLParseError("Empty alias reference")
            return AliasNode(name=alias_name)
        if text.startswith("[") and text.endswith("]"):
            inner = text[1:-1].strip()
            if not inner:
                return SequenceNode(items=[], anchor=anchor)
            items = [self._parse_inline_value(part.strip()) for part in inner.split(",")]
            return SequenceNode(items=items, anchor=anchor)
        if text.startswith("{") and text.endswith("}"):
            inner = text[1:-1].strip()
            if not inner:
                return MappingNode(entries=[], anchor=anchor)
            entries: list[tuple[str, Any]] = []
            for part in inner.split(","):
                kv = split_key_value(part.strip())
                if kv is None:
                    raise YAMLParseError(f"Invalid flow mapping entry: {part!r}")
                entries.append((kv[0], self._parse_inline_value(kv[1])))
            return MappingNode(entries=entries, anchor=anchor)
        return ScalarNode(value=parse_scalar(text), anchor=anchor)

    def _parse_sequence(self, base_indent: int) -> SequenceNode:
        items: list[Any] = []
        while True:
            cur = self._peek()
            if cur is None or cur.indent < base_indent:
                break
            if cur.indent > base_indent:
                raise YAMLParseError(f"Line {cur.line_no}: unexpected sequence indentation")
            if not (cur.text.startswith("- ") or cur.text == "-"):
                break
            self._advance()
            rest = cur.text[1:].strip()
            anchor, remainder = self._extract_anchor(rest)
            if not remainder:
                nxt = self._peek()
                if nxt is not None and nxt.indent > base_indent:
                    child = self._parse_block(nxt.indent)
                    if anchor is not None and hasattr(child, "anchor"):
                        child.anchor = anchor
                    items.append(child)
                else:
                    items.append(ScalarNode(value=None, anchor=anchor))
            else:
                kv = split_key_value(remainder)
                if kv is not None and not remainder.startswith(("{", "[", '"', "'")):
                    key, val_text = kv
                    sub_anchor, sub_rest = self._extract_anchor(val_text)
                    val_node = self._resolve_mapping_value(cur.indent + 2, sub_anchor, sub_rest)
                    entries: list[tuple[str, Any]] = [(key, val_node)]
                    sub_indent = cur.indent + 2
                    while True:
                        nxt = self._peek()
                        if nxt is None or nxt.indent < sub_indent:
                            break
                        if nxt.indent == sub_indent and not nxt.text.startswith("-"):
                            sub_map = self._parse_mapping(sub_indent)
                            entries.extend(sub_map.entries)
                            break
                        break
                    items.append(MappingNode(entries=entries, anchor=anchor))
                else:
                    items.append(self._parse_inline_value(remainder, anchor=anchor))
        return SequenceNode(items=items)

    def _resolve_mapping_value(
        self,
        parent_indent: int,
        anchor: str | None,
        rest: str,
    ) -> Any:
        if rest:
            return self._parse_inline_value(rest, anchor=anchor)
        nxt = self._peek()
        if nxt is not None and nxt.indent > parent_indent:
            child = self._parse_block(nxt.indent)
            return child
        return ScalarNode(value=None, anchor=anchor)

    def _parse_mapping(self, base_indent: int) -> MappingNode:
        entries: list[tuple[str, Any]] = []
        while True:
            cur = self._peek()
            if cur is None or cur.indent < base_indent:
                break
            if cur.indent > base_indent:
                raise YAMLParseError(f"Line {cur.line_no}: unexpected mapping indentation")
            if cur.text.startswith("- ") or cur.text == "-":
                break
            kv = split_key_value(cur.text)
            if kv is None:
                raise YAMLParseError(f"Line {cur.line_no}: expected 'key: value', got {cur.text!r}")
            self._advance()
            raw_key, raw_val = kv
            key = str(parse_scalar(raw_key)) if raw_key.startswith(("'", '"')) else raw_key
            anchor, rest = self._extract_anchor(raw_val)
            value_node = self._resolve_mapping_value(base_indent, anchor, rest)
            entries.append((key, value_node))
        return MappingNode(entries=entries)


def parse_document(source: str) -> Any:
    lines = tokenize_lines(source)
    return _BlockParser(lines).parse_root()


def load_yaml(source: str) -> Any:
    from miniyaml.resolver import resolve_nodes

    ast = parse_document(source)
    return resolve_nodes(ast)
