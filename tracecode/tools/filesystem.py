from __future__ import annotations

import difflib
import hashlib
import re
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from tracecode.sandbox.base import SandboxBackend, is_test_path, should_exclude_path, validate_rel_path
from tracecode.tools.registry import ToolDef

if TYPE_CHECKING:
    from tracecode.runtime.context import ContextCompactor

_CURLY_TRANSLATE = str.maketrans(
    {
        "\u201c": '"',
        "\u201d": '"',
        "\u2018": "'",
        "\u2019": "'",
        "\u2032": "'",
        "\u2033": '"',
    }
)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


@dataclass
class FileSnapshot:
    sha256: str
    total_lines: int
    is_partial: bool = False


class ReadFileState:
    """Thread-safe per-session read-before-edit, content-hash staleness guard, and read-unchanged dedup cache."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, FileSnapshot] = {}
        self._range_cache: dict[tuple[str, int, int], str] = {}
        self._recent_reads: list[tuple[str, str]] = []

    def record_read(
        self,
        rel_path: str,
        content: str,
        *,
        is_partial: bool = False,
        start_line: int | None = None,
        end_line: int | None = None,
    ) -> None:
        digest = _sha256_text(content)
        total_lines = len(content.splitlines())
        with self._lock:
            self._entries[rel_path] = FileSnapshot(
                sha256=digest,
                total_lines=total_lines,
                is_partial=is_partial,
            )
            if start_line is not None and end_line is not None:
                self._range_cache[(rel_path, int(start_line), int(end_line))] = digest
            self._recent_reads = [(p, c) for p, c in self._recent_reads if p != rel_path]
            self._recent_reads.append((rel_path, content))
            if len(self._recent_reads) > 8:
                self._recent_reads = self._recent_reads[-8:]

    def is_range_unchanged(self, rel_path: str, start_line: int, end_line: int, current_sha256: str) -> bool:
        with self._lock:
            cached = self._range_cache.get((rel_path, int(start_line), int(end_line)))
            return cached is not None and cached == current_sha256

    def invalidate_path(self, rel_path: str) -> None:
        with self._lock:
            self._range_cache = {k: v for k, v in self._range_cache.items() if k[0] != rel_path}

    def clear_range_cache(self) -> None:
        with self._lock:
            self._range_cache.clear()

    def recent_files(self, limit: int = 2) -> list[tuple[str, str]]:
        if limit <= 0:
            return []
        with self._lock:
            return list(reversed(self._recent_reads[-limit:]))

    def get(self, rel_path: str) -> FileSnapshot | None:
        with self._lock:
            return self._entries.get(rel_path)

    def snapshot_dict(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {
                k: {"sha256": v.sha256, "total_lines": v.total_lines, "is_partial": v.is_partial}
                for k, v in self._entries.items()
            }

    def restore_dict(self, data: dict[str, dict[str, Any]]) -> None:
        with self._lock:
            self._entries = {
                k: FileSnapshot(
                    sha256=str(v["sha256"]),
                    total_lines=int(v.get("total_lines", 0)),
                    is_partial=bool(v.get("is_partial", False)),
                )
                for k, v in (data or {}).items()
                if isinstance(v, dict) and "sha256" in v
            }
            self._range_cache.clear()
            self._recent_reads.clear()


def _strip_trailing_ws(text: str) -> str:
    return "\n".join(line.rstrip(" \t") for line in text.split("\n"))


def _is_markdown(path: str) -> bool:
    return bool(re.search(r"\.(md|mdx)$", path, re.IGNORECASE))


def _closest_match_hint(content: str, old_text: str, max_hints: int = 2) -> str:
    target_lines = [ln for ln in old_text.splitlines() if ln.strip()]
    if not target_lines:
        return ""
    anchor = target_lines[0].strip()
    src_lines = content.splitlines()
    scores: list[tuple[float, int, str]] = []
    for idx, line in enumerate(src_lines, start=1):
        ratio = difflib.SequenceMatcher(None, anchor, line.strip()).ratio()
        if ratio >= 0.45:
            scores.append((ratio, idx, line))
    scores.sort(reverse=True)
    if not scores:
        snippet = "\n".join(f"{i}: {ln}" for i, ln in enumerate(src_lines[:20], start=1))
        return f"First 20 lines of file:\n{snippet}"
    hints = []
    span = max(len(old_text.splitlines()), 4)
    for _, line_no, _ in scores[:max_hints]:
        lo = max(1, line_no - 2)
        hi = min(len(src_lines), line_no + span + 1)
        excerpt = "\n".join(f"  {i}: {src_lines[i - 1]}" for i in range(lo, hi + 1))
        block = f"Near line {line_no}:\n{excerpt}"
        if len(hints) == 0:
            slice_lines = src_lines[line_no - 1 : min(len(src_lines), line_no - 1 + span)]
            udiff = list(
                difflib.unified_diff(
                    old_text.splitlines(),
                    slice_lines,
                    fromfile="your_old_text",
                    tofile=f"actual_near_line_{line_no}",
                    lineterm="",
                )
            )
            if udiff:
                block += "\nDiff vs actual:\n" + "\n".join(udiff[:20])
        hints.append(block)
    return "\n".join(hints)


def _match_line_numbers(content: str, needle: str) -> list[int]:
    lines: list[int] = []
    start = 0
    while True:
        pos = content.find(needle, start)
        if pos == -1:
            break
        lines.append(content.count("\n", 0, pos) + 1)
        start = pos + 1
    return lines


def _find_match_with_fallback(
    content: str,
    old_text: str,
    new_text: str,
    rel_path: str,
    *,
    allow_fuzzy_fallback: bool = True,
) -> tuple[str | None, str, str]:
    """Return (actual_old_in_content, actual_new_to_insert, note)."""
    uses_crlf = "\r\n" in content
    cand_old = old_text
    cand_new = new_text
    if uses_crlf and "\r\n" not in old_text and "\n" in old_text:
        cand_old = old_text.replace("\n", "\r\n")
        if "\r\n" not in new_text and "\n" in new_text:
            cand_new = new_text.replace("\n", "\r\n")

    if cand_old in content:
        return cand_old, cand_new, ""

    if not allow_fuzzy_fallback:
        return None, cand_new, ""

    # Fallback 1: curly/straight quote normalization.
    norm_file = content.translate(_CURLY_TRANSLATE)
    norm_old = cand_old.translate(_CURLY_TRANSLATE)
    idx = norm_file.find(norm_old)
    if idx != -1 and len(norm_old) == len(cand_old):
        actual = content[idx : idx + len(cand_old)]
        return actual, cand_new, " (matched via quote normalization)"

    # Fallback 2: trailing whitespace normalization for non-Markdown files.
    if not _is_markdown(rel_path):
        lf_content = content.replace("\r\n", "\n")
        lf_old = old_text.replace("\r\n", "\n")
        stripped_old = _strip_trailing_ws(lf_old)
        src_lines = lf_content.split("\n")
        old_lines = stripped_old.split("\n")
        if old_lines:
            matches: list[tuple[int, int]] = []
            m_len = len(old_lines)
            for i in range(0, max(0, len(src_lines) - m_len + 1)):
                if [ln.rstrip(" \t") for ln in src_lines[i : i + m_len]] == old_lines:
                    matches.append((i, i + m_len))
            if len(matches) == 1:
                s_i, e_i = matches[0]
                actual_lf = "\n".join(src_lines[s_i:e_i])
                actual_disk = actual_lf.replace("\n", "\r\n") if uses_crlf else actual_lf
                clean_new = _strip_trailing_ws(new_text.replace("\r\n", "\n"))
                new_disk = clean_new.replace("\n", "\r\n") if uses_crlf else clean_new
                return actual_disk, new_disk, " (matched via trailing-whitespace normalization)"

    return None, cand_new, ""


def make_filesystem_tools(
    sandbox: SandboxBackend,
    *,
    allow_test_edits: bool = False,
    extra_test_paths: list[str] | None = None,
    read_file_state: ReadFileState | None = None,
    enforce_read_before_edit: bool = False,
    allow_fuzzy_edit_fallback: bool = True,
    compactor: ContextCompactor | None = None,
    run_id: str | None = None,
    include_write_file: bool = True,
    use_tool_output_limits: bool = True,
    enable_read_dedup: bool = False,
) -> list[ToolDef]:
    rf_state = read_file_state if read_file_state is not None else ReadFileState()

    def list_files_handler(args: dict[str, Any]) -> str:
        path = str(args.get("path", ".") or ".")
        norm = validate_rel_path(path, allow_dot=True)
        files = sandbox.list_files(norm)
        if not files:
            return "(no files found)"
        return "\n".join(files[:200])

    def search_text_handler(args: dict[str, Any]) -> str:
        query = str(args.get("query", ""))
        if not query:
            raise ValueError("'query' must be non-empty.")
        path = str(args.get("path", ".") or ".")
        norm = validate_rel_path(path, allow_dot=True)
        case_sensitive = bool(args.get("case_sensitive", False))
        needle = query if case_sensitive else query.lower()
        matches: list[str] = []
        for rel in sandbox.list_files(norm):
            if should_exclude_path(rel):
                continue
            if rel.endswith((".png", ".jpg", ".pyc", ".so", ".dll", ".zip", ".npy", ".npz")):
                continue
            try:
                content = sandbox.read_file(rel)
            except (FileNotFoundError, OSError, UnicodeDecodeError):
                continue
            for idx, line in enumerate(content.splitlines(), start=1):
                hay = line if case_sensitive else line.lower()
                if needle in hay:
                    matches.append(f"{rel}:{idx}: {line.strip()[:180]}")
                    if len(matches) >= 50:
                        matches.append("... [match limit 50 reached; narrow query or path]")
                        return "\n".join(matches)
        return "\n".join(matches) if matches else f"No matches found for {query!r}."

    def read_file_handler(args: dict[str, Any]) -> str:
        path = str(args.get("path", ""))
        norm = validate_rel_path(path)
        start_line = max(1, int(args.get("start_line", 1) or 1))
        end_line = int(args.get("end_line", 200) or 200)
        if end_line < start_line:
            raise ValueError("end_line must be >= start_line.")
        end_line = min(end_line, start_line + 399)
        content = sandbox.read_file(norm)
        lines = content.splitlines()
        total = len(lines)
        if total > 0 and start_line > total:
            raise ValueError(f"start_line {start_line} exceeds file length {total} for {norm}.")
        eff_end = min(end_line, total) if total > 0 else 0
        cur_sha = _sha256_text(content)
        if enable_read_dedup and total > 0 and rf_state.is_range_unchanged(norm, start_line, eff_end, cur_sha):
            return f"[file_unchanged: {norm} lines {start_line}-{eff_end} unchanged (sha256 match); reuse earlier content]"
        is_partial = (start_line > 1) or (end_line < total)
        # Always record the full file sha256 so edit staleness checks stay exact.
        rf_state.record_read(
            norm,
            content,
            is_partial=is_partial,
            start_line=start_line if total > 0 else None,
            end_line=eff_end if total > 0 else None,
        )
        if total == 0:
            return f"{norm} (empty file)"
        slice_lines = lines[start_line - 1 : end_line]
        numbered = "\n".join(f"{start_line + i}: {ln}" for i, ln in enumerate(slice_lines))
        return f"File: {norm} (lines {start_line}-{eff_end} of {total})\n{numbered}"

    def _validate_edit_target(norm: str, content: str, *, verb: str) -> None:
        if not allow_test_edits and is_test_path(norm, extra_test_paths):
            raise PermissionError(
                f"Policy denied: editing test/config file {norm!r} is forbidden. Fix source code instead."
            )
        snap = rf_state.get(norm)
        if enforce_read_before_edit and snap is None:
            raise ValueError(
                f"ERR_NOT_READ: You must call read_file on '{norm}' before {verb} it."
            )
        if snap is not None and _sha256_text(content) != snap.sha256:
            raise ValueError(
                f"ERR_STALE_FILE: '{norm}' has been modified on disk since your last read_file. "
                "Re-read the file with read_file before retrying."
            )

    def replace_in_file_handler(args: dict[str, Any]) -> str:
        path = str(args.get("path", ""))
        old_text = args.get("old_text")
        new_text = args.get("new_text")
        if not isinstance(old_text, str) or not old_text:
            raise ValueError("'old_text' must be a non-empty string.")
        if not isinstance(new_text, str):
            raise ValueError("'new_text' must be a string.")
        if old_text == new_text:
            raise ValueError("ERR_NOOP_EDIT: 'old_text' and 'new_text' are identical.")
        norm = validate_rel_path(path)
        if not allow_test_edits and is_test_path(norm, extra_test_paths):
            raise PermissionError(
                f"Policy denied: editing test/config file {norm!r} is forbidden. Fix source code instead."
            )
        content = sandbox.read_file(norm)
        _validate_edit_target(norm, content, verb="editing")

        actual_old, actual_new, note = _find_match_with_fallback(
            content,
            old_text,
            new_text,
            norm,
            allow_fuzzy_fallback=allow_fuzzy_edit_fallback,
        )
        if actual_old is None:
            hint = _closest_match_hint(content, old_text)
            raise ValueError(
                f"old_text not found verbatim in {norm}. Copy exact indentation and context.\n{hint}"
            )
        first = content.find(actual_old)
        if content.find(actual_old, first + 1) != -1:
            line_nos = _match_line_numbers(content, actual_old)
            raise ValueError(
                f"Ambiguous edit: old_text matched {len(line_nos)} times in {norm} at lines {line_nos}. "
                "Provide more surrounding context lines to make the match unique."
            )

        # Clean line deletion: avoid leaving orphan blank lines when deleting whole line(s).
        if actual_new == "" and not actual_old.endswith("\n"):
            if content[first + len(actual_old) : first + len(actual_old) + 2] == "\r\n":
                actual_old = actual_old + "\r\n"
            elif content[first + len(actual_old) : first + len(actual_old) + 1] == "\n":
                actual_old = actual_old + "\n"

        updated = content[:first] + actual_new + content[first + len(actual_old) :]
        sandbox.write_file(norm, updated)
        rf_state.invalidate_path(norm)
        rf_state.record_read(norm, updated, is_partial=False)
        line_no = content.count("\n", 0, first) + 1
        return (
            f"Updated {norm} at line {line_no} "
            f"({len(old_text.splitlines())} -> {len(new_text.splitlines())} lines){note}."
        )

    def write_file_handler(args: dict[str, Any]) -> str:
        path = str(args.get("path", ""))
        content = args.get("content")
        if not isinstance(content, str):
            raise ValueError("'content' must be a string.")
        norm = validate_rel_path(path)
        if not allow_test_edits and is_test_path(norm, extra_test_paths):
            raise PermissionError(
                f"Policy denied: editing test/config file {norm!r} is forbidden. Fix source code instead."
            )
        exists = False
        existing_content = ""
        try:
            existing_content = sandbox.read_file(norm)
            exists = True
        except FileNotFoundError:
            exists = False
        if exists:
            _validate_edit_target(norm, existing_content, verb="overwriting")
        elif enforce_read_before_edit and rf_state.get(norm) is not None:
            raise ValueError(
                f"ERR_STALE_FILE: '{norm}' was previously read but no longer exists on disk. "
                "Verify workspace state before writing."
            )
        sandbox.write_file(norm, content)
        rf_state.invalidate_path(norm)
        rf_state.record_read(norm, content, is_partial=False)
        verb = "Overwrote" if exists else "Created"
        return f"{verb} {norm} ({len(content.splitlines())} lines, {len(content)} chars)."

    tools: list[ToolDef] = [
        ToolDef(
            name="list_files",
            description="List files in the repository workspace (relative paths).",
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative directory path (default '.').",
                    }
                },
            },
            handler=list_files_handler,
            read_only=True,
            concurrency_safe=True,
        ),
        ToolDef(
            name="search_text",
            description="Search for a literal substring across workspace files and return file:line matches.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Substring to search for."},
                    "path": {"type": "string", "description": "Relative directory or file (default '.')."},
                    "case_sensitive": {"type": "boolean", "description": "Case-sensitive search (default false)."},
                },
                "required": ["query"],
            },
            handler=search_text_handler,
            read_only=True,
            concurrency_safe=True,
        ),
        ToolDef(
            name="read_file",
            description="Read a workspace file with 1-indexed line numbers. Must be called before editing an existing file.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative file path."},
                    "start_line": {"type": "integer", "description": "1-indexed start line (default 1)."},
                    "end_line": {"type": "integer", "description": "1-indexed end line inclusive (default 200)."},
                },
                "required": ["path"],
            },
            handler=read_file_handler,
            read_only=True,
            concurrency_safe=True,
            output_limit=(18000 if use_tool_output_limits else None),
        ),
        ToolDef(
            name="replace_in_file",
            description=(
                "Replace an exact, unique text snippet in a source file. "
                "Read the file first with read_file. Editing test files is forbidden."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative file path to edit."},
                    "old_text": {"type": "string", "description": "Exact existing text to replace (must occur once)."},
                    "new_text": {"type": "string", "description": "Replacement text."},
                },
                "required": ["path", "old_text", "new_text"],
            },
            handler=replace_in_file_handler,
            sensitive=True,
            read_only=False,
            concurrency_safe=False,
        ),
    ]

    if include_write_file:
        tools.append(
            ToolDef(
                name="write_file",
                description=(
                    "Create a new file or completely overwrite an existing file (prefer replace_in_file for small edits; "
                    "existing files must be read first with read_file)."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative file path."},
                        "content": {"type": "string", "description": "Full UTF-8 file content."},
                    },
                    "required": ["path", "content"],
                },
                handler=write_file_handler,
                sensitive=True,
                read_only=False,
                concurrency_safe=False,
            )
        )

    if compactor is not None and run_id:
        def read_artifact_handler(args: dict[str, Any]) -> str:
            art_id = str(args.get("artifact_id", "") or "")
            start_line = max(1, int(args.get("start_line", 1) or 1))
            end_line = int(args.get("end_line", 200) or 200)
            return compactor.read_artifact(run_id, art_id, start_line=start_line, end_line=end_line)

        tools.append(
            ToolDef(
                name="read_artifact",
                description="Read line ranges of a persisted large tool output artifact returned by <persisted-output>.",
                parameters={
                    "type": "object",
                    "properties": {
                        "artifact_id": {"type": "string", "description": "Artifact ID from <persisted-output>."},
                        "start_line": {"type": "integer", "description": "1-indexed start line (default 1)."},
                        "end_line": {"type": "integer", "description": "1-indexed end line inclusive (default 200)."},
                    },
                    "required": ["artifact_id"],
                },
                handler=read_artifact_handler,
                read_only=True,
                concurrency_safe=True,
                output_limit=(18000 if use_tool_output_limits else None),
            )
        )

    return tools
