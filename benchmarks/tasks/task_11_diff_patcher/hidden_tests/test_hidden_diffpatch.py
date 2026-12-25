import pytest

from diffpatch import (
    PatchApplyError,
    PatchParseError,
    TextDocument,
    apply_patch,
    apply_patch_to_document,
    apply_patches_to_workspace,
    parse_unified_diff,
)


def test_multi_hunk_insertions_and_deletions_cumulative_drift():
    original = "\n".join(f"line{i}" for i in range(1, 13)) + "\n"
    diff = (
        "--- a/data.txt\n"
        "+++ b/data.txt\n"
        "@@ -2,2 +2,5 @@\n"
        " line2\n"
        "+extra1\n"
        "+extra2\n"
        "+extra3\n"
        " line3\n"
        "@@ -6,3 +9,1 @@\n"
        "-line6\n"
        "-line7\n"
        " line8\n"
        "@@ -11,2 +12,3 @@\n"
        " line11\n"
        "-line12\n"
        "+LINE12\n"
        "+tail\n"
    )
    patch = parse_unified_diff(diff)[0]
    expected = (
        "line1\nline2\nextra1\nextra2\nextra3\nline3\nline4\nline5\n"
        "line8\nline9\nline10\nline11\nLINE12\ntail\n"
    )
    assert apply_patch(original, patch) == expected


def test_eof_add_and_remove_trailing_newline():
    # Case 1: Add trailing newline to a file that lacked one
    orig_no_nl = "x\ny"
    add_nl_diff = (
        "--- a/f.txt\n"
        "+++ b/f.txt\n"
        "@@ -1,2 +1,2 @@\n"
        " x\n"
        "-y\n"
        "\\ No newline at end of file\n"
        "+y\n"
    )
    assert apply_patch(orig_no_nl, parse_unified_diff(add_nl_diff)[0]) == "x\ny\n"

    # Case 2: Remove trailing newline from a file that had one
    orig_with_nl = "x\ny\n"
    strip_nl_diff = (
        "--- a/f.txt\n"
        "+++ b/f.txt\n"
        "@@ -1,2 +1,2 @@\n"
        " x\n"
        "-y\n"
        "+y\n"
        "\\ No newline at end of file\n"
    )
    assert apply_patch(orig_with_nl, parse_unified_diff(strip_nl_diff)[0]) == "x\ny"

    # Case 3: Context line at EOF has no newline
    ctx_no_nl_diff = (
        "--- a/f.txt\n"
        "+++ b/f.txt\n"
        "@@ -1,2 +1,2 @@\n"
        "-x\n"
        "+X\n"
        " y\n"
        "\\ No newline at end of file\n"
    )
    assert apply_patch("x\ny", parse_unified_diff(ctx_no_nl_diff)[0]) == "X\ny"


def test_eof_no_newline_mismatch_and_invalid_marker():
    # Old-side no-newline marker must fail if target actually has trailing newline
    diff = (
        "--- a/f.txt\n"
        "+++ b/f.txt\n"
        "@@ -1,1 +1,1 @@\n"
        "-only\n"
        "\\ No newline at end of file\n"
        "+ONLY\n"
    )
    patch = parse_unified_diff(diff)[0]
    with pytest.raises(PatchApplyError):
        apply_patch("only\n", patch)

    # Leading no-newline marker without a preceding hunk line is a parse error
    bad_diff = (
        "--- a/f.txt\n"
        "+++ b/f.txt\n"
        "@@ -1,1 +1,1 @@\n"
        "\\ No newline at end of file\n"
        "-a\n"
        "+b\n"
    )
    with pytest.raises(PatchParseError):
        parse_unified_diff(bad_diff)


def test_eof_non_eof_hunk_preserves_missing_trailing_newline():
    original = "one\ntwo\nthree\nfour"
    diff = (
        "--- a/f.txt\n"
        "+++ b/f.txt\n"
        "@@ -1,2 +1,2 @@\n"
        "-one\n"
        "+ONE\n"
        " two\n"
    )
    patch = parse_unified_diff(diff)[0]
    assert apply_patch(original, patch) == "ONE\ntwo\nthree\nfour"


def test_atomic_rollback_document_and_workspace():
    doc = TextDocument.from_text("r1\nr2\nr3\nr4\nr5\n")
    failing_multi_hunk = (
        "--- a/a.txt\n"
        "+++ b/a.txt\n"
        "@@ -1,2 +1,3 @@\n"
        " r1\n"
        "+inserted\n"
        " r2\n"
        "@@ -4,2 +5,2 @@\n"
        "-MISMATCH\n"
        "+R4\n"
        " r5\n"
    )
    patch = parse_unified_diff(failing_multi_hunk)[0]
    with pytest.raises(PatchApplyError):
        apply_patch_to_document(doc, patch)
    assert doc.lines == ["r1", "r2", "r3", "r4", "r5"]
    assert doc.trailing_newline is True

    # Multi-file workspace rollback when second file fails
    workspace = {
        "first.txt": "hello\nworld\n",
        "second.txt": "foo\nbar\n",
    }
    multi_file_diff = (
        "--- a/first.txt\n"
        "+++ b/first.txt\n"
        "@@ -1,2 +1,2 @@\n"
        "-hello\n"
        "+HELLO\n"
        " world\n"
        "--- a/second.txt\n"
        "+++ b/second.txt\n"
        "@@ -1,2 +1,2 @@\n"
        "-NOPE\n"
        "+FOO\n"
        " bar\n"
    )
    patches = parse_unified_diff(multi_file_diff)
    with pytest.raises(PatchApplyError):
        apply_patches_to_workspace(workspace, patches)
    assert workspace == {
        "first.txt": "hello\nworld\n",
        "second.txt": "foo\nbar\n",
    }
