"""Hidden regression and edge-case tests for confkit."""

import pytest

from confkit import ConfigSyntaxError, load_config, parse_document


def test_all_three_block_types_preserve_quoted_markers_and_escapes():
    cfg = r"""
[service]
msg = "say \"hi #1\"; path=C:\\tmp\\" # trailing
raw = 'keep \"literal\" #2; ok' ; single
curly_d = “alpha #beta; gamma” # double curly
curly_s = ‘delta; epsilon #zeta’ ; single curly

[override:service]
msg = "ov \"#9\"; \\ok" # comment
curly_d = “ov #1”

[include:extra]
path = "dir/file#1;2.cfg" # comment
tag = “inc; #3”
"""
    doc = parse_document(cfg)
    s = doc.sections["service"].values
    assert s["msg"] == 'say "hi #1"; path=C:\\tmp\\'
    assert s["raw"] == r'keep \"literal\" #2; ok'
    assert s["curly_d"] == "alpha #beta; gamma"
    assert s["curly_s"] == "delta; epsilon #zeta"

    o = doc.overrides[0].values
    assert o["msg"] == 'ov "#9"; \\ok'
    assert o["curly_d"] == "ov #1"

    i = doc.includes[0].options
    assert i["path"] == "dir/file#1;2.cfg"
    assert i["tag"] == "inc; #3"


def test_mismatched_and_trailing_garbage_after_quotes_raise():
    cases = [
        ('[a]\nk = "hello\'\n', 2),
        ('[a]\nk = “hello"\n', 2),
        ('[a]\nk = "ok" garbage\n', 2),
        ('[override:a]\nk = ‘oops”\n', 2),
        ('[override:a]\nk = \'ok\' extra\n', 2),
        ('[include:a]\npath = "bad.cfg\n', 2),
        ('[include:a]\npath = “ok” trail\n', 2),
        ("[a]\nok = 1\nbad = 'unclosed\n", 3),
    ]
    for text, expected_line in cases:
        with pytest.raises(ConfigSyntaxError) as exc:
            parse_document(text)
        assert exc.value.line_no == expected_line, f"Failed for {text!r}: got {exc.value.line_no}"


def test_multiline_relative_indent_in_section_override_and_include():
    cfg = """
[sec]
body =
    line1
      indent2
        indent4
    line2

[override:sec]
body =
  root
    child
      grandchild

[include:inc]
path = base.cfg
notes =
    top
      nested
"""
    doc = parse_document(cfg)
    assert doc.sections["sec"].values["body"] == "line1\n  indent2\n    indent4\nline2"
    assert doc.overrides[0].values["body"] == "root\n  child\n    grandchild"
    assert doc.includes[0].options["notes"] == "top\n  nested"


def test_mixed_tabs_and_spaces_indentation_rejected():
    cfg = "[a]\n\tk = 1\n"
    with pytest.raises(ConfigSyntaxError) as exc:
        parse_document(cfg)
    assert exc.value.line_no == 2

    cfg2 = "[override:a]\nk =\n\t  indented\n"
    with pytest.raises(ConfigSyntaxError) as exc2:
        parse_document(cfg2)
    assert exc2.value.line_no == 3


def test_comments_and_blank_lines_inside_multiline_skipped():
    cfg = """
[sec]
tpl =
    row1
    # middle comment

      row2 # inline comment
    row3
"""
    doc = parse_document(cfg)
    assert doc.sections["sec"].values["tpl"] == "row1\n  row2\nrow3"


def test_include_and_override_merge_order():
    base = '[db]\nhost = "127.0.0.1" # local\nport = 5432\n'
    main = """
[include:base]
path = "base.cfg"

[db]
note = "alpha #1"

[override:db]
host = "prod.internal" # override
"""
    merged = load_config(main, sources={"base.cfg": base})
    assert merged["db"] == {
        "host": "prod.internal",
        "port": "5432",
        "note": "alpha #1",
    }
