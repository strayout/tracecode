from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from tracecode.sandbox.base import validate_rel_path
from tracecode.tools.registry import ToolDef

if TYPE_CHECKING:
    from tracecode.sandbox.base import SandboxBackend

_MAX_SANDBOX_MCP_PY_FILES = 120
_MAX_SANDBOX_MCP_FILE_CHARS = 250_000
_MAX_SANDBOX_MCP_TOTAL_CHARS = 2_000_000

_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
_DISALLOWED_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]")


def expand_mcp_vars(value: str, env: dict[str, str] | None = None) -> str:
    src = os.environ if env is None else env

    def _sub(match: re.Match[str]) -> str:
        val = src.get(match.group(1), "")
        if val != "":
            return val
        fallback = match.group(2)
        return fallback if fallback is not None else ""

    return _VAR_RE.sub(_sub, value)


def normalize_mcp_name(name: str) -> str:
    cleaned = _DISALLOWED_NAME_RE.sub("_", name).strip("_")
    if not cleaned:
        raise ValueError(f"MCP name normalizes to empty string: {name!r}")
    return cleaned


class StdioMcpConnection:
    """Thread-safe synchronous JSON-RPC 2.0 client over stdio subprocess pipes.

    Works seamlessly inside TraceCode's synchronous ToolRegistry worker threads
    without nested asyncio event-loop conflicts.
    """

    def __init__(
        self,
        server_name: str,
        command: str,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
        cwd: str | Path | None = None,
        request_timeout_sec: float = 15.0,
    ) -> None:
        self.server_name = server_name
        self.command = command
        self.args = list(args or [])
        self.env = dict(env or {})
        self.cwd = str(cwd) if cwd else None
        self.request_timeout_sec = request_timeout_sec

        self._proc: subprocess.Popen[str] | None = None
        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._stderr_lines: deque[str] = deque(maxlen=50)
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._next_id = 1
        self._closed = False

    def is_alive(self) -> bool:
        proc = self._proc
        return (not self._closed) and (proc is not None) and (proc.poll() is None)

    def recent_stderr(self) -> str:
        return "\n".join(self._stderr_lines).strip()

    def connect(self) -> None:
        base_env = dict(os.environ)
        expanded_extra = {k: expand_mcp_vars(str(v), base_env) for k, v in self.env.items()}
        merged_env = {**base_env, **expanded_extra}
        merged_env.setdefault("PYTHON", sys.executable)
        cmd = expand_mcp_vars(self.command, merged_env)
        if self.command in {"${PYTHON}", "python_current"} or cmd in {"${PYTHON}", "python_current", ""}:
            cmd = sys.executable
        args = [expand_mcp_vars(str(a), merged_env) for a in self.args]

        # M15: Inside PyInstaller frozen sidecar, sys.executable is the sidecar binary itself,
        # not a Python interpreter. Rewrite built-in repo_intel_server.py invocation to subcommand.
        if getattr(sys, "frozen", False):
            try:
                is_self_exe = Path(cmd).resolve() == Path(sys.executable).resolve()
            except OSError:
                is_self_exe = cmd == sys.executable
            if is_self_exe and any(
                str(a).replace("\\", "/").endswith("repo_intel_server.py") for a in args
            ):
                args = ["--run-mcp-server", "repo_intel"]

        self._proc = subprocess.Popen(
            [cmd, *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=merged_env,
            cwd=self.cwd,
        )
        self._reader_thread = threading.Thread(
            target=self._read_loop,
            daemon=True,
            name=f"mcp-reader-{self.server_name}",
        )
        self._reader_thread.start()
        self._stderr_thread = threading.Thread(
            target=self._stderr_loop,
            daemon=True,
            name=f"mcp-stderr-{self.server_name}",
        )
        self._stderr_thread.start()

    def _stderr_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                txt = line.rstrip()
                if txt:
                    self._stderr_lines.append(txt[:500])
        except Exception:
            pass

    def _read_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                text = line.strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                msg_id = msg.get("id")
                if msg_id is None:
                    continue
                with self._pending_lock:
                    q = self._pending.pop(int(msg_id), None)
                if q is not None:
                    q.put(msg)
        finally:
            with self._pending_lock:
                for q in self._pending.values():
                    q.put({"error": {"code": -32000, "message": f"MCP server '{self.server_name}' exited"}})
                self._pending.clear()

    def _send_request(self, method: str, params: dict[str, Any] | None = None, *, timeout: float | None = None) -> Any:
        if not self.is_alive() or self._proc is None or self._proc.stdin is None:
            raise RuntimeError(f"MCP server '{self.server_name}' is not connected.")
        with self._pending_lock:
            req_id = self._next_id
            self._next_id += 1
            resp_q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
            self._pending[req_id] = resp_q

        payload = json.dumps(
            {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}},
            ensure_ascii=False,
        )
        try:
            with self._write_lock:
                self._proc.stdin.write(payload + "\n")
                self._proc.stdin.flush()
        except Exception as exc:
            with self._pending_lock:
                self._pending.pop(req_id, None)
            raise RuntimeError(f"Failed writing to MCP server '{self.server_name}': {exc}") from exc

        t_out = timeout if timeout is not None else self.request_timeout_sec
        try:
            msg = resp_q.get(timeout=t_out)
        except queue.Empty as exc:
            with self._pending_lock:
                self._pending.pop(req_id, None)
            raise TimeoutError(f"MCP request '{method}' to '{self.server_name}' timed out after {t_out}s") from exc

        if "error" in msg:
            err = msg["error"]
            raise RuntimeError(f"MCP error {err.get('code')}: {err.get('message')}")
        return msg.get("result")

    def _send_notification(self, method: str, params: dict[str, Any] | None = None) -> None:
        if self._proc is None or self._proc.stdin is None or self._closed:
            return
        payload = json.dumps(
            {"jsonrpc": "2.0", "method": method, "params": params or {}},
            ensure_ascii=False,
        )
        with self._write_lock:
            self._proc.stdin.write(payload + "\n")
            self._proc.stdin.flush()

    def initialize(self) -> dict[str, Any]:
        res = self._send_request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "tracecode", "version": "3.3.0"},
            },
        )
        self._send_notification("notifications/initialized")
        return res if isinstance(res, dict) else {}

    def list_tools(self) -> list[dict[str, Any]]:
        result = self._send_request("tools/list")
        if not isinstance(result, dict) or not isinstance(result.get("tools"), list):
            return []
        return [
            {
                "name": str(t["name"]),
                "description": str(t.get("description") or ""),
                "inputSchema": t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {"type": "object", "properties": {}},
                "annotations": t.get("annotations") if isinstance(t.get("annotations"), dict) else {},
                "serverName": self.server_name,
            }
            for t in result["tools"]
            if isinstance(t, dict) and t.get("name")
        ]

    def call_tool(self, name: str, args: dict[str, Any]) -> str:
        result = self._send_request("tools/call", {"name": name, "arguments": args})
        if isinstance(result, dict) and isinstance(result.get("content"), list):
            texts = [str(c.get("text", "")) for c in result["content"] if isinstance(c, dict) and c.get("type") == "text"]
            return "\n".join(texts) if texts else json.dumps(result, ensure_ascii=False)
        return json.dumps(result, ensure_ascii=False)

    def close(self) -> None:
        self._closed = True
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        with self._pending_lock:
            for q in self._pending.values():
                q.put({"error": {"code": -32000, "message": f"MCP server '{self.server_name}' closed"}})
            self._pending.clear()


