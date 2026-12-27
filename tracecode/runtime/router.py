from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from tracecode.models import ToolCall, ToolResult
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

    @staticmethod
    def select_dynamic_initial_mode(
        repo_dir: Path | str,
        prompt: str,
        *,
        allow_oneshot: bool = False,
    ) -> tuple[str, str]:
        """Select lean starting tier for V3.4 dynamic escalation (`oneshot`, `text`, or `ast`).

        Unlike static `select_mode`, single-file or few-file monoliths (<8 source files) do NOT pay
        upfront `explore_codebase` subagent cold-start tax; they start in `ast` and escalate to
        `explore_codebase` mid-run only if search/edit/test friction signals fire.
        """
        src_files, total_loc, max_py_loc = inspect_repo_metrics(repo_dir)
        prompt_str = str(prompt or "")
        complex_match = _EXPLORE_PROMPT_RE.search(prompt_str)

        if allow_oneshot and 0 < src_files <= 2 and total_loc <= 120 and not complex_match:
            return (
                "oneshot",
                f"Dynamic prior selected oneshot (compact repo: {src_files} files, {total_loc} LOC).",
            )

        if src_files >= 15 or (src_files >= 8 and (total_loc >= 2500 or complex_match)):
            return (
                "explore",
                f"Dynamic prior selected explore ({src_files} files, {total_loc} LOC, max_py={max_py_loc} LOC).",
            )

        if max_py_loc >= 450 or total_loc >= 1200:
            return (
                "ast",
                f"Dynamic prior selected ast ({src_files} files, {total_loc} LOC, max_py={max_py_loc} LOC; subagent gated on friction).",
            )

        return (
            "text",
            f"Dynamic prior selected text ({src_files} files, {total_loc} LOC, max_py={max_py_loc} LOC; AST/subagent gated on friction).",
        )


@dataclass
class EscalationDecision:
    unlock_ast: bool = False
    unlock_explore: bool = False
    trigger: str = ""
    reason: str = ""


@dataclass
class EscalationTracker:
    """Runtime friction state machine for hot-unlocking higher-tier tools (`text -> ast -> explore`)."""

    ast_enabled: bool = False
    explore_enabled: bool = False
    search_miss_streak: int = 0
    failed_edits: int = 0
    failed_tests_after_edit: int = 0
    edited_once: bool = False
    inspected_files: set[str] = field(default_factory=set)

    def snapshot(self) -> dict:
        return {**vars(self), "inspected_files": sorted(self.inspected_files)}

    @classmethod
    def restore(cls, data: dict) -> EscalationTracker:
        return cls(**{**data, "inspected_files": set(data.get("inspected_files", []))})

    @property
    def current_tier(self) -> str:
        if self.explore_enabled:
            return "explore"
        if self.ast_enabled:
            return "ast"
        return "text"

    def observe_step(
        self,
        tool_calls: list[ToolCall],
        tool_results: list[ToolResult],
        *,
        step_index: int,
        max_steps: int,
        remaining_tokens: int,
        max_tokens: int,
    ) -> EscalationDecision:
        res_by_id = {r.tool_call_id: r for r in tool_results}
        saw_large_read = False
        saw_post_edit_test_fail = False

        for tc in tool_calls:
            res = res_by_id.get(tc.id)
            if res is None:
                continue
            path_arg = str((tc.arguments or {}).get("path", "") or "").strip()
            if (res.ok and tc.name in {"read_file", "read_symbol", "replace_in_file", "write_file"}
                    and Path(path_arg).suffix.lower() in _SOURCE_EXTENSIONS and not is_test_path(path_arg)):
                self.inspected_files.add(path_arg)

            if tc.name == "search_text":
                out = (res.output or "").strip()
                is_miss = (
                    not out
                    or "[match limit 50 reached;" in out
                    or out.startswith("No matches found")
                    or res.truncated
                    or bool(res.artifact_path)
                )
                if res.ok and is_miss:
                    self.search_miss_streak += 1
                else:
                    self.search_miss_streak = 0

            elif tc.name == "read_file":
                out = res.output or ""
                header = re.match(r"File: [^\n]+ \(lines \d+-\d+ of (\d+)\)", out)
                if res.ok and path_arg.endswith(".py") and header and int(header[1]) >= 450:
                    saw_large_read = True

            elif tc.name in {"replace_in_file", "write_file"}:
                if res.ok:
                    self.edited_once = True
                else:
                    self.failed_edits += 1

            elif tc.name == "run_tests":
                if res.test_baseline == "same_failures":
                    # Known failing scope is not evidence of a new regression or a pass.
                    continue
                out_str = (res.output or "").lstrip()
                passed = bool(res.ok and out_str.startswith("[EXIT=0") and not out_str.startswith("[TIMEOUT"))
                if passed:
                    self.failed_tests_after_edit = 0
                    saw_post_edit_test_fail = False
                elif self.edited_once and out_str.startswith(("[EXIT=", "[TIMEOUT")):
                    self.failed_tests_after_edit += 1
                    saw_post_edit_test_fail = True

        unlock_ast = False
        unlock_explore = False
        triggers: list[str] = []
        reasons: list[str] = []

        if not self.ast_enabled:
            if self.search_miss_streak >= 2:
                unlock_ast = True
                triggers.append("search_miss_streak")
                reasons.append(f"{self.search_miss_streak} consecutive empty/broad text searches")
            elif saw_large_read:
                unlock_ast = True
                triggers.append("large_file_read")
                reasons.append("read a Python file with at least 450 lines")
            elif self.failed_edits >= 1:
                unlock_ast = True
                triggers.append("edit_mismatch")
                reasons.append("file edit mismatch requiring exact symbol boundaries")
            elif saw_post_edit_test_fail:
                unlock_ast = True
                triggers.append("post_edit_test_failure")
                reasons.append("test failure after edit requiring cross-file reference verification")

        can_afford_explore = (
            (not self.explore_enabled)
            and remaining_tokens * 100 > max_tokens * 35
            and step_index <= max(1, max_steps - 2)
        )
        if can_afford_explore:
            if self.failed_tests_after_edit >= 2:
                unlock_explore = True
                triggers.append("repeated_test_failure")
                reasons.append(
                    f"{self.failed_tests_after_edit} failing test runs after edits with {remaining_tokens} tokens remaining"
                )
            elif len(self.inspected_files) >= 3 and (self.search_miss_streak >= 2 or self.failed_edits >= 2):
                unlock_explore = True
                triggers.append("multi_file_friction")
                reasons.append(
                    f"broad multi-file friction across {len(self.inspected_files)} files"
                )

        if unlock_ast:
            self.ast_enabled = True
        if unlock_explore:
            if not self.ast_enabled:
                unlock_ast = True
                self.ast_enabled = True
            self.explore_enabled = True

        if not (unlock_ast or unlock_explore):
            return EscalationDecision()

        return EscalationDecision(
            unlock_ast=unlock_ast,
            unlock_explore=unlock_explore,
            trigger="+".join(triggers),
            reason="; ".join(reasons),
        )
