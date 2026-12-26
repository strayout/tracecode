"""HTML5 renderer for mdast Document trees."""

from __future__ import annotations

import html

from mdast.nodes import (
    BlockNode,
    BlockQuote,
    BulletList,
    CodeBlock,
    CodeSpan,
    Document,
    Emphasis,
    Heading,
    InlineNode,
    Link,
    ListItem,
    OrderedList,
    Paragraph,
    Strong,
    Table,
    TableCell,
    TableRow,
    Text,
    ThematicBreak,
)


class HTMLRenderer:
    """Renders AST nodes into clean, HTML-escaped markup."""

    def __init__(self, *, heading_ids: bool = False) -> None:
        self.heading_ids = heading_ids

    def render(self, doc: Document) -> str:
        return "\n".join(self._render_block(b) for b in doc.children)

    def _render_block(self, node: BlockNode) -> str:
        if isinstance(node, Heading):
            inner = self._render_inlines(node.children)
            return f"<h{node.level}>{inner}</h{node.level}>"

        if isinstance(node, Paragraph):
            inner = self._render_inlines(node.children)
            return f"<p>{inner}</p>"

        if isinstance(node, CodeBlock):
            escaped_code = html.escape(node.code, quote=False)
            if node.info.strip():
                lang = node.info.strip()
                return f'<pre><code class="language-{lang}">{escaped_code}</code></pre>'
            return f"<pre><code>{escaped_code}</code></pre>"

        if isinstance(node, ThematicBreak):
            return "<hr />"

        if isinstance(node, BlockQuote):
            inner = "\n".join(self._render_block(c) for c in node.children)
            return f"<blockquote>\n{inner}\n</blockquote>"

        if isinstance(node, BulletList):
            inner = "\n".join(self._render_list_item(it) for it in node.items)
            return f"<ul>\n{inner}\n</ul>"

        if isinstance(node, OrderedList):
            start_attr = f' start="{node.start}"' if node.start != 1 else ""
            inner = "\n".join(self._render_list_item(it) for it in node.items)
            return f"<ol{start_attr}>\n{inner}\n</ol>"

        if isinstance(node, Table):
            return self._render_table(node)

        raise TypeError(f"Unsupported block node: {type(node).__name__}")

    def _render_list_item(self, item: ListItem) -> str:
        if len(item.children) == 1 and isinstance(item.children[0], Paragraph):
            inner = self._render_inlines(item.children[0].children)
            return f"<li>{inner}</li>"
        parts: list[str] = []
        for idx, child in enumerate(item.children):
            if idx == 0 and isinstance(child, Paragraph):
                parts.append(self._render_inlines(child.children))
            else:
                parts.append(self._render_block(child))
        return "<li>" + "\n".join(parts) + "</li>"

    def _render_table(self, table: Table) -> str:
        thead = "<thead>\n" + self._render_table_row(table.header) + "\n</thead>"
        if table.rows:
            body_rows = "\n".join(self._render_table_row(r) for r in table.rows)
            tbody = f"\n<tbody>\n{body_rows}\n</tbody>"
        else:
            tbody = ""
        return f"<table>\n{thead}{tbody}\n</table>"

    def _render_table_row(self, row: TableRow) -> str:
        cells = "".join(self._render_table_cell(c) for c in row.cells)
        return f"<tr>{cells}</tr>"

    def _render_table_cell(self, cell: TableCell) -> str:
        tag = "th" if cell.is_header else "td"
        align_attr = f' align="{cell.align}"' if cell.align else ""
        inner = self._render_inlines(cell.children)
        return f"<{tag}{align_attr}>{inner}</{tag}>"

    def _render_inlines(self, nodes: list[InlineNode]) -> str:
        return "".join(self._render_inline(n) for n in nodes)

    def _render_inline(self, node: InlineNode) -> str:
        if isinstance(node, Text):
            return html.escape(node.value, quote=False)
        if isinstance(node, CodeSpan):
            return f"<code>{html.escape(node.code, quote=False)}</code>"
        if isinstance(node, Emphasis):
            return f"<em>{self._render_inlines(node.children)}</em>"
        if isinstance(node, Strong):
            return f"<strong>{self._render_inlines(node.children)}</strong>"
        if isinstance(node, Link):
            href = html.escape(node.url, quote=True)
            title_attr = f' title="{html.escape(node.title, quote=True)}"' if node.title else ""
            return f'<a href="{href}"{title_attr}>{self._render_inlines(node.children)}</a>'
        raise TypeError(f"Unsupported inline node: {type(node).__name__}")


def render_html(doc: Document) -> str:
    return HTMLRenderer().render(doc)
