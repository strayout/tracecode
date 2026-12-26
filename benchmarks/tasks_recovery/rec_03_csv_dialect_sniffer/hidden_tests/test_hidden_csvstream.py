"""Hidden regression and edge-case tests for csvstream."""

import pytest

from csvstream import (
    CSVDialect,
    CSVParseError,
    StreamingCSVReader,
    format_csv,
    parse_csv,
    parse_csv_dicts,
    sniff_dialect,
)


def test_roundtrip_complex_multiline_and_quotes_across_all_chunk_sizes():
    original = [
        ["col1", "col2", "col3"],
        ["simple", 'has "quotes" and ""doubles""', "line1\nline2\r\nline3"],
        ['""', "", "trailing_comma_next,"],
        ["\nleading_nl", 'end_quote"', "final"],
    ]
    serialized = format_csv(original, include_bom=True)
    for chunk_size in (1, 2, 3, 5, 7, 13, 100):
        chunks = [serialized[i : i + chunk_size] for i in range(0, len(serialized), chunk_size)]
        parsed = parse_csv(chunks)
        assert parsed == original, f"Mismatch for chunk_size={chunk_size}"


def test_bom_only_stripped_at_very_start_not_in_later_rows():
    raw = "\ufeffh1,h2\n\ufeffval1,val2\n"
    rows = parse_csv(raw)
    assert rows[0] == ["h1", "h2"]
    assert rows[1] == ["\ufeffval1", "val2"]


def test_empty_fields_trailing_delimiters_and_no_final_newline():
    raw = 'a,b,c\n1,,\n,2,""\n,,""'
    rows = parse_csv(raw)
    assert rows == [
        ["a", "b", "c"],
        ["1", "", ""],
        ["", "2", ""],
        ["", "", ""],
    ]


def test_strict_mode_rejects_unclosed_quote():
    reader = StreamingCSVReader(CSVDialect(strict=True))
    reader.feed('a,b\n1,"unterminated')
    with pytest.raises(CSVParseError):
        reader.flush()


def test_auto_sniff_tsv_and_pipe_with_bom_and_multiline():
    tsv = '\ufeff"k"\t"v"\t"note"\r\n1\t"a,b;c\r\nd,e;f"\tok\r\n2\t"g,h"\tyes\r\n'
    d = sniff_dialect(tsv)
    assert d.delimiter == "\t"
    assert d.lineterminator == "\r\n"
    recs = parse_csv_dicts(tsv, auto_sniff=True)
    assert recs == [
        {"k": "1", "v": "a,b;c\r\nd,e;f", "note": "ok"},
        {"k": "2", "v": "g,h", "note": "yes"},
    ]
