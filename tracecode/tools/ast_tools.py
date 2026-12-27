from __future__ import annotations

import ast
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from tracecode.sandbox.base import SandboxBackend, is_test_path, validate_rel_path
from tracecode.tools.registry import ToolDef

if TYPE_CHECKING:
    from tracecode.tools.filesystem import ReadFileState

_MAX_SIG_CHARS = 100
_DEFAULT_SYMBOL_CAP = 40
_DEFAULT_REF_CAP = 50
_MAX_SYMBOL_LINES = 160
_SERIALIZATION_DUNDERS = frozenset(
    {"__reduce__", "__reduce_ex__", "__getstate__", "__setstate__", "__copy__", "__deepcopy__"}
)
_REF_KIND_PRIORITY = {
    "pickle_contract": 6,
    "inherit": 5,
    "decorator": 4,
    "import": 3,
    "call": 2,
    "attr": 1,
    "ref": 0,
}


def find_ast_references_in_sources(
    sources: Iterable[tuple[str, str]],
    symbol: str,
    *,
    cap: int = _DEFAULT_REF_CAP,
) -> tuple[list[str], bool]:
    """Find cross-file Python AST references (imports, inheritance, calls, attributes, serialization contracts).

    Ignores comments and string literals, tracks per-file import aliases, and tags references
    inside pickle/copy dunders as `pickle_contract` to expose serialization invariants.
    """
    raw_target = (symbol or "").strip()
    if not raw_target:
        raise ValueError("'symbol' must be a non-empty identifier or Class.member name.")

    if "." in raw_target:
        qualifier, target_name = raw_target.rsplit(".", 1)
        qualifier = qualifier.strip()
        target_name = target_name.strip()
    else:
        qualifier = ""
        target_name = raw_target

    if not target_name:
        raise ValueError(f"Invalid symbol query: {symbol!r}")

    results: list[str] = []
    capped = False

    for rel_path, source in sources:
        try:
            tree = ast.parse(source, filename=rel_path)
        except SyntaxError:
            continue

        lines = source.splitlines()
        aliases: set[str] = {target_name}
        # First pass: collect file-local import aliases for `target_name` (and `qualifier.target_name`).
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for al in node.names:
                    parts = al.name.split(".")
                    if target_name in parts:
                        if al.asname and parts[-1] == target_name:
                            aliases.add(al.asname)
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                for al in node.names:
                    if al.name == target_name:
                        if not qualifier or mod.endswith(qualifier):
                            aliases.add(al.asname or al.name)

        line_hits: dict[int, tuple[str, str]] = {}
        def_header_lines: set[int] = set()

        def record_hit(lineno: int, kind: str, scope: str) -> None:
            if lineno <= 0:
                return
            if scope.split(".")[-1] in _SERIALIZATION_DUNDERS and kind in {"call", "attr", "ref"}:
                kind = "pickle_contract"
            prev = line_hits.get(lineno)
            if prev is None or _REF_KIND_PRIORITY.get(kind, 0) > _REF_KIND_PRIORITY.get(prev[0], 0):
                line_hits[lineno] = (kind, scope)

        def expr_matches_qualifier(expr: ast.AST, cur_class: str) -> bool:
            if not qualifier:
                return True
            if isinstance(expr, ast.Name):
                if expr.id == qualifier:
                    return True
                if expr.id in {"self", "cls"}:
                    return cur_class == qualifier or not cur_class
                # Exclude explicit references on a different CamelCase class/module name; allow instance variables.
                if expr.id[:1].isupper() and expr.id != qualifier:
                    return False
                return True
            if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name):
                if expr.func.id == qualifier:
                    return True
                if expr.func.id in {"super", "type"} and cur_class == qualifier:
                    return True
                if expr.func.id[:1].isupper() and expr.func.id != qualifier:
                    return False
                return True
            if isinstance(expr, ast.Attribute) and expr.attr == "__class__" and cur_class == qualifier:
                return True
            return True

        def visit_expr(expr: ast.AST | None, scope: str, cur_class: str, *, default_kind: str = "ref") -> None:
            if expr is None:
                return
            if isinstance(expr, ast.Call):
                fn = expr.func
                if isinstance(fn, ast.Name) and fn.id in aliases and not qualifier:
                    record_hit(getattr(expr, "lineno", 0), "call", scope)
                elif isinstance(fn, ast.Attribute) and fn.attr == target_name and expr_matches_qualifier(fn.value, cur_class):
                    record_hit(getattr(expr, "lineno", 0), "call", scope)
                else:
                    visit_expr(fn, scope, cur_class, default_kind=default_kind)
                for a in expr.args:
                    visit_expr(a, scope, cur_class)
                for kw in expr.keywords:
                    visit_expr(kw.value, scope, cur_class)
                return

            if isinstance(expr, ast.Attribute):
                if expr.attr == target_name and expr_matches_qualifier(expr.value, cur_class):
                    record_hit(getattr(expr, "lineno", 0), "attr" if default_kind == "ref" else default_kind, scope)
                visit_expr(expr.value, scope, cur_class)
                return

            if isinstance(expr, ast.Name):
                if expr.id in aliases and not qualifier:
                    record_hit(getattr(expr, "lineno", 0), default_kind, scope)
                return

            for child in ast.iter_child_nodes(expr):
                visit_expr(child, scope, cur_class, default_kind=default_kind)

        def visit_stmt_list(stmts: list[ast.stmt], scope: str, cur_class: str) -> None:
            for st in stmts:
                visit_stmt(st, scope, cur_class)

        def visit_stmt(st: ast.stmt, scope: str, cur_class: str) -> None:
            if isinstance(st, ast.Import):
                for al in st.names:
                    parts = al.name.split(".")
                    if target_name in parts and (not qualifier or qualifier in parts):
                        record_hit(st.lineno, "import", scope)
                return

            if isinstance(st, ast.ImportFrom):
                mod = st.module or ""
                mod_parts = mod.split(".") if mod else []
                for al in st.names:
                    if al.name == target_name and (not qualifier or qualifier in mod_parts or mod == qualifier):
                        record_hit(st.lineno, "import", scope)
                    elif not qualifier and target_name in mod_parts:
                        record_hit(st.lineno, "import", scope)
                return

            if isinstance(st, ast.ClassDef):
                if st.name == target_name and not qualifier:
                    def_header_lines.add(st.lineno)
                for base in st.bases:
                    visit_expr(base, scope, cur_class, default_kind="inherit")
                for kw in st.keywords:
                    visit_expr(kw.value, scope, cur_class, default_kind="inherit")
                for dec in st.decorator_list:
                    visit_expr(dec, st.name, st.name, default_kind="decorator")
                next_scope = f"{scope}.{st.name}" if scope != "<module>" else st.name
                visit_stmt_list(st.body, next_scope, st.name)
                return

            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if st.name == target_name and (not qualifier or cur_class == qualifier):
                    def_header_lines.add(st.lineno)
                fn_scope = f"{scope}.{st.name}" if scope != "<module>" else st.name
                for dec in st.decorator_list:
                    visit_expr(dec, fn_scope, cur_class, default_kind="decorator")
                for arg in (
                    *st.args.posonlyargs,
                    *st.args.args,
                    *st.args.kwonlyargs,
                    *([st.args.vararg] if st.args.vararg else []),
                    *([st.args.kwarg] if st.args.kwarg else []),
                ):
                    visit_expr(arg.annotation, fn_scope, cur_class)
                for dflt in (*st.args.defaults, *(d for d in st.args.kw_defaults if d is not None)):
                    visit_expr(dflt, fn_scope, cur_class)
                visit_expr(st.returns, fn_scope, cur_class)
                visit_stmt_list(st.body, fn_scope, cur_class)
                return

            for child in ast.iter_child_nodes(st):
                if isinstance(child, ast.stmt):
                    visit_stmt(child, scope, cur_class)
                elif isinstance(child, ast.expr):
                    visit_expr(child, scope, cur_class)

        visit_stmt_list(tree.body, "<module>", "")

        for lineno in sorted(line_hits):
            kind, scope = line_hits[lineno]
            if lineno in def_header_lines and kind == "ref":
                continue
            snippet = lines[lineno - 1].strip() if 1 <= lineno <= len(lines) else ""
            snippet = _truncate_sig(snippet, 100)
            results.append(f"{rel_path}:{lineno} [{kind} in {scope}] {snippet}")
            if len(results) >= cap:
                capped = True
                break
        if capped:
            break

    return results, capped


