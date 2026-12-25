from tracecode.sandbox.base import SandboxBackend
from tracecode.tools.ast_tools import make_ast_tools
from tracecode.tools.execution import make_execution_tools
from tracecode.tools.filesystem import make_filesystem_tools
from tracecode.tools.registry import ToolDef, ToolRegistry


def build_tool_registry(
    sandbox: SandboxBackend,
    *,
    enable_ast: bool = False,
    allow_test_edits: bool = False,
    extra_test_paths: list[str] | None = None,
    cmd_timeout_sec: int = 20,
) -> ToolRegistry:
    registry = ToolRegistry()
    for t in make_filesystem_tools(
        sandbox,
        allow_test_edits=allow_test_edits,
        extra_test_paths=extra_test_paths,
    ):
        registry.register(t)
    if enable_ast:
        for t in make_ast_tools(sandbox):
            registry.register(t)
    for t in make_execution_tools(sandbox, default_timeout_sec=cmd_timeout_sec):
        registry.register(t)
    return registry


__all__ = ["ToolDef", "ToolRegistry", "build_tool_registry"]
