from __future__ import annotations

import os
import re
from pathlib import Path

from tracecode.sandbox.base import MAX_PACKAGED_FILE_BYTES, is_test_path, should_exclude_path

_SOURCE_EXTENSIONS = frozenset(
    {
        ".py",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".mjs",
        ".cjs",
        ".rs",
        ".go",
        ".java",
        ".kt",
        ".c",
        ".cpp",
        ".cc",
        ".h",
        ".hpp",
        ".cs",
        ".rb",
        ".php",
        ".swift",
        ".scala",
    }
)

_EXPLORE_PROMPT_RE = re.compile(
    r"(?i)("
    r"\brefactor\w*|"
    r"\bcross[- ]?module\b|"
    r"\bmulti[- ]?module\b|"
    r"\barchitectur\w*|"
    r"\broot[- ]?cause\s+across\s+modules?\b|"
    r"\bacross\s+(?:multiple\s+)?modules?\b|"
    r"跨模块|多模块|重构|架构"
    r")"
)


def inspect_repo_complexity(repo_dir: Path | str) -> tuple[int, int]:
    """Return (source_file_count, total_loc) excluding tests, symlinks, and excluded paths."""
    root = Path(repo_dir).resolve()
    if not root.is_dir():
        return 0, 0

    file_count = 0
    total_loc = 0

    for dirpath, dirs, files in os.walk(root, followlinks=False):
        cur_dir = Path(dirpath)
        kept_dirs: list[str] = []
        for d in sorted(dirs):
            full_d = cur_dir / d
            if full_d.is_symlink():
                continue
            rel_d = full_d.relative_to(root).as_posix()
            if should_exclude_path(rel_d):
                continue
            if d.lower() in {"tests", "test", "__tests__"}:
                continue
            kept_dirs.append(d)
        dirs[:] = kept_dirs

        for fname in sorted(files):
            full_f = cur_dir / fname
            if full_f.is_symlink():
                continue
            if full_f.suffix.lower() not in _SOURCE_EXTENSIONS:
                continue
            rel_f = full_f.relative_to(root).as_posix()
            if should_exclude_path(rel_f) or is_test_path(rel_f):
                continue
            try:
                if full_f.stat().st_size > MAX_PACKAGED_FILE_BYTES:
                    continue
                text = full_f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            file_count += 1
            total_loc += len(text.splitlines())

    return file_count, total_loc


class ComplexityRouter:
    """Cost-aware dynamic mode selector based on repository complexity and prompt scope."""

    @staticmethod
    def select_mode(repo_dir: Path | str, prompt: str) -> tuple[str, str]:
        """Select optimal execution mode ('oneshot', 'text', or 'explore') and human-readable reason."""
        src_files, total_loc = inspect_repo_complexity(repo_dir)
        prompt_str = str(prompt or "")
        complex_match = _EXPLORE_PROMPT_RE.search(prompt_str)

        explore_triggers: list[str] = []
        if src_files >= 5:
            explore_triggers.append(f"source_files={src_files}>=5")
        if total_loc >= 700:
            explore_triggers.append(f"total_loc={total_loc}>=700")
        if complex_match:
            explore_triggers.append(f"prompt_keyword={complex_match.group(0)!r}")

        if explore_triggers:
            return (
                "explore",
                f"Selected explore mode ({', '.join(explore_triggers)}; {src_files} files, {total_loc} LOC).",
            )

        if 0 < src_files <= 2 and total_loc <= 120:
            return (
                "oneshot",
                f"Selected oneshot mode (compact repo: {src_files} source files, {total_loc} LOC, localized prompt).",
            )

        return (
            "text",
            f"Selected text mode (medium scope: {src_files} source files, {total_loc} LOC).",
        )
