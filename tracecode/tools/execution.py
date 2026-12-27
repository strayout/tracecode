from __future__ import annotations

import base64
import re
import shlex
from typing import Any

from tracecode.sandbox.base import SandboxBackend, validate_rel_path
from tracecode.tools.registry import ToolDef

_UNSAFE_TARGET_RE = re.compile(r"[;&|`$><\r\n]")
_MAX_RUN_PYTHON_CHARS = 8000


def make_execution_tools(
    sandbox: SandboxBackend,
    default_timeout_sec: int = 20,
    *,
    include_run_python: bool = True,
) -> list[ToolDef]:
    def run_tests_handler(args: dict[str, Any]) -> str:
        target = str(args.get("target", "") or "").strip()
        if target:
            if target.startswith("-"):
                raise ValueError(f"Pytest CLI flags are forbidden in target: {target!r}")
            if _UNSAFE_TARGET_RE.search(target):
                raise ValueError(f"Forbidden shell metacharacters in pytest target: {target!r}")
            path_part = target.split("::", 1)[0]
            validate_rel_path(path_part, allow_dot=True)
        res = sandbox.exec_pytest(target, timeout_sec=default_timeout_sec)
        status = "TIMEOUT" if res.timed_out else f"EXIT={res.exit_code}"
        parts = [f"[{status} | {res.duration_ms}ms | isolation={sandbox.isolation_mode}]"]
        if res.stdout.strip():
            parts.append(res.stdout.strip())
        if res.stderr.strip():
            parts.append(f"[stderr]\n{res.stderr.strip()}")
        return "\n".join(parts)

    def run_python_handler(args: dict[str, Any]) -> str:
        code = str(args.get("code", "") or "")
        if not code.strip():
            raise ValueError("'code' must be non-empty.")
        if len(code) > _MAX_RUN_PYTHON_CHARS:
            raise ValueError(f"'code' exceeds {_MAX_RUN_PYTHON_CHARS} character limit.")
        b64 = base64.b64encode(code.encode("utf-8")).decode("ascii")
        cmd = (
            f"python -c \"import base64; "
            f"exec(base64.b64decode('{b64}').decode('utf-8'), {{'__name__': '__main__'}})\""
        )
        res = sandbox.exec_cmd(cmd, timeout_sec=default_timeout_sec)
        status = "TIMEOUT" if res.timed_out else f"EXIT={res.exit_code}"
        parts = [f"[{status} | {res.duration_ms}ms | isolation={sandbox.isolation_mode}]"]
        if res.stdout.strip():
            parts.append(res.stdout.strip())
        if res.stderr.strip():
            parts.append(f"[stderr]\n{res.stderr.strip()}")
        return "\n".join(parts)

    def get_diff_handler(_args: dict[str, Any]) -> str:
        diff = sandbox.git_diff()
        return diff if diff.strip() else "(working tree clean — no edits yet)"

    tools = [
        ToolDef(
            name="run_tests",
            description="Run pytest inside the isolated sandbox container and return output.",
            parameters={
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": "Optional relative test file or node id (e.g., tests/test_app.py::test_case).",
                    }
                },
            },
            handler=run_tests_handler,
        ),
    ]
    # A temporary checkout is a file copy, not a process isolation boundary.
    # Even automatic/headless sessions must never run model snippets on the host.
    if include_run_python and sandbox.isolation_mode in {"docker_wsl", "docker_local"}:
        tools.append(
            ToolDef(
                name="run_python",
                description=(
                    "Execute a short Python reproduction or verification script inside the isolated sandbox "
                    "container (base64-encoded, read-only rootfs, no network). Use this to reproduce missing "
                    "edge cases before/after editing when visible tests do not cover the reported issue."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "code": {
                            "type": "string",
                            "description": "Self-contained Python snippet to execute in /workspace (max 8000 chars).",
                        }
                    },
                    "required": ["code"],
                },
                handler=run_python_handler,
                sensitive=True,
                read_only=False,
                concurrency_safe=False,
                output_limit=4000,
            )
        )
    tools.append(
        ToolDef(
            name="get_diff",
            description="Return the current git diff of all changes in the sandbox workspace.",
            parameters={"type": "object", "properties": {}},
            handler=get_diff_handler,
            read_only=True,
            concurrency_safe=True,
        )
    )
    return tools
