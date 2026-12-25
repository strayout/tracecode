"""Patch application routines for single documents and multi-file workspaces."""

from __future__ import annotations

from typing import Sequence

from diffpatch.errors import PatchApplyError
from diffpatch.matcher import (
    expected_old_lines,
    replacement_new_lines,
    verify_hunk_lines,
)
from diffpatch.models import FilePatch, TextDocument


def apply_patch_to_document(doc: TextDocument, patch: FilePatch) -> None:
    """Apply all hunks of `patch` to `doc` in place."""
    for hunk_idx, hunk in enumerate(patch.hunks, start=1):
        expected = expected_old_lines(hunk)
        replacement = replacement_new_lines(hunk)
        start_idx = 0 if (hunk.old_start == 0 and hunk.old_count == 0) else hunk.old_start - 1

        if not verify_hunk_lines(doc.lines, start_idx, expected):
            raise PatchApplyError(
                f"Hunk #{hunk_idx} failed context verification at line {hunk.old_start}"
            )

        doc.lines[start_idx : start_idx + len(expected)] = replacement


def apply_patch(original: str, patch: FilePatch) -> str:
    """Apply `patch` to `original` text and return the patched result."""
    doc = TextDocument.from_text(original)
    apply_patch_to_document(doc, patch)
    return doc.content


def apply_patches_to_workspace(
    files: dict[str, str], patches: Sequence[FilePatch]
) -> None:
    """Apply a sequence of FilePatch objects to a mutable path->content mapping."""
    for patch in patches:
        target_path = patch.new_path if patch.new_path != "/dev/null" else patch.old_path
        if target_path not in files:
            raise PatchApplyError(f"Target file not found in workspace: {target_path!r}")
        files[target_path] = apply_patch(files[target_path], patch)
