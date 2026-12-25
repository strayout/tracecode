"""Visible tests for confkit."""

import pytest

from confkit import ConfigSyntaxError, parse_document


def test_inline_comment_preserved_inside_quotes():
    cfg = """
[app]
banner = "Welcome #1; enjoy!" # trailing comment
color = '#ff00aa' ; hex value
title = \u201cHello #world\u201d # curly double
note = \u2018item; two\u2019 ; curly single

[override:app]
banner = "Override #2; live" # override comment

[include:base]
path = "configs/v1#prod.cfg" # path comment
"""
    doc = parse_document(cfg)
    assert doc.sections["app"].values["banner"] == "Welcome #1; enjoy!"
    assert doc.sections["app"].values["color"] == "#ff00aa"
    assert doc.sections["app"].values["title"] == "Hello #world"
    assert doc.sections["app"].values["note"] == "item; two"
    assert doc.overrides[0].values["banner"] == "Override #2; live"
    assert doc.includes[0].options["path"] == "configs/v1#prod.cfg"


def test_unclosed_and_curly_quotes_raise():
    with pytest.raises(ConfigSyntaxError) as exc1:
        parse_document('[app]\nname = "unterminated\n')
    assert exc1.value.line_no == 2

    with pytest.raises(ConfigSyntaxError) as exc2:
        parse_document("[override:app]\nname = \u201cunterminated\n")
    assert exc2.value.line_no == 2

    with pytest.raises(ConfigSyntaxError) as exc3:
        parse_document("[include:extra]\npath = \u2018bad.cfg\n")
    assert exc3.value.line_no == 2


def test_multiline_continuation_preserves_relative_indent():
    cfg = """
[app]
script =
    def run():
        return 1
    run()
"""
    doc = parse_document(cfg)
    assert doc.sections["app"].values["script"] == "def run():\n    return 1\nrun()"
