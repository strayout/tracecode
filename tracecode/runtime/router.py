from __future__ import annotations

import os
import re
from pathlib import Path

from tracecode.sandbox.base import MAX_PACKAGED_FILE_BYTES, exclude_workspace_entry, is_test_path, should_exclude_path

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


def inspect_repo_metrics(repo_dir: Path | str) -> tuple[int, int, int]:
    """Return (source_file_count, total_loc, max_py_file_loc) excluding tests, junctions, symlinks, and excluded paths."""
    root = Path(repo_dir).resolve()
    if not root.is_dir():
        return 0, 0, 0

    file_count = 0
    total_loc = 0
    max_py_file_loc = 0

    for dirpath, dirs, files in os.walk(root, followlinks=False):
        cur_dir = Path(dirpath)
        kept_dirs: list[str] = []
        for d in sorted(dirs):
            full_d = cur_dir / d
            try:
                if exclude_workspace_entry(full_d):
                    continue
                resolved_d = full_d.resolve()
            except OSError:
                continue
            if not resolved_d.is_relative_to(root):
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
            if full_f.suffix.lower() not in _SOURCE_EXTENSIONS:
                continue
            try:
                if exclude_workspace_entry(full_f):
                    continue
                resolved_f = full_f.resolve()
            except OSError:
                continue
            if not resolved_f.is_relative_to(root):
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
            loc = len(text.splitlines())
            file_count += 1
            total_loc += loc
            if full_f.suffix.lower() == ".py" and loc > max_py_file_loc:
                max_py_file_loc = loc

    return file_count, total_loc, max_py_file_loc


def inspect_repo_complexity(repo_dir: Path | str) -> tuple[int, int]:
    """Return (source_file_count, total_loc) excluding tests, junctions, symlinks, and excluded paths."""
    src_files, total_loc, _max_py_loc = inspect_repo_metrics(repo_dir)
    return src_files, total_loc


class ComplexityRouter:
    """Cost-aware V3.1 dynamic mode selector calibrated against V3.0 and upstream OSS evaluations.

    Empirical calibration:
    - Subagent cold-start costs ~9.3k-22.8k tokens/call; reserve `explore` for genuinely large repos
      (>=15 files or >=2500 LOC) or cross-module prompts on mid/large repos (>=8 files or >=1200 LOC).
    - AST symbol tools add +10.9% input overhead on compact repos (Slice 2), yet cut boltons #513
      (large single-file Python module) tokens by -51.4%; route large Python modules (>=450 LOC)
      or larger repos (>=1200 LOC) to `ast`.
    """

    @staticmethod
    def select_mode(repo_dir: Path | str, prompt: str) -> tuple[str, str]:
        """Select optimal execution mode ('oneshot', 'text', 'ast', or 'explore') and human-readable reason."""
        src_files, total_loc, max_py_loc = inspect_repo_metrics(repo_dir)
        prompt_str = str(prompt or "")
        complex_match = _EXPLORE_PROMPT_RE.search(prompt_str)

        explore_triggers: list[str] = []
        if src_files >= 15:
            explore_triggers.append(f"source_files={src_files}>=15")
        if total_loc >= 2500:
            explore_triggers.append(f"total_loc={total_loc}>=2500")
        if complex_match and (src_files >= 8 or total_loc >= 1200):
            explore_triggers.append(
                f"prompt_keyword={complex_match.group(0)!r}&scope=({src_files}f/{total_loc}L)"
            )

        if explore_triggers:
            return (
                "explore",
                f"Selected explore mode ({', '.join(explore_triggers)}; {src_files} files, {total_loc} LOC, max_py={max_py_loc} LOC).",
            )

        ast_triggers: list[str] = []
        if max_py_loc >= 450:
            ast_triggers.append(f"max_py_loc={max_py_loc}>=450")
        if total_loc >= 1200:
            ast_triggers.append(f"total_loc={total_loc}>=1200")
        if ast_triggers:
            return (
                "ast",
                f"Selected ast mode ({', '.join(ast_triggers)}; {src_files} files, {total_loc} LOC).",
            )

        if 0 < src_files <= 2 and total_loc <= 120 and not complex_match:
            return (
                "oneshot",
                f"Selected oneshot mode (compact repo: {src_files} source files, {total_loc} LOC, localized prompt).",
            )

        return (
            "text",
            f"Selected text mode (standard scope: {src_files} source files, {total_loc} LOC, max_py={max_py_loc} LOC).",
        )
