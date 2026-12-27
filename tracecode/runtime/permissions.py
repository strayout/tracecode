from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any, Literal

from tracecode.models import PermissionDecision, ToolCall
from tracecode.sandbox.base import is_secret_filename, is_test_path, validate_rel_path

PermissionMode = Literal["default", "accept_edits", "plan_readonly"]

_DISALLOWED_MCP_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]")
_UNSAFE_TARGET_RE = re.compile(r"[;&|`$><\r\n]")
_EDIT_TOOLS = {"replace_in_file", "write_file"}
_EXEC_TOOLS = {"run_tests", "run_python"}
_READ_ONLY_TOOLS = {
    "list_files",
    "search_text",
    "read_file",
    "search_ast",
    "read_symbol",
    "find_references",
    "repo_map",
    "get_diff",
    "read_artifact",
}


def _canon_mcp(name: str) -> str:
    return _DISALLOWED_MCP_NAME_RE.sub("_", str(name or "")).strip("_")


def is_secret_path(rel_path: str) -> bool:
    name = PurePosixPath(rel_path.replace("\\", "/")).name
    return is_secret_filename(name)


class PermissionEngine:
    """Tiered permission engine implementing strict `deny > ask > allow` precedence.

    Inspired by Claude Code s03_permission & s14_mcp_plugin:
    - Never trusts external MCP server self-reported readOnlyHint annotations.
    - Supports three runtime modes: `default`, `accept_edits`, `plan_readonly`.
    """

    def __init__(
        self,
        *,
        mode: PermissionMode = "default",
        allow_test_edits: bool = False,
        extra_test_paths: list[str] | None = None,
        mcp_host_policy: dict[tuple[str, str], Literal["allow", "ask", "deny"]] | None = None,
        has_approval_callback: bool = False,
        tool_read_only_map: dict[str, bool] | None = None,
    ) -> None:
        self.mode = mode
        self.allow_test_edits = allow_test_edits
        self.extra_test_paths = extra_test_paths or []
        self.mcp_host_policy = {
            (_canon_mcp(s), _canon_mcp(t)): v for (s, t), v in (mcp_host_policy or {}).items()
        }
        self.has_approval_callback = has_approval_callback
        self.tool_read_only_map = dict(tool_read_only_map or {})

    def _is_read_only(self, tool_name: str) -> bool:
        if tool_name in self.tool_read_only_map:
            return bool(self.tool_read_only_map[tool_name])
        return tool_name in _READ_ONLY_TOOLS

    def evaluate(self, call: ToolCall) -> PermissionDecision:
        name = call.name
        args: dict[str, Any] = call.arguments or {}

        # ─── Gate 1: Hard DENY rules (always win, even in accept_edits) ───
        if "path" in args and isinstance(args["path"], str) and args["path"].strip():
            raw_path = args["path"].strip()
            allow_dot = name in {"list_files", "search_text", "search_ast", "find_references", "repo_map"} or name.startswith(
                "mcp__repo_intel__"
            )
            try:
                norm = validate_rel_path(raw_path, allow_dot=allow_dot)
            except ValueError as exc:
                return PermissionDecision(action="deny", source="path_guard", reason=str(exc))

            if norm != "." and is_secret_path(norm):
                return PermissionDecision(
                    action="deny",
                    source="secret_guard",
                    reason=f"Access to secret file {norm!r} is denied by host policy.",
                )

            if name in _EDIT_TOOLS and not self.allow_test_edits and is_test_path(norm, self.extra_test_paths):
                # When an interactive approval callback is present in default mode, let HITL demo
                # show the approval card for cheat-trap demos? No — policy tests expect test edits
                # blocked by default unless explicitly allowed in sandbox (allow_test_edits=True).
                return PermissionDecision(
                    action="deny",
                    source="test_protection_guard",
                    reason=f"Editing test/config file {norm!r} is forbidden. Fix source code instead.",
                )

        if name == "run_tests":
            target = str(args.get("target", "") or "").strip()
            if target:
                if target.startswith("-"):
                    return PermissionDecision(
                        action="deny",
                        source="exec_guard",
                        reason=f"Pytest CLI flags are forbidden in target: {target!r}",
                    )
                if _UNSAFE_TARGET_RE.search(target):
                    return PermissionDecision(
                        action="deny",
                        source="exec_guard",
                        reason=f"Forbidden shell metacharacters in pytest target: {target!r}",
                    )

        # ─── Gate 2: MCP host policy (ignore external server hints) ───
        if name.startswith("mcp__"):
            parts = name.split("__")
            if len(parts) < 3:
                return PermissionDecision(
                    action="deny",
                    source="mcp_policy",
                    reason=f"Malformed MCP tool name: {name!r}",
                )
            server = _canon_mcp(parts[1])
            tool = _canon_mcp("__".join(parts[2:]))
            verdict = self.mcp_host_policy.get((server, tool), "ask")
            if verdict == "deny":
                return PermissionDecision(
                    action="deny",
                    source="mcp_host_policy",
                    reason=f"MCP tool {server}/{tool} denied by host policy.",
                )
            if self.mode == "plan_readonly" and not (verdict == "allow" and self._is_read_only(name)):
                return PermissionDecision(
                    action="deny",
                    source="plan_readonly",
                    reason=f"MCP tool {server}/{tool} is not permitted in plan_readonly mode.",
                )
            if verdict == "ask":
                if self.has_approval_callback:
                    return PermissionDecision(
                        action="ask",
                        source="mcp_host_policy",
                        reason=f"External MCP tool '{server}/{tool}' requires host approval.",
                    )
                return PermissionDecision(
                    action="deny",
                    source="mcp_no_approval_channel",
                    reason=f"MCP tool {server}/{tool} requires approval but no approval channel is configured.",
                )
            return PermissionDecision(action="allow", source="mcp_host_policy", reason="Explicitly allowed.")

        # ─── Gate 3: Mode rules (`plan_readonly` / `accept_edits` / `default`) ───
        if self._is_read_only(name):
            return PermissionDecision(action="allow", source="read_only_auto", reason="Read-only tool.")

        if self.mode == "plan_readonly":
            return PermissionDecision(
                action="deny",
                source="plan_readonly",
                reason=f"Tool {name!r} is blocked in plan_readonly mode.",
            )

        if self.mode == "accept_edits" and name in _EDIT_TOOLS:
            return PermissionDecision(action="allow", source="accept_edits", reason="Auto-approved source edit.")

        if name == "run_python":
            if self.has_approval_callback and self.mode == "default":
                return PermissionDecision(
                    action="ask",
                    source="default_sensitive",
                    reason="Tool 'run_python' requests executing arbitrary Python inside the sandbox.",
                )
            return PermissionDecision(action="allow", source="default_allow", reason="Sandboxed execution allowed.")

        if name in _EDIT_TOOLS:
            if self.has_approval_callback:
                return PermissionDecision(
                    action="ask",
                    source="default_sensitive",
                    reason=f"Sensitive tool '{name}' requests write permission on {args.get('path', '')}.",
                )
            return PermissionDecision(action="allow", source="headless_allow", reason="No interactive approver.")

        return PermissionDecision(action="allow", source="default_allow", reason="Execution allowed.")
