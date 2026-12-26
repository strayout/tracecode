"""Block-level Markdown AST parser."""

from __future__ import annotations

from mdast.inline import parse_inline
from mdast.nodes import (
    BlockNode,
    BlockQuote,
    BulletList,
    CodeBlock,
    Document,
    Heading,
    ListItem,
    OrderedList,
    Paragraph,
    Table,
    TableCell,
    TableRow,
    ThematicBreak,
)
from mdast.scanner import (
    is_fence_close,
    is_thematic_break,
    match_fence_open,
    match_heading,
    match_list_item,
    parse_table_alignments,
    split_table_row,
)


class BlockParser:
    """Parses Markdown text into a Document AST."""

    def parse(self, source: str) -> Document:
        normalized = source.replace("\r\n", "\n").replace("\r", "\n")
        lines = normalized.split("\n")
        blocks = self._parse_blocks(lines)
        return Document(children=blocks)

    def _parse_blocks(self, lines: list[str]) -> list[BlockNode]:
        blocks: list[BlockNode] = []
        i = 0
        n = len(lines)

        while i < n:
            line = lines[i]
            if not line.strip():
                i += 1
                continue

            # Fenced code block
            fence = match_fence_open(line)
            if fence is not None:
                code_lines: list[str] = []
                i += 1
                while i < n:
                    if is_fence_close(lines[i], fence.char, fence.length):
                        i += 1
                        break
                    cur = lines[i]
                    if fence.indent > 0:
                        strip_n = min(fence.indent, len(cur) - len(cur.lstrip(" ")))
                        cur = cur[strip_n:]
                    code_lines.append(cur)
                    i += 1
                code_text = "\n".join(code_lines)
                if code_lines:
                    code_text += "\n"
                blocks.append(CodeBlock(code=code_text, info=fence.info, fence_char=fence.char))
                continue

            # Thematic break
            if is_thematic_break(line):
                blocks.append(ThematicBreak())
                i += 1
                continue

            # ATX Heading
            heading = match_heading(line)
            if heading is not None:
                level, raw_text = heading
                blocks.append(Heading(level=level, children=parse_inline(raw_text), raw_text=raw_text))
                i += 1
                continue

            # BlockQuote
            if line.lstrip(" ").startswith(">"):
                quote_lines: list[str] = []
                while i < n and lines[i].lstrip(" ").startswith(">"):
                    stripped = lines[i].lstrip(" ")[1:]
                    if stripped.startswith(" "):
                        stripped = stripped[1:]
                    quote_lines.append(stripped)
                    i += 1
                blocks.append(BlockQuote(children=self._parse_blocks(quote_lines)))
                continue

            # GFM Table (header row + delimiter row)
            if i + 1 < n and "|" in line:
                aligns = parse_table_alignments(lines[i + 1])
                if aligns is not None:
                    header_cells = split_table_row(line)
                    if len(header_cells) == len(aligns):
                        table_node, next_i = self._parse_table(lines, i, header_cells, aligns)
                        blocks.append(table_node)
                        i = next_i
                        continue

            # Bullet or ordered list
            list_marker = match_list_item(line)
            if list_marker is not None:
                list_node, next_i = self._parse_list(lines, i, list_marker.indent)
                blocks.append(list_node)
                i = next_i
                continue

            # Paragraph
            para_lines: list[str] = [line.strip()]
            i += 1
            while i < n:
                nxt = lines[i]
                if not nxt.strip():
                    break
                if (
                    match_fence_open(nxt) is not None
                    or match_heading(nxt) is not None
                    or is_thematic_break(nxt)
                    or nxt.lstrip(" ").startswith(">")
                    or match_list_item(nxt) is not None
                ):
                    break
                para_lines.append(nxt.strip())
                i += 1
            blocks.append(Paragraph(children=parse_inline("\n".join(para_lines))))

        return blocks

    def _parse_table(
        self,
        lines: list[str],
        start: int,
        header_cells: list[str],
        aligns: list[str | None],
    ) -> tuple[Table, int]:
        header = TableRow(
            cells=[
                TableCell(children=parse_inline(txt), align=aligns[idx], is_header=True)
                for idx, txt in enumerate(header_cells)
            ]
        )
        rows: list[TableRow] = []
        i = start + 2
        n = len(lines)
        col_count = len(aligns)
        while i < n and lines[i].strip() and "|" in lines[i]:
            raw_cells = split_table_row(lines[i])
            padded = (raw_cells + [""] * col_count)[:col_count]
            rows.append(
                TableRow(
                    cells=[
                        TableCell(children=parse_inline(txt), align=aligns[idx], is_header=False)
                        for idx, txt in enumerate(padded)
                    ]
                )
            )
            i += 1
        return Table(header=header, rows=rows, alignments=aligns), i

    def _parse_list(self, lines: list[str], start: int, base_indent: int) -> tuple[BlockNode, int]:
        first = match_list_item(lines[start])
        assert first is not None
        is_ordered = first.ordered
        items: list[ListItem] = []
        i = start
        n = len(lines)

        while i < n:
            line = lines[i]
            if not line.strip():
                i += 1
                continue
            marker = match_list_item(line)
            if marker is None:
                break
            if marker.indent < base_indent:
                break
            items.append(ListItem(children=[Paragraph(children=parse_inline(marker.content))]))
            i += 1

        if is_ordered:
            return OrderedList(items=items, start=first.start), i
        return BulletList(items=items, marker=first.marker), i


def parse_markdown(source: str) -> Document:
    return BlockParser().parse(source)
