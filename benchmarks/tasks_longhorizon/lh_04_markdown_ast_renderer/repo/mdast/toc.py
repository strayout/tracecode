"""Table of contents extraction and deterministic heading slug generation."""

from __future__ import annotations

import re
from dataclasses import dataclass

from mdast.nodes import (
    BlockNode,
    BlockQuote,
    CodeSpan,
    Document,
    Emphasis,
    Heading,
    InlineNode,
    Link,
    Strong,
    Text,
)

_SLUG_STRIP_RE = re.compile(r"[^a-z0-9\-\s]")
_SLUG_SPACE_RE = re.compile(r"[\s\-]+")


@dataclass(frozen=True)
class TocEntry:
    level: int
    title: str
    slug: str


def slugify(text: str) -> str:
    lowered = text.strip().lower()
    cleaned = _SLUG_STRIP_RE.sub("", lowered)
    slug = _SLUG_SPACE_RE.sub("-", cleaned).strip("-")
    return slug or "section"


def inline_plain_text(nodes: list[InlineNode]) -> str:
    parts: list[str] = []
    for node in nodes:
        if isinstance(node, Text):
            parts.append(node.value)
        elif isinstance(node, CodeSpan):
            parts.append(node.code)
        elif isinstance(node, (Emphasis, Strong, Link)):
            parts.append(inline_plain_text(node.children))
    return "".join(parts)


def extract_toc(doc: Document, *, max_depth: int = 6) -> list[TocEntry]:
    entries: list[TocEntry] = []
    seen_slugs: dict[str, int] = {}

    def walk(blocks: list[BlockNode]) -> None:
        for block in blocks:
            if isinstance(block, Heading) and block.level <= max_depth:
                title = inline_plain_text(block.children).strip()
                base = slugify(title)
                count = seen_slugs.get(base, 0)
                seen_slugs[base] = count + 1
                slug = base if count == 0 else f"{base}-{count}"
                entries.append(TocEntry(level=block.level, title=title, slug=slug))
            elif isinstance(block, BlockQuote):
                walk(block.children)

    walk(doc.children)
    return entries
