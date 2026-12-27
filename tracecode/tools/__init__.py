from __future__ import annotations

from typing import TYPE_CHECKING

from tracecode.sandbox.base import SandboxBackend
from tracecode.tools.ast_tools import make_ast_tools
from tracecode.tools.execution import make_execution_tools
from tracecode.tools.filesystem import ReadFileState, make_filesystem_tools
from tracecode.tools.registry import ToolDef, ToolRegistry

if TYPE_CHECKING:
    from tracecode.runtime.context import ContextCompactor


def build_tool_registry(
    sandbox: SandboxBackend,
    *,
    enable_ast: bool = False,
    enable_reference_tools: bool = True,
    allow_test_edits: bool = False,
    extra_test_paths: list[str] | None = None,
    cmd_timeout_sec: int = 20,
    read_file_state: ReadFileState | None = None,
    enforce_read_before_edit: bool = False,
    allow_fuzzy_edit_fallback: bool = True,
    compactor: ContextCompactor | None = None,
    run_id: str | None = None,
    offload_large_outputs: bool = True,
    extra_tools: list[ToolDef] | None = None,
    include_write_file: bool = True,
    max_output_chars: int = 6000,
    use_tool_output_limits: bool = True,
    enable_read_dedup: bool = False,
    include_run_python: bool = True,
) -> ToolRegistry:
    registry = ToolRegistry(
        max_output_chars=max_output_chars,
        compactor=compactor,
        run_id=run_id,
        offload_large_outputs=offload_large_outputs,
    )
    # Fixed registration order preserves provider prompt-cache prefixes.
    for t in make_filesystem_tools(
        sandbox,
        allow_test_edits=allow_test_edits,
        extra_test_paths=extra_test_paths,
        read_file_state=read_file_state,
        enforce_read_before_edit=enforce_read_before_edit,
        allow_fuzzy_edit_fallback=allow_fuzzy_edit_fallback,
        compactor=compactor,
        run_id=run_id,
        include_write_file=include_write_file,
        use_tool_output_limits=use_tool_output_limits,
        enable_read_dedup=enable_read_dedup,
    ):
        registry.register(t)
    if enable_ast:
        for t in make_ast_tools(sandbox, read_file_state=read_file_state):
            if not enable_reference_tools and t.name in {"repo_map", "find_references"}:
                continue
            registry.register(t)
    for t in make_execution_tools(
        sandbox, default_timeout_sec=cmd_timeout_sec, include_run_python=include_run_python
    ):
        registry.register(t)
    if extra_tools:
        for t in sorted(extra_tools, key=lambda x: x.name):
            registry.register(t)
    return registry


__all__ = ["ReadFileState", "ToolDef", "ToolRegistry", "build_tool_registry"]
