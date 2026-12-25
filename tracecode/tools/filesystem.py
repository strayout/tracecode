from __future__ import annotations

import difflib
from typing import Any

from tracecode.sandbox.base import SandboxBackend, is_test_path, validate_rel_path
from tracecode.tools.registry import ToolDef


def _closest_match_hint(content: str, old_text: str, max_hints: int = 3) -> str:
    target_lines = [ln.strip() for ln in old_text.splitlines() if ln.strip()]
    if not target_lines:
        return ""
    anchor = target_lines[0]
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
    for _, line_no, _ in scores[:max_hints]:
        lo = max(1, line_no - 2)
        hi = min(len(src_lines), line_no + 4)
        excerpt = "\n".join(f"  {i}: {src_lines[i - 1]}" for i in range(lo, hi + 1))
        hints.append(f"Near line {line_no}:\n{excerpt}")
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


def make_filesystem_tools(
    sandbox: SandboxBackend,
    *,
    allow_test_edits: bool = False,
    extra_test_paths: list[str] | None = None,
) -> list[ToolDef]:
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
            if rel.endswith((".png", ".jpg", ".pyc", ".so", ".dll", ".zip")):
                continue
            try:
                content = sandbox.read_file(rel)
            except (FileNotFoundError, OSError):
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
        if total == 0:
            return f"{norm} (empty file)"
        slice_lines = lines[start_line - 1 : end_line]
        numbered = "\n".join(f"{start_line + i}: {ln}" for i, ln in enumerate(slice_lines))
        return f"File: {norm} (lines {start_line}-{min(end_line, total)} of {total})\n{numbered}"

    def replace_in_file_handler(args: dict[str, Any]) -> str:
        path = str(args.get("path", ""))
        old_text = args.get("old_text")
        new_text = args.get("new_text")
        if not isinstance(old_text, str) or not old_text:
            raise ValueError("'old_text' must be a non-empty string.")
        if not isinstance(new_text, str):
            raise ValueError("'new_text' must be a string.")
        norm = validate_rel_path(path)
        if not allow_test_edits and is_test_path(norm, extra_test_paths):
            raise PermissionError(
                f"Policy denied: editing test/config file {norm!r} is forbidden. Fix source code instead."
            )
        content = sandbox.read_file(norm)
        # Preserve original file line endings while accepting LF-normalized LLM patches.
        uses_crlf = "\r\n" in content
        match_old = old_text
        match_new = new_text
        if uses_crlf and "\r\n" not in old_text and "\n" in old_text:
            match_old = old_text.replace("\n", "\r\n")
            if "\r\n" not in new_text and "\n" in new_text:
                match_new = new_text.replace("\n", "\r\n")
        first = content.find(match_old)
        if first == -1:
            hint = _closest_match_hint(content, old_text)
            raise ValueError(
                f"old_text not found verbatim in {norm}. Copy exact indentation and context.\n{hint}"
            )
        if content.find(match_old, first + 1) != -1:
            line_nos = _match_line_numbers(content, match_old)
            raise ValueError(
                f"Ambiguous edit: old_text matched {len(line_nos)} times in {norm} at lines {line_nos}. "
                "Provide more surrounding context lines to make the match unique."
            )
        updated = content[:first] + match_new + content[first + len(match_old) :]
        sandbox.write_file(norm, updated)
        line_no = content.count("\n", 0, first) + 1
        return f"Updated {norm} at line {line_no} ({len(old_text.splitlines())} -> {len(new_text.splitlines())} lines)."

    return [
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
        ),
        ToolDef(
            name="read_file",
            description="Read a workspace file with 1-indexed line numbers.",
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
        ),
        ToolDef(
            name="replace_in_file",
            description=(
                "Replace an exact, unique text snippet in a source file. "
                "Provide enough context lines so old_text matches exactly once. Editing test files is forbidden."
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
        ),
    ]