def _truncate_sig(text: str, limit: int = _MAX_SIG_CHARS) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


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
    return _truncate_sig(f"{prefix}{node.name}({args_str}){ret}")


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
                hits.append(f"{rel_path}:{node.lineno}-{end_line}: class {node.name}{_truncate_sig(dec_part, 40)}")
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


def _find_symbol_node(
    tree: ast.Module, symbol_name: str
) -> tuple[ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef | None, list[str]]:
    target = symbol_name.strip()
    entries: list[tuple[str, str, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef]] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            entries.append((node.name, node.name, node))
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    entries.append((f"{node.name}.{sub.name}", sub.name, sub))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            entries.append((node.name, node.name, node))

    exact_q = [e for e in entries if e[0] == target]
    if len(exact_q) == 1:
        return exact_q[0][2], []
    exact_s = [e for e in entries if e[1] == target]
    if len(exact_s) == 1:
        return exact_s[0][2], []
    if len(exact_s) > 1:
        return None, [e[0] for e in exact_s[:10]]

    t_low = target.lower()
    ci = [e for e in entries if e[0].lower() == t_low or e[1].lower() == t_low]
    if len(ci) == 1:
        return ci[0][2], []
    partial = [e[0] for e in entries if t_low in e[0].lower()]
    return None, partial[:10]


