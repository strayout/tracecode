"""Hidden regression and edge-case tests for patchkit."""

import pytest

from patchkit import PatchApplyError, apply_patch, parse_unified_diff


def test_three_hunks_mixed_growth_shrink_and_crlf():
    original = "\r\n".join(f"r{i}" for i in range(1, 21)) + "\r\n"
    diff = (
        "diff --git a/data.cfg b/data.cfg\n"
        "--- a/data.cfg\n"
        "+++ b/data.cfg\n"
        "@@ -1,3 +1,1 @@\n"
        " r1\n"
        "-r2\n"
        "-r3\n"
        "@@ -8,2 +6,5 @@\n"
        " r8\n"
        "+r8a\n"
        "+r8b\n"
        "+r8c\n"
        " r9\n"
        "@@ -18,3 +19,2 @@\n"
        " r18\n"
        "-r19\n"
        " r20\n"
    )
    patched = apply_patch(original, diff)
    assert "\r\n" in patched
    # Verify no bare LF exists
    assert patched.replace("\r\n", "") == patched.replace("\r\n", "").replace("\n", "")
    lines = patched.split("\r\n")
    assert lines[-1] == ""
    assert lines[:-1] == [
        "r1", "r4", "r5", "r6", "r7", "r8", "r8a", "r8b", "r8c", "r9",
        "r10", "r11", "r12", "r13", "r14", "r15", "r16", "r17", "r18", "r20",
    ]


def test_both_old_and_new_lack_trailing_newline():
    original = "a\nb"
    diff = (
        "--- a/x.txt\n"
        "+++ b/x.txt\n"
        "@@ -1,2 +1,2 @@\n"
        " a\n"
        "-b\n"
        "\\ No newline at end of file\n"
        "+B\n"
        "\\ No newline at end of file\n"
    )
    assert apply_patch(original, diff) == "a\nB"


def test_edit_earlier_hunk_preserves_missing_trailing_newline():
    original = "line1\nline2\nline3\nline4"
    diff = (
        "--- a/x.txt\n"
        "+++ b/x.txt\n"
        "@@ -1,2 +1,2 @@\n"
        "-line1\n"
        "+LINE1\n"
        " line2\n"
    )
    assert apply_patch(original, diff) == "LINE1\nline2\nline3\nline4"


def test_context_line_with_no_newline_at_eof():
    original = "top\nmid\nend"
    diff = (
        "--- a/x.txt\n"
        "+++ b/x.txt\n"
        "@@ -1,3 +1,3 @@\n"
        " top\n"
        "-mid\n"
        "+MID\n"
        " end\n"
        "\\ No newline at end of file\n"
    )
    assert apply_patch(original, diff) == "top\nMID\nend"


def test_hunk_context_mismatch_raises_cleanly_and_multi_file_parse():
    original = "a\nb\nc\n"
    bad_diff = (
        "--- a/x.txt\n"
        "+++ b/x.txt\n"
        "@@ -1,3 +1,3 @@\n"
        " a\n"
        "-WRONG\n"
        "+B\n"
        " c\n"
    )
    with pytest.raises(PatchApplyError):
        apply_patch(original, bad_diff)

    multi = (
        "diff --git a/f1.py b/f1.py\n"
        "--- a/f1.py\n"
        "+++ b/f1.py\n"
        "@@ -1 +1 @@\n"
        "-x=1\n"
        "+x=2\n"
        "diff --git a/f2.py b/f2.py\n"
        "--- a/f2.py\n"
        "+++ b/f2.py\n"
        "@@ -1 +1 @@\n"
        "-y=1\n"
        "+y=2\n"
    )
    parsed = parse_unified_diff(multi)
    assert [p.target_path for p in parsed] == ["f1.py", "f2.py"]
