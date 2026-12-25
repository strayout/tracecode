import pytest

from diffpatch import (
    PatchApplyError,
    TextDocument,
    apply_patch,
    apply_patch_to_document,
    parse_unified_diff,
)


def test_single_hunk_replacement():
    original = "alpha\nbeta\ngamma\n"
    diff = (
        "--- a/sample.txt\n"
        "+++ b/sample.txt\n"
        "@@ -1,3 +1,3 @@\n"
        " alpha\n"
        "-beta\n"
        "+BETA\n"
        " gamma\n"
    )
    patches = parse_unified_diff(diff)
    assert len(patches) == 1
    assert apply_patch(original, patches[0]) == "alpha\nBETA\ngamma\n"


def test_multi_hunk_cumulative_line_offset():
    original = "l1\nl2\nl3\nl4\nl5\nl6\n"
    diff = (
        "--- a/doc.txt\n"
        "+++ b/doc.txt\n"
        "@@ -1,2 +1,4 @@\n"
        " l1\n"
        "+inserted_a\n"
        "+inserted_b\n"
        " l2\n"
        "@@ -5,2 +7,2 @@\n"
        "-l5\n"
        "+L5\n"
        " l6\n"
    )
    patch = parse_unified_diff(diff)[0]
    assert apply_patch(original, patch) == "l1\ninserted_a\ninserted_b\nl2\nl3\nl4\nL5\nl6\n"


def test_eof_no_newline_marker_preserves_missing_newline():
    original = "first\nsecond"
    diff = (
        "--- a/eof.txt\n"
        "+++ b/eof.txt\n"
        "@@ -1,2 +1,2 @@\n"
        " first\n"
        "-second\n"
        "\\ No newline at end of file\n"
        "+SECOND\n"
        "\\ No newline at end of file\n"
    )
    patch = parse_unified_diff(diff)[0]
    assert apply_patch(original, patch) == "first\nSECOND"


def test_atomic_rollback_when_second_hunk_fails():
    doc = TextDocument.from_text("a\nb\nc\nd\n")
    diff = (
        "--- a/f.txt\n"
        "+++ b/f.txt\n"
        "@@ -1,1 +1,1 @@\n"
        "-a\n"
        "+A\n"
        "@@ -3,2 +3,2 @@\n"
        "-WRONG\n"
        "+C\n"
        " d\n"
    )
    patch = parse_unified_diff(diff)[0]
    with pytest.raises(PatchApplyError):
        apply_patch_to_document(doc, patch)
    assert doc.content == "a\nb\nc\nd\n"
