"""Visible tests for patchkit unified diff parser and applier."""

from patchkit import apply_patch


def test_multi_hunk_offset_drift_with_insertions_and_deletions():
    original = "\n".join(f"line {i}" for i in range(1, 13)) + "\n"
    diff = (
        "--- a/sample.txt\n"
        "+++ b/sample.txt\n"
        "@@ -2,3 +2,5 @@\n"
        " line 2\n"
        "-line 3\n"
        "+line 3a\n"
        "+line 3b\n"
        "+line 3c\n"
        " line 4\n"
        "@@ -9,4 +11,3 @@\n"
        " line 9\n"
        "-line 10\n"
        "-line 11\n"
        "+line 10-merged\n"
        " line 12\n"
    )
    patched = apply_patch(original, diff)
    assert patched == (
        "line 1\nline 2\nline 3a\nline 3b\nline 3c\nline 4\n"
        "line 5\nline 6\nline 7\nline 8\nline 9\nline 10-merged\nline 12\n"
    )


def test_crlf_line_endings_preserved():
    original = "alpha\r\nbeta\r\ngamma\r\n"
    diff = (
        "--- a/win.txt\n"
        "+++ b/win.txt\n"
        "@@ -1,3 +1,4 @@\n"
        " alpha\n"
        "-beta\n"
        "+BETA_1\n"
        "+BETA_2\n"
        " gamma\n"
    )
    patched = apply_patch(original, diff)
    assert patched == "alpha\r\nBETA_1\r\nBETA_2\r\ngamma\r\n"


def test_no_newline_at_eof_removal_and_addition():
    # Remove trailing newline
    orig_with_nl = "first\nsecond\n"
    diff_strip_nl = (
        "--- a/f.txt\n"
        "+++ b/f.txt\n"
        "@@ -1,2 +1,2 @@\n"
        " first\n"
        "-second\n"
        "+second_no_nl\n"
        "\\ No newline at end of file\n"
    )
    assert apply_patch(orig_with_nl, diff_strip_nl) == "first\nsecond_no_nl"

    # Add trailing newline back
    orig_no_nl = "first\nsecond_no_nl"
    diff_add_nl = (
        "--- a/f.txt\n"
        "+++ b/f.txt\n"
        "@@ -1,2 +1,2 @@\n"
        " first\n"
        "-second_no_nl\n"
        "\\ No newline at end of file\n"
        "+second_with_nl\n"
    )
    assert apply_patch(orig_no_nl, diff_add_nl) == "first\nsecond_with_nl\n"
