"""Strict unified diff patch applier with context validation."""

from __future__ import annotations

from patchkit.models import FilePatch, Hunk
from patchkit.parser import parse_unified_diff


class PatchApplyError(ValueError):
    """Raised when a hunk does not match the target file contents."""


def _detect_line_ending(content: str) -> str:
    if "\r\n" in content:
        return "\r\n"
    return "\n"


def _split_source_lines(content: str) -> tuple[list[str], bool]:
    """Split file text into stripped logical lines plus `had_trailing_newline`."""
    if not content:
        return [], False
    normalized = content.replace("\r\n", "\n")
    had_trailing_nl = normalized.endswith("\n")
    lines = normalized.split("\n")
    if had_trailing_nl:
        lines.pop()
    return lines, had_trailing_nl


def _verify_and_build_replacement(
    buf: list[str],
    hunk: Hunk,
    start_idx: int,
) -> tuple[int, list[str]]:
    expected_old = hunk.old_lines()
    end_idx = start_idx + len(expected_old)
    if start_idx < 0 or end_idx > len(buf):
        raise PatchApplyError(
            f"Hunk @@ -{hunk.old_start},{hunk.old_count} @@ out of bounds "
            f"(index {start_idx}..{end_idx}, file has {len(buf)} lines)"
        )

    for offset, expected_line in enumerate(expected_old):
        actual = buf[start_idx + offset]
        if actual != expected_line.text:
            raise PatchApplyError(
                f"Context mismatch at line {start_idx + offset + 1}: "
                f"expected {expected_line.text!r}, got {actual!r}"
            )

    replacement = [ln.text for ln in hunk.new_lines()]
    return end_idx, replacement


def apply_file_patch(original_text: str, file_patch: FilePatch) -> str:
    """Apply all hunks of `file_patch` to `original_text` and return patched text."""
    lines, had_trailing_nl = _split_source_lines(original_text)
    working = list(lines)

    for hunk in file_patch.hunks:
        if hunk.old_start == 0 and hunk.old_count == 0:
            start_idx = 0
        else:
            start_idx = hunk.old_start - 1

        end_idx, replacement = _verify_and_build_replacement(working, hunk, start_idx)
        working[start_idx:end_idx] = replacement

    if not working:
        return ""
    output = "\n".join(working)
    if had_trailing_nl or working:
        output += "\n"
    return output


def apply_patch(original_text: str, diff_text: str) -> str:
    """Parse a single-file unified diff and apply it to `original_text`."""
    patches = parse_unified_diff(diff_text)
    if not patches:
        return original_text
    if len(patches) > 1:
        raise PatchApplyError(f"Expected 1 file patch, found {len(patches)}")
    return apply_file_patch(original_text, patches[0])


def can_apply_patch(original_text: str, diff_text: str) -> tuple[bool, str]:
    """Dry-run patch application returning `(ok, error_message)`."""
    try:
        apply_patch(original_text, diff_text)
        return True, ""
    except (PatchApplyError, ValueError) as exc:
        return False, str(exc)


def apply_multi_file_patch(
    files: dict[str, str],
    diff_text: str,
) -> dict[str, str]:
    """Atomically apply a multi-file unified diff to an in-memory file map."""
    patches = parse_unified_diff(diff_text)
    staged: dict[str, str] = dict(files)
    for fp in patches:
        if fp.old_path == "/dev/null":
            staged[fp.new_path] = apply_file_patch("", fp)
        elif fp.new_path == "/dev/null":
            if fp.old_path not in staged:
                raise PatchApplyError(f"Cannot delete missing file: {fp.old_path}")
            apply_file_patch(staged[fp.old_path], fp)
            del staged[fp.old_path]
        else:
            target = fp.target_path
            if target not in staged:
                raise PatchApplyError(f"Target file not found: {target}")
            staged[target] = apply_file_patch(staged[target], fp)
    return staged


def patch_statistics(diff_text: str) -> dict[str, int]:
    """Return aggregate file, hunk, addition, and deletion counts for a diff."""
    patches = parse_unified_diff(diff_text)
    hunks = 0
    added = 0
    removed = 0
    for fp in patches:
        hunks += len(fp.hunks)
        for h in fp.hunks:
            for ln in h.lines:
                if ln.kind == "+":
                    added += 1
                elif ln.kind == "-":
                    removed += 1
    return {
        "files": len(patches),
        "hunks": hunks,
        "added": added,
        "removed": removed,
    }


def make_unified_diff(
    old_text: str,
    new_text: str,
    *,
    filename: str = "file.txt",
    context_lines: int = 3,
) -> str:
    """Generate a unified diff string using Python's stdlib difflib."""
    import difflib

    old_lines = old_text.splitlines(keepends=True)
    new_lines = new_text.splitlines(keepends=True)
    diff_iter = difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile=f"a/{filename}",
        tofile=f"b/{filename}",
        n=context_lines,
    )
    return "".join(diff_iter)