def python_repo_map(sources: Iterable[tuple[str, str]], *, limit: int = 80) -> str:
    """Bounded syntactic dependencies, with no execution or import of project code."""
    trees: dict[str, tuple[str, ast.Module]] = {}
    skipped = 0
    for path, text in sources:
        if not path.endswith(".py") or is_test_path(path):
            continue
        if len(trees) >= limit:
            skipped += 1
            break
        module = path[:-3].replace("/", ".").removesuffix(".__init__")
        try:
            trees[module] = path, ast.parse(text)
        except (SyntaxError, ValueError, RecursionError):
            skipped += 1
    rows = []
    for module, (path, tree) in sorted(trees.items()):
        package = module.split(".")
        if not path.endswith("__init__.py"):
            package.pop()
        aliases: dict[str, str] = {}
        imports, calls = set(), set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for item in node.names:
                    imports.add(item.name)
                    name = item.name.partition(".")[0]
                    aliases[item.asname or name] = item.name if item.asname else name
            elif isinstance(node, ast.ImportFrom):
                prefix = package[:len(package) - node.level + 1] if node.level else []
                base = ".".join([*prefix, node.module] if node.module else prefix)
                for item in node.names:
                    target = f"{base}.{item.name}".strip(".")
                    aliases[item.asname or item.name] = target
                    imports.add(target if target in trees else base)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            parts = []
            while isinstance(fn, ast.Attribute):
                parts.append(fn.attr)
                fn = fn.value
            if isinstance(fn, ast.Name) and fn.id in aliases:
                name = ".".join([aliases[fn.id], *reversed(parts)])
                if name.rpartition(".")[0] in trees:
                    calls.add(f"{name}@{node.lineno}")
        deps = sorted(imports.intersection(trees) - {module})
        rows.append(f"{path} | imports: {', '.join(deps[:10]) or '-'} | calls: {', '.join(sorted(calls)[:10]) or '-'}")
    if skipped:
        rows.append("[partial map: file cap reached or invalid Python]")
    return "\n".join(rows) or "No Python sources."