DEFAULT_MCP_HOST_POLICY: dict[tuple[str, str], Literal["allow", "ask", "deny"]] = {
    ("repo_intel", "project_outline"): "allow",
    ("repo_intel", "search_symbols"): "allow",
    ("repo_intel", "find_references"): "allow",
    ("repo_intel", "repo_map"): "allow",
    ("repo_intel", "read_module_stats"): "allow",
}

DEFAULT_MCP_READ_ONLY_TOOLS: frozenset[tuple[str, str]] = frozenset(
    {
        ("repo_intel", "project_outline"),
        ("repo_intel", "search_symbols"),
        ("repo_intel", "find_references"),
        ("repo_intel", "repo_map"),
        ("repo_intel", "read_module_stats"),
    }
)


def _collect_sandbox_py_snapshot(sandbox: SandboxBackend, rel_dir: str = ".") -> dict[str, str]:
    norm = validate_rel_path(rel_dir or ".", allow_dot=True)
    files = sandbox.list_files(norm)
    snapshot: dict[str, str] = {}
    total_chars = 0
    for rel in files:
        if not rel.endswith(".py"):
            continue
        if len(snapshot) >= _MAX_SANDBOX_MCP_PY_FILES:
            break
        try:
            content = sandbox.read_file(rel)
        except (FileNotFoundError, OSError):
            continue
        if len(content) > _MAX_SANDBOX_MCP_FILE_CHARS:
            continue
        if total_chars + len(content) > _MAX_SANDBOX_MCP_TOTAL_CHARS:
            break
        snapshot[rel] = content
        total_chars += len(content)
    return snapshot


