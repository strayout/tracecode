from __future__ import annotations

import ast
from typing import Any

from tracecode.sandbox.base import SandboxBackend, validate_rel_path
from tracecode.tools.registry import ToolDef


def _format_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    prefix = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
    try:
        args_str = ast.unparse(node.args)
    except Exception:
        args_str = "..."
    ret = ""
    if node.returns is not None:
        try:
            ret = f" -> {ast.unparse(node.returns)}"
        except Exception:
            ret = ""
    return f"{prefix}{node.name}({args_str}){ret}"


def _extract_symbols(source: str, rel_path: str, symbol_filter: str) -> list[str]:
    tree = ast.parse(source, filename=rel_path)
    flt = symbol_filter.strip().lower()
    hits: list[str] = []

    def matches(name: str, qualified: str) -> bool:
        return (not flt) or (flt in name.lower()) or (flt in qualified.lower())

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            end_line = getattr(node, "end_lineno", node.lineno)
            decs = [f"@{ast.unparse(d)}" for d in node.decorator_list] if node.decorator_list else []
            dec_part = f" [{' '.join(decs)}]" if decs else ""
            if matches(node.name, node.name):
                hits.append(f"{rel_path}:{node.lineno}-{end_line}: class {node.name}{dec_part}")
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    qname = f"{node.name}.{sub.name}"
                    if matches(sub.name, qname):
                        sub_end = getattr(sub, "end_lineno", sub.lineno)
                        sig = _format_signature(sub)
                        hits.append(f"{rel_path}:{sub.lineno}-{sub_end}:   {node.name}.{sig}")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if matches(node.name, node.name):
                end_line = getattr(node, "end_lineno", node.lineno)
                hits.append(f"{rel_path}:{node.lineno}-{end_line}: {_format_signature(node)}")
    return hits


def make_ast_tools(sandbox: SandboxBackend) -> list[ToolDef]:
    def search_ast_handler(args: dict[str, Any]) -> str:
        symbol = str(args.get("symbol", "") or "")
        path = str(args.get("path", ".") or ".")
        norm = validate_rel_path(path, allow_dot=True)
        files = sandbox.list_files(norm)
        results: list[str] = []
        for rel in files:
            if not rel.endswith(".py"):
                continue
            try:
                source = sandbox.read_file(rel)
                results.extend(_extract_symbols(source, rel, symbol))
            except (SyntaxError, FileNotFoundError, OSError):
                continue
            if len(results) >= 80:
                results.append("... [symbol limit 80 reached; specify symbol or path]")
                break
        return "\n".join(results) if results else f"No Python AST symbols matched {symbol!r}."

    return [
        ToolDef(
            name="search_ast",
            description=(
                "Parse Python files via AST to locate classes, methods, functions, signatures, "
                "and exact start-end line numbers."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "symbol": {
                        "type": "string",
                        "description": "Optional substring to filter class/function/method names.",
                    },
                    "path": {
                        "type": "string",
                        "description": "Optional relative directory or file path (default '.').",
                    },
                },
            },
            handler=search_ast_handler,
            read_only=True,
            concurrency_safe=True,
        )
    ]
