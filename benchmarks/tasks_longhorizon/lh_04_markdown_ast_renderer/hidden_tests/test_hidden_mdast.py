"""Hidden regression and edge-case tests for mdast."""

from mdast import (
    BulletList,
    CodeBlock,
    MarkdownEngine,
    OrderedList,
    Paragraph,
    Table,
    parse_markdown,
)


def test_tilde_fence_allows_backticks_in_info_and_mismatched_close_ignored():
    md = (
        "~~~~python `meta` extra\n"
        "```\n"
        "~~~\n"
        "x = 1\n"
        "~~~~\n"
    )
    doc = parse_markdown(md)
    assert len(doc.children) == 1
    cb = doc.children[0]
    assert isinstance(cb, CodeBlock)
    assert cb.code == "```\n~~~\nx = 1\n"
    html = MarkdownEngine().render(md)
    assert '<pre><code class="language-python">' in html


def test_code_fence_info_string_escapes_html_and_unescapes_backslashes():
    md = '```c\\+\\+ "quoted"\nint main() {}\n```\n'
    html = MarkdownEngine().render(md)
    assert '<pre><code class="language-c++">' in html

    md_xss = '```py"><script>\npass\n```\n'
    html_xss = MarkdownEngine().render(md_xss)
    assert "<script>" not in html_xss
    assert 'class="language-py&quot;&gt;&lt;script&gt;"' in html_xss


def test_table_multiple_escaped_pipes_and_escaped_backslash_before_pipe():
    md = (
        "| Col1 | Col2 | Col3 |\n"
        "| :--- | :---: | ---: |\n"
        "| a \\| b \\| c | `p | q | r` | end |\n"
    )
    doc = parse_markdown(md)
    assert len(doc.children) == 1
    tbl = doc.children[0]
    assert isinstance(tbl, Table)
    assert len(tbl.rows[0].cells) == 3
    html = MarkdownEngine().render(md)
    assert '<td align="left">a | b | c</td>' in html
    assert '<td align="center"><code>p | q | r</code></td>' in html
    assert '<td align="right">end</td>' in html


def test_three_level_mixed_bullet_and_ordered_nested_lists():
    md = (
        "- level 1a\n"
        "  1. level 2a\n"
        "     - level 3a\n"
        "     - level 3b\n"
        "  2. level 2b\n"
        "- level 1b\n"
        "  - level 2c\n"
    )
    doc = parse_markdown(md)
    assert len(doc.children) == 1
    root = doc.children[0]
    assert isinstance(root, BulletList)
    assert len(root.items) == 2

    lvl2 = root.items[0].children[1]
    assert isinstance(lvl2, OrderedList)
    assert len(lvl2.items) == 2

    lvl3 = lvl2.items[0].children[1]
    assert isinstance(lvl3, BulletList)
    assert len(lvl3.items) == 2

    lvl2_second = root.items[1].children[1]
    assert isinstance(lvl2_second, BulletList)
    assert len(lvl2_second.items) == 1

    html = MarkdownEngine().render(md)
    assert html.count("<ol>") == 1
    assert html.count("<ul>") == 3


def test_nested_list_html_structure_and_non_fence_backtick_paragraph():
    md = "```a`b\nstill paragraph\n"
    doc = parse_markdown(md)
    assert len(doc.children) == 1
    assert isinstance(doc.children[0], Paragraph)
    html = MarkdownEngine().render(md)
    assert "<pre>" not in html
    assert "<p>" in html
