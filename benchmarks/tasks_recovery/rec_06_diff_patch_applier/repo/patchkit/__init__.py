"""Unified diff parser and strict line-ending-preserving patch applier."""

from patchkit.applier import PatchApplyError, apply_file_patch, apply_patch
from patchkit.models import FilePatch, Hunk, HunkLine
from patchkit.parser import PatchParseError, parse_unified_diff

__all__ = [
    "FilePatch",
    "Hunk",
    "HunkLine",
    "PatchApplyError",
    "PatchParseError",
    "apply_file_patch",
    "apply_patch",
    "parse_unified_diff",
]