def make_ast_tools(
    sandbox: SandboxBackend,
    *,
    read_file_state: ReadFileState | None = None,
) -> list[ToolDef]:
    def search_ast_handler(args: dict[str, Any]) -> str:
        symbol = str(args.get("symbol", "") or "")
        path = str(args.get("path", ".") or ".")
        include_tests = bool(args.get("include_tests", False))
        norm = validate_rel_path(path, allow_dot=True)
        files = sandbox.list_files(norm)
        results: list[str] = []
        capped = False
        for rel in files:
            if not rel.endswith(".py"):
                continue
            if norm == "." and not include_tests and is_test_path(rel):
                continue
            try:
                source = sandbox.read_file(rel)
                results.extend(_extract_symbols(source, rel, symbol))
            except (SyntaxError, FileNotFoundError, OSError):
                continue
            if len(results) >= _DEFAULT_SYMBOL_CAP:
                results = results[:_DEFAULT_SYMBOL_CAP]
                capped = True
                break
        if capped:
            results.append(
                f"... [symbol limit {_DEFAULT_SYMBOL_CAP} reached; specify symbol or path]"
            )
        return "\n".join(results) if results else f"No Python AST symbols matched {symbol!r}."

    def read_symbol_handler(args: dict[str, Any]) -> str:
        raw_path = str(args.get("path", "") or "").strip()
        symbol = str(args.get("symbol", "") or "").strip()
        if not raw_path or not symbol:
            raise ValueError("Both 'path' and 'symbol' are required.")
        norm = validate_rel_path(raw_path)
        source = sandbox.read_file(norm)
        tree = ast.parse(source, filename=norm)
        node, candidates = _find_symbol_node(tree, symbol)
        if node is None:
            if candidates:
                raise ValueError(
                    f"Symbol {symbol!r} not uniquely found in {norm}. Matches: {', '.join(candidates)}"
                )
            raise ValueError(f"Symbol {symbol!r} not found in {norm}.")

        if read_file_state is not None:
            read_file_state.record_read(norm, source)

        lines = source.splitlines()
        start = max(1, int(getattr(node, "lineno", 1)))
        if getattr(node, "decorator_list", None):
            dec_starts = [int(d.lineno) for d in node.decorator_list if hasattr(d, "lineno")]
            if dec_starts:
                start = min(start, min(dec_starts))
        end = min(len(lines), int(getattr(node, "end_lineno", start)))
        truncated_note = ""
        if end - start + 1 > _MAX_SYMBOL_LINES:
            full_end = end
            end = start + _MAX_SYMBOL_LINES - 1
            truncated_note = (
                f"\n... [truncated at {_MAX_SYMBOL_LINES} lines; symbol ends at line {full_end}. "
                f"Call read_file(path={norm!r}, start_line={end + 1}, end_line={full_end}) for the rest.]"
            )
        numbered = [f"{ln}: {lines[ln - 1]}" for ln in range(start, end + 1)]
        return f"[{norm}:{start}-{end} | symbol={symbol}]\n" + "\n".join(numbered) + truncated_note

    def find_references_handler(args: dict[str, Any]) -> str:
        symbol = str(args.get("symbol", "") or "").strip()
        if not symbol:
            raise ValueError("'symbol' is required.")
        path = str(args.get("path", ".") or ".")
        include_tests = bool(args.get("include_tests", False))
        norm = validate_rel_path(path, allow_dot=True)
        files = sandbox.list_files(norm)

        def _iter_sources():
            for rel in files:
                if not rel.endswith(".py"):
                    continue
                if norm == "." and not include_tests and is_test_path(rel):
                    continue
                try:
                    yield rel, sandbox.read_file(rel)
                except (FileNotFoundError, OSError):
                    continue

        hits, capped = find_ast_references_in_sources(_iter_sources(), symbol, cap=_DEFAULT_REF_CAP)
        if not hits:
            hint = "" if include_tests else " (tip: set include_tests=true to check test usage)"
            return f"No Python AST references found for {symbol!r} under {norm!r}{hint}."
        if capped:
            hits.append(f"... [reference limit {_DEFAULT_REF_CAP} reached; narrow with path]")
        return "\n".join(hits)

    def map_handler(args: dict[str, Any]) -> str:
        path = validate_rel_path(str(args.get("path") or "."), allow_dot=True)

        def sources():
            for rel in sandbox.list_files(path):
                if rel.endswith(".py") and not is_test_path(rel):
                    try:
                        yield rel, sandbox.read_file(rel)
                    except (OSError, UnicodeError):
                        continue
        return python_repo_map(sources())

    return [
        ToolDef(
            name="repo_map",
            description="Map Python modules and local import/call edges (syntactic, up to 80 files).",
            parameters={"type": "object", "properties": {"path": {"type": "string"}}},
            handler=map_handler, read_only=True, concurrency_safe=True, output_limit=5000,
        ),
        ToolDef(
            name="search_ast",
            description=(
                "Parse Python source files via AST to locate classes, methods, functions, compact signatures, "
                "and exact start-end line numbers. Skips tests/ by default when path='.'."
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
                    "include_tests": {
                        "type": "boolean",
                        "description": "Set true to include test files when searching path='.'.",
                    },
                },
            },
            handler=search_ast_handler,
            read_only=True,
            concurrency_safe=True,
        ),
        ToolDef(
            name="read_symbol",
            description=(
                "Read the exact numbered source code of a single Python class, function, or Class.method "
                "by AST without loading the entire file. Also marks the file as read so replace_in_file works immediately."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Workspace-relative Python file path.",
                    },
                    "symbol": {
                        "type": "string",
                        "description": "Exact symbol name (e.g. 'VersionRange.__reduce_ex__' or 'static_file').",
                    },
                },
                "required": ["path", "symbol"],
            },
            handler=read_symbol_handler,
            read_only=True,
            concurrency_safe=True,
            output_limit=6000,
        ),
        ToolDef(
            name="find_references",
            description=(
                "Find cross-file Python AST references (imports, calls, subclass inheritance, attribute usages, "
                "and pickle/copy contract references) for a symbol without comment or string false positives. "
                "Skips tests/ by default when path='.'."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "symbol": {
                        "type": "string",
                        "description": "Identifier or qualified Class.member name (e.g. 'intervals_overlap' or 'VersionRange._build').",
                    },
                    "path": {
                        "type": "string",
                        "description": "Optional relative directory or file path (default '.').",
                    },
                    "include_tests": {
                        "type": "boolean",
                        "description": "Set true to include test files when searching path='.'.",
                    },
                },
                "required": ["symbol"],
            },
            handler=find_references_handler,
            read_only=True,
            concurrency_safe=True,
            output_limit=6000,
        ),
    ]
