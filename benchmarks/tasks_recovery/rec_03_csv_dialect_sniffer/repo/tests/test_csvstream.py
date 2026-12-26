"""Visible tests for csvstream RFC-4180 streaming CSV parser."""

from csvstream import StreamingCSVReader, parse_csv, parse_csv_dicts, sniff_dialect


def test_escaped_doubled_quotes_and_embedded_newlines():
    raw = 'id,note,author\r\n1,"Line 1\nLine ""quoted"" 2",Alice\r\n2,"He said ""hi""\r\nbye",Bob\r\n'
    rows = parse_csv(raw)
    assert rows == [
        ["id", "note", "author"],
        ["1", 'Line 1\nLine "quoted" 2', "Alice"],
        ["2", 'He said "hi"\r\nbye', "Bob"],
    ]


def test_streaming_tiny_chunk_boundaries():
    raw = 'a,b\r\n"x""y\nz","""hello"""\r\n'
    reader = StreamingCSVReader()
    rows = []
    # Feed 1 character at a time to stress quote-escape & CRLF chunk boundaries
    for ch in raw:
        rows.extend(reader.feed(ch))
    rows.extend(reader.flush())
    assert rows == [
        ["a", "b"],
        ['x"y\nz', '"hello"'],
    ]


def test_utf8_bom_stripped_on_unquoted_and_quoted_headers():
    unquoted = "\ufeffid,name\n1,Ada\n"
    quoted = '\ufeff"id","name"\n2,"Grace"\n'
    assert parse_csv_dicts(unquoted) == [{"id": "1", "name": "Ada"}]
    assert parse_csv_dicts(quoted) == [{"id": "2", "name": "Grace"}]


def test_dialect_sniffer_ignores_delimiters_inside_multiline_quotes():
    sample = '\ufeffid;desc;tag\n1;"a, b, c\nd, e, f";ok\n2;"x, y, z";go\n'
    d = sniff_dialect(sample)
    assert d.delimiter == ";"
