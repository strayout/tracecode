"""Pure-Python unified diff parser and atomic patch applier."""

from diffpatch.applier import (
    apply_patch,
    apply_patch_to_document,
    apply_patches_to_workspace,
)
from diffpatch.errors import PatchApplyError, PatchError, PatchParseError
from diffpatch.models import FilePatch, Hunk, HunkLine, TextDocument
from diffpatch.parser import parse_unified_diff

__all__ = [
    "FilePatch",
    "Hunk",
    "HunkLine",
    "PatchApplyError",
    "PatchError",
    "PatchParseError",
    "TextDocument",
    "apply_patch",
    "apply_patch_to_document",
    "apply_patches_to_workspace",
    "parse_unified_diff",
]
