from __future__ import annotations

import re
import shlex
from typing import Any

from tracecode.sandbox.base import SandboxBackend, validate_rel_path
from tracecode.tools.registry import ToolDef

_UNSAFE_TARGET_RE = re.compile(r"[;&|`$><\r\n]")


def make_execution_tools(sandbox: SandboxBackend, default_timeout_sec: int = 20) -> list[ToolDef]:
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

    def get_diff_handler(_args: dict[str, Any]) -> str:
        diff = sandbox.git_diff()
        return diff if diff.strip() else "(working tree clean — no edits yet)"

    return [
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
        ToolDef(
            name="get_diff",
            description="Return the current git diff of all changes in the sandbox workspace.",
            parameters={"type": "object", "properties": {}},
            handler=get_diff_handler,
            read_only=True,
            concurrency_safe=True,
        ),
    ]
