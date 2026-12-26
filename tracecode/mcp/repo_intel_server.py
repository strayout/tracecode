"""Zero-dependency stdio MCP server exposing read-only repository intelligence tools."""

from __future__ import annotations

import ast
import json
import os
import sys
from pathlib import Path
from typing import Any

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules", "dist", "build", "target", ".tracecode_backups"}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "project_outline",
        "description": "Summarize Python module structure, file counts, LOC, and test files for a local repository directory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo_dir": {"type": "string", "description": "Absolute path to the repository directory."}
            },
            "required": ["repo_dir"],
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "search_symbols",
        "description": "Search Python classes and functions across a repository directory using AST.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo_dir": {"type": "string", "description": "Absolute path to the repository directory."},
                "query": {"type": "string", "description": "Case-insensitive substring to match symbol names."},
            },
            "required": ["repo_dir", "query"],
        },
        "annotations": {"readOnlyHint": True},
    },
]


SKIP_DIRS_LOWER = frozenset(
    {".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules", "dist", "build", "target", ".tracecode_backups"}
)


def _iter_py_files(root: Path):
    for r, dirs, files in os.walk(root, followlinks=False):
        r_path = Path(r)
        kept: list[str] = []
        for d in sorted(dirs):
            if d.lower() in SKIP_DIRS_LOWER:
                continue
            cand = r_path / d
            if cand.is_symlink():
                continue
            kept.append(d)
        dirs[:] = kept
        for f in sorted(files):
            if f.endswith(".py"):
                fp = r_path / f
                if not fp.is_symlink():
                    yield fp


def _validate_repo_dir(raw_dir: str) -> Path:
    p = Path(raw_dir)
    if p.is_symlink():
        raise PermissionError(f"Symlink repository root rejected: {raw_dir!r}")
    root = p.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Directory not found: {root}")
    allowed_env = os.environ.get("TRACECODE_MCP_ALLOWED_ROOTS", "").strip()
    if not allowed_env:
        raise PermissionError("TRACECODE_MCP_ALLOWED_ROOTS is not configured; refusing host directory inspection.")
    allowed_roots = [Path(x).resolve() for x in allowed_env.split(os.pathsep) if x.strip()]
    if not any(root == ar or root.is_relative_to(ar) for ar in allowed_roots):
        raise PermissionError(f"Repository root outside TRACECODE_MCP_ALLOWED_ROOTS: {root}")
    return root


def _handle_project_outline(args: dict[str, Any]) -> str:
    root = _validate_repo_dir(str(args.get("repo_dir", "")))
    py_count = 0
    total_loc = 0
    test_files: list[str] = []
    module_entries: list[str] = []
    for p in _iter_py_files(root):
        rel = p.relative_to(root).as_posix()
        try:
            lines = len(p.read_text(encoding="utf-8", errors="replace").splitlines())
        except OSError:
            continue
        py_count += 1
        total_loc += lines
        if rel.startswith("tests/") or p.name.startswith("test_"):
            test_files.append(rel)
        elif len(module_entries) < 60:
            module_entries.append(f"- {rel} ({lines} LOC)")
    summary = [
        f"Repository: {root.name}",
        f"Python files: {py_count} | Total LOC: {total_loc} | Test files: {len(test_files)}",
        "Source modules:",
        *(module_entries or ["(none)"]),
        "Test files:",
        *([f"- {t}" for t in test_files[:30]] or ["(none)"]),
    ]
    return "\n".join(summary)


def _handle_search_symbols(args: dict[str, Any]) -> str:
    root = _validate_repo_dir(str(args.get("repo_dir", "")))
    query = str(args.get("query", "")).strip().lower()
    hits: list[str] = []
    for p in _iter_py_files(root):
        rel = p.relative_to(root).as_posix()
        try:
            src = p.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(src, filename=rel)
        except (OSError, SyntaxError):
            continue
        for node in tree.body:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                if not query or query in node.name.lower():
                    kind = "class" if isinstance(node, ast.ClassDef) else "def"
                    hits.append(f"{rel}:{node.lineno}-{getattr(node, 'end_lineno', node.lineno)}: {kind} {node.name}")
                if isinstance(node, ast.ClassDef):
                    for sub in node.body:
                        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            qname = f"{node.name}.{sub.name}"
                            if not query or query in qname.lower():
                                hits.append(f"{rel}:{sub.lineno}-{getattr(sub, 'end_lineno', sub.lineno)}: method {qname}")
            if len(hits) >= 60:
                break
        if len(hits) >= 60:
            break
    return "\n".join(hits) if hits else f"No symbols matched {query!r}."


def _respond(msg_id: Any, result: Any = None, error: dict[str, Any] | None = None) -> None:
    payload: dict[str, Any] = {"jsonrpc": "2.0", "id": msg_id}
    if error is not None:
        payload["error"] = error
    else:
        payload["result"] = result
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        try:
            req = json.loads(text)
        except json.JSONDecodeError:
            continue
        method = req.get("method")
        msg_id = req.get("id")
        params = req.get("params") or {}
        if msg_id is None:
            continue  # notification
        try:
            if method == "initialize":
                _respond(
                    msg_id,
                    {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "repo_intel", "version": "1.0.0"},
                    },
                )
            elif method == "tools/list":
                _respond(msg_id, {"tools": TOOLS})
            elif method == "tools/call":
                name = str(params.get("name", ""))
                args = params.get("arguments") or {}
                if name == "project_outline":
                    out = _handle_project_outline(args)
                elif name == "search_symbols":
                    out = _handle_search_symbols(args)
                else:
                    _respond(msg_id, error={"code": -32601, "message": f"Unknown tool: {name}"})
                    continue
                _respond(msg_id, {"content": [{"type": "text", "text": out}]})
            else:
                _respond(msg_id, error={"code": -32601, "message": f"Unknown method: {method}"})
        except Exception as exc:
            _respond(msg_id, error={"code": -32000, "message": f"{type(exc).__name__}: {exc}"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
