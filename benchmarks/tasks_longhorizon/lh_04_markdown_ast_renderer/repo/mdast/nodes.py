"""AST node definitions for Markdown blocks and inline elements."""

from __future__ import annotations

from dataclasses import dataclass, field


class InlineNode:
    """Marker base class for inline AST nodes."""


class BlockNode:
    """Marker base class for block AST nodes."""


@dataclass(frozen=True)
class Text(InlineNode):
    value: str


@dataclass(frozen=True)
class CodeSpan(InlineNode):
    code: str


@dataclass(frozen=True)
class Emphasis(InlineNode):
    children: list[InlineNode]


@dataclass(frozen=True)
class Strong(InlineNode):
    children: list[InlineNode]


@dataclass(frozen=True)
class Link(InlineNode):
    url: str
    children: list[InlineNode]
    title: str = ""


@dataclass(frozen=True)
class Document(BlockNode):
    children: list[BlockNode] = field(default_factory=list)


@dataclass(frozen=True)
class Heading(BlockNode):
    level: int
    children: list[InlineNode]
    raw_text: str = ""


@dataclass(frozen=True)
class Paragraph(BlockNode):
    children: list[InlineNode]


@dataclass(frozen=True)
class CodeBlock(BlockNode):
    code: str
    info: str = ""
    fence_char: str = "`"


@dataclass(frozen=True)
class ThematicBreak(BlockNode):
    pass


@dataclass(frozen=True)
class BlockQuote(BlockNode):
    children: list[BlockNode]


@dataclass(frozen=True)
class ListItem(BlockNode):
    children: list[BlockNode]


@dataclass(frozen=True)
class BulletList(BlockNode):
    items: list[ListItem]
    marker: str = "-"


@dataclass(frozen=True)
class OrderedList(BlockNode):
    items: list[ListItem]
    start: int = 1


@dataclass(frozen=True)
class TableCell(BlockNode):
    children: list[InlineNode]
    align: str | None = None
    is_header: bool = False


@dataclass(frozen=True)
class TableRow(BlockNode):
    cells: list[TableCell]


@dataclass(frozen=True)
class Table(BlockNode):
    header: TableRow
    rows: list[TableRow]
    alignments: list[str | None]
