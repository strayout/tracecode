"""High-level Markdown processing pipeline combining parsing, TOC, and rendering."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from mdast.blocks import BlockParser
from mdast.nodes import (
    BlockNode,
    BlockQuote,
    BulletList,
    CodeBlock,
    Document,
    Heading,
    OrderedList,
    Paragraph,
    Table,
)
from mdast.renderer import HTMLRenderer
from mdast.toc import TocEntry, extract_toc, inline_plain_text

DocumentTransform = Callable[[Document], Document]


@dataclass(frozen=True)
class RenderOutput:
    html: str
    toc: list[TocEntry]
    document: Document
    word_count: int


class MarkdownEngine:
    """Orchestrates parsing, AST transforms, rendering, and plain-text extraction."""

    def __init__(self, transforms: list[DocumentTransform] | None = None) -> None:
        self._parser = BlockParser()
        self._renderer = HTMLRenderer()
        self._transforms: list[DocumentTransform] = list(transforms or [])

    def parse(self, source: str) -> Document:
        doc = self._parser.parse(source)
        for transform in self._transforms:
            doc = transform(doc)
        return doc

    def render(self, source: str) -> str:
        return self._renderer.render(self.parse(source))

    def process(self, source: str, *, max_toc_depth: int = 4) -> RenderOutput:
        doc = self.parse(source)
        html_out = self._renderer.render(doc)
        toc = extract_toc(doc, max_depth=max_toc_depth)
        text = self.extract_plain_text(doc)
        words = len(text.split())
        return RenderOutput(html=html_out, toc=toc, document=doc, word_count=words)

    def extract_plain_text(self, doc: Document) -> str:
        chunks: list[str] = []
        self._collect_text(doc.children, chunks)
        return " ".join(c for c in chunks if c)

    def _collect_text(self, blocks: list[BlockNode], out: list[str]) -> None:
        for block in blocks:
            if isinstance(block, (Heading, Paragraph)):
                out.append(inline_plain_text(block.children))
            elif isinstance(block, CodeBlock):
                out.append(block.code.strip())
            elif isinstance(block, BlockQuote):
                self._collect_text(block.children, out)
            elif isinstance(block, (BulletList, OrderedList)):
                for item in block.items:
                    self._collect_text(item.children, out)
            elif isinstance(block, Table):
                for cell in block.header.cells:
                    out.append(inline_plain_text(cell.children))
                for row in block.rows:
                    for cell in row.cells:
                        out.append(inline_plain_text(cell.children))
