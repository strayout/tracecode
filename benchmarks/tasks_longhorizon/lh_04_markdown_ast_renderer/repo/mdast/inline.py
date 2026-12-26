"""Inline Markdown parser for code spans, emphasis, strong, links, and escapes."""

from __future__ import annotations

from mdast.nodes import CodeSpan, Emphasis, InlineNode, Link, Strong, Text

_ESCAPABLE = set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")


def parse_inline(text: str) -> list[InlineNode]:
    """Parse inline Markdown syntax into a sequence of InlineNodes."""
    nodes: list[InlineNode] = []
    buf: list[str] = []
    i = 0
    n = len(text)

    def flush_text() -> None:
        if buf:
            nodes.append(Text("".join(buf)))
            buf.clear()

    while i < n:
        ch = text[i]

        # Backslash escape
        if ch == "\\" and i + 1 < n and text[i + 1] in _ESCAPABLE:
            buf.append(text[i + 1])
            i += 2
            continue

        # Backtick code span (supports multi-backtick delimiters)
        if ch == "`":
            tick_end = i
            while tick_end < n and text[tick_end] == "`":
                tick_end += 1
            ticks = text[i:tick_end]
            close_pos = _find_matching_backticks(text, tick_end, len(ticks))
            if close_pos != -1:
                flush_text()
                raw_code = text[tick_end:close_pos]
                if len(raw_code) >= 2 and raw_code.startswith(" ") and raw_code.endswith(" ") and raw_code.strip():
                    raw_code = raw_code[1:-1]
                nodes.append(CodeSpan(raw_code))
                i = close_pos + len(ticks)
                continue
            buf.append(ticks)
            i = tick_end
            continue

        # Strong emphasis **...**
        if text.startswith("**", i):
            close = text.find("**", i + 2)
            if close != -1 and close > i + 2:
                flush_text()
                inner = parse_inline(text[i + 2 : close])
                nodes.append(Strong(inner))
                i = close + 2
                continue

        # Emphasis *...*
        if ch == "*" and not text.startswith("**", i):
            close = _find_single_delim(text, i + 1, "*")
            if close != -1 and close > i + 1:
                flush_text()
                inner = parse_inline(text[i + 1 : close])
                nodes.append(Emphasis(inner))
                i = close + 1
                continue

        # Link [label](url)
        if ch == "[":
            parsed_link = _try_parse_link(text, i)
            if parsed_link is not None:
                link_node, next_idx = parsed_link
                flush_text()
                nodes.append(link_node)
                i = next_idx
                continue

        buf.append(ch)
        i += 1

    flush_text()
    return nodes


def _find_matching_backticks(text: str, start: int, count: int) -> int:
    i = start
    n = len(text)
    while i < n:
        if text[i] == "`":
            j = i
            while j < n and text[j] == "`":
                j += 1
            if (j - i) == count:
                return i
            i = j
        else:
            i += 1
    return -1


def _find_single_delim(text: str, start: int, ch: str) -> int:
    i = start
    n = len(text)
    while i < n:
        if text[i] == "\\" and i + 1 < n:
            i += 2
            continue
        if text[i] == ch and not (i + 1 < n and text[i + 1] == ch):
            return i
        i += 1
    return -1


def _try_parse_link(text: str, start: int) -> tuple[Link, int] | None:
    close_bracket = text.find("]", start + 1)
    if close_bracket == -1 or close_bracket + 1 >= len(text) or text[close_bracket + 1] != "(":
        return None
    close_paren = text.find(")", close_bracket + 2)
    if close_paren == -1:
        return None
    label_raw = text[start + 1 : close_bracket]
    dest_raw = text[close_bracket + 2 : close_paren].strip()
    url = dest_raw
    title = ""
    if ' "' in dest_raw and dest_raw.endswith('"'):
        split_at = dest_raw.find(' "')
        url = dest_raw[:split_at].strip()
        title = dest_raw[split_at + 2 : -1]
    return Link(url=url, children=parse_inline(label_raw), title=title), close_paren + 1
