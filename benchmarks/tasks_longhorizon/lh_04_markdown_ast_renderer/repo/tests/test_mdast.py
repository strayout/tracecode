"""Visible tests for mdast Markdown parser and HTML renderer."""

from mdast import BulletList, CodeBlock, MarkdownEngine, Paragraph, Table, parse_markdown


def test_four_backtick_fence_wraps_inner_three_backticks_and_info_language():
    md = (
        "````markdown title=\"example.md\"\n"
        "```python\n"
        "print('hello')\n"
        "```\n"
        "````\n"
    )
    engine = MarkdownEngine()
    doc = engine.parse(md)
    assert len(doc.children) == 1
    assert isinstance(doc.children[0], CodeBlock)
    assert "```python\nprint('hello')\n```" in doc.children[0].code
    html = engine.render(md)
    assert '<pre><code class="language-markdown">' in html


def test_backtick_in_backtick_fence_info_string_is_not_a_code_fence():
    md = "```foo`bar\nplain text\n```"
    doc = parse_markdown(md)
    assert isinstance(doc.children[0], Paragraph)


def test_escaped_table_pipes_preserved_inside_cells():
    md = (
        "| Expression | Meaning |\n"
        "| --- | --- |\n"
        "| a \\| b | bitwise or |\n"
        "| `x|y` | code pipe |\n"
    )
    doc = parse_markdown(md)
    assert len(doc.children) == 1
    tbl = doc.children[0]
    assert isinstance(tbl, Table)
    assert len(tbl.rows) == 2
    html = MarkdownEngine().render(md)
    assert "<td>a | b</td><td>bitwise or</td>" in html
    assert "<td><code>x|y</code></td><td>code pipe</td>" in html


def test_nested_list_indentation_builds_hierarchical_ast():
    md = (
        "- parent 1\n"
        "  - child 1a\n"
        "  - child 1b\n"
        "- parent 2\n"
    )
    doc = parse_markdown(md)
    assert len(doc.children) == 1
    outer = doc.children[0]
    assert isinstance(outer, BulletList)
    assert len(outer.items) == 2
    assert len(outer.items[0].children) == 2
    nested = outer.items[0].children[1]
    assert isinstance(nested, BulletList)
    assert len(nested.items) == 2