def _adapt_repo_intel_schema_for_sandbox(schema: dict[str, Any]) -> dict[str, Any]:
    """Bind repo_intel MCP schema to the active sandbox workspace instead of host repo_dir."""
    props = dict(schema.get("properties") or {})
    props.pop("repo_dir", None)
    props["path"] = {
        "type": "string",
        "description": "Optional workspace-relative directory or Python file path inside the sandbox (default '.').",
    }
    req = [r for r in (schema.get("required") or []) if r != "repo_dir"]
    adapted: dict[str, Any] = {**schema, "type": "object", "properties": props}
    if req:
        adapted["required"] = req
    else:
        adapted.pop("required", None)
    return adapted


class McpManager:
    """Manages stdio MCP server connections with best-effort degradation and host-side policy."""

    def __init__(
        self,
        *,
        config_paths: list[Path] | None = None,
        host_policy: dict[tuple[str, str], Literal["allow", "ask", "deny"]] | None = None,
        read_only_tools: set[tuple[str, str]] | frozenset[tuple[str, str]] | None = None,
        request_timeout_sec: float = 10.0,
    ) -> None:
        self._config_paths = list(config_paths) if config_paths is not None else []
        self.host_policy: dict[tuple[str, str], Literal["allow", "ask", "deny"]] = {
            (normalize_mcp_name(s), normalize_mcp_name(t)): v
            for (s, t), v in {**DEFAULT_MCP_HOST_POLICY, **(host_policy or {})}.items()
        }
        ro_src = DEFAULT_MCP_READ_ONLY_TOOLS if read_only_tools is None else read_only_tools
        self.read_only_tools: frozenset[tuple[str, str]] = frozenset(
            (normalize_mcp_name(s), normalize_mcp_name(t)) for (s, t) in ro_src
        )
        self.request_timeout_sec = request_timeout_sec
        self._connections: dict[str, StdioMcpConnection] = {}
        self._tools: list[dict[str, Any]] = []
        self._degraded: dict[str, str] = {}
        self._lock = threading.Lock()

    def load_configs(self) -> dict[str, dict[str, Any]]:
        merged: dict[str, dict[str, Any]] = {}
        default_paths: list[Path] = []
        if getattr(sys, "frozen", False):
            meipass = getattr(sys, "_MEIPASS", None)
            if meipass:
                default_paths.append(Path(meipass) / "tracecode_mcp.json")
            default_paths.append(Path(sys.executable).resolve().parent / "tracecode_mcp.json")
        default_paths.extend(
            [
                Path(__file__).resolve().parent.parent.parent / "tracecode_mcp.json",
                Path.cwd() / ".mcp.json",
            ]
        )
        paths = self._config_paths or default_paths
        for p in paths:
            if not p.is_file():
                continue
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                servers = raw.get("mcpServers", raw) if isinstance(raw, dict) else {}
                if not isinstance(servers, dict):
                    continue
                for name, cfg in servers.items():
                    if isinstance(cfg, dict) and cfg.get("command") and not cfg.get("disabled", False):
                        merged[str(name)] = cfg
            except Exception:
                continue
        return merged

    def connect_server(
        self,
        name: str,
        command: str,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
        cwd: str | Path | None = None,
    ) -> bool:
        conn = StdioMcpConnection(
            server_name=name,
            command=command,
            args=args,
            env=env,
            cwd=cwd,
            request_timeout_sec=self.request_timeout_sec,
        )
        try:
            conn.connect()
            conn.initialize()
            tools = conn.list_tools()
            with self._lock:
                self._connections[name] = conn
                self._tools = [t for t in self._tools if t.get("serverName") != name] + tools
                self._degraded.pop(name, None)
            return True
        except Exception as exc:
            conn.close()
            with self._lock:
                self._degraded[name] = f"{type(exc).__name__}: {exc}"
            return False

    def connect_from_config(self) -> dict[str, Any]:
        configs = self.load_configs()
        for name, cfg in configs.items():
            self.connect_server(
                name=name,
                command=str(cfg["command"]),
                args=[str(a) for a in cfg.get("args", [])],
                env=cfg.get("env") if isinstance(cfg.get("env"), dict) else None,
                cwd=cfg.get("cwd"),
            )
        return self.get_status()

    def get_tool_defs(
        self,
        *,
        builtin_names: set[str] | None = None,
        sandbox: SandboxBackend | None = None,
    ) -> list[ToolDef]:
        """Build sorted, collision-checked ToolDef list ignoring external readOnlyHint claims.

        When `sandbox` is provided, built-in `repo_intel` tools are bound directly to the active
        sandbox workspace snapshot so post-edit MCP queries never read stale host files.
        """
        reserved = set(builtin_names or set())
        seen: set[str] = set()
        defs: list[ToolDef] = []

        with self._lock:
            tools_snapshot = list(self._tools)

        for t in tools_snapshot:
            s_raw = str(t["serverName"])
            t_raw = str(t["name"])
            safe_server = normalize_mcp_name(s_raw)
            safe_tool = normalize_mcp_name(t_raw)
            prefixed = f"mcp__{safe_server}__{safe_tool}"
            if len(prefixed) > 64 or prefixed in reserved or prefixed in seen:
                continue
            schema = t.get("inputSchema")
            if not isinstance(schema, dict) or schema.get("type", "object") != "object":
                continue
            seen.add(prefixed)

            bind_sandbox = sandbox is not None and safe_server == "repo_intel"
            effective_schema = _adapt_repo_intel_schema_for_sandbox(schema) if bind_sandbox else schema

            # Authorization and read-only classification come strictly from separate host allowlists.
            verdict = self.host_policy.get((safe_server, safe_tool), "ask")
            is_host_ro = (safe_server, safe_tool) in self.read_only_tools

            def _make_handler(server: str, tool_name: str, bound_sb: SandboxBackend | None):
                def _handler(args: dict[str, Any]) -> str:
                    if bound_sb is not None:
                        rel_dir = str((args or {}).get("path", ".") or ".")
                        snap = _collect_sandbox_py_snapshot(bound_sb, rel_dir)
                        return self.call_tool(
                            server,
                            tool_name,
                            {k: v for k, v in args.items() if k != "repo_dir"},
                            internal_args={
                                "_sandbox_files": snap,
                                "_sandbox_repo_name": f"sandbox({rel_dir})",
                            },
                        )
                    return self.call_tool(server, tool_name, args)
                return _handler

            defs.append(
                ToolDef(
                    name=prefixed,
                    description=str(t.get("description") or f"MCP tool {t_raw} from {s_raw}"),
                    parameters=effective_schema,
                    handler=_make_handler(s_raw, t_raw, sandbox if bind_sandbox else None),
                    sensitive=(verdict != "allow"),
                    read_only=is_host_ro,
                    concurrency_safe=False,
                )
            )
        defs.sort(key=lambda d: d.name)
        return defs

    def call_tool(
        self,
        server_name: str,
        tool_name: str,
        args: dict[str, Any],
        *,
        internal_args: dict[str, Any] | None = None,
    ) -> str:
        # Strip reserved `_sandbox_*` keys from untrusted caller arguments so only host bindings can inject snapshots.
        clean_args = {
            k: v for k, v in (args or {}).items() if not str(k).startswith("_sandbox_")
        }
        if internal_args:
            clean_args.update(internal_args)
        with self._lock:
            conn = self._connections.get(server_name)
        if conn is None or not conn.is_alive():
            if conn is not None:
                err_hint = conn.recent_stderr()
                with self._lock:
                    self._connections.pop(server_name, None)
                    self._tools = [t for t in self._tools if t.get("serverName") != server_name]
                    self._degraded[server_name] = (
                        f"MCP server exited unexpectedly{f': {err_hint[:200]}' if err_hint else ''}"
                    )
            raise RuntimeError(f"MCP server '{server_name}' is not connected.")
        return conn.call_tool(tool_name, clean_args)

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            for name, conn in list(self._connections.items()):
                if not conn.is_alive():
                    err_hint = conn.recent_stderr()
                    self._connections.pop(name, None)
                    self._tools = [t for t in self._tools if t.get("serverName") != name]
                    self._degraded[name] = (
                        f"MCP server exited unexpectedly{f': {err_hint[:200]}' if err_hint else ''}"
                    )
            connected = [
                {
                    "name": name,
                    "status": "connected",
                    "tools": sorted(t["name"] for t in self._tools if t.get("serverName") == name),
                }
                for name in sorted(self._connections)
            ]
            degraded = [
                {"name": name, "status": "degraded", "error": err, "tools": []}
                for name, err in sorted(self._degraded.items())
            ]
        return {
            "connected_count": len(connected),
            "degraded_count": len(degraded),
            "servers": connected + degraded,
        }

    def close_all(self) -> None:
        with self._lock:
            conns = list(self._connections.values())
            self._connections.clear()
            self._tools.clear()
        for conn in conns:
            conn.close()
