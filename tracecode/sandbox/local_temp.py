from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from tracecode.sandbox.base import (
    CommandResult,
    SandboxBackend,
    sanitize_run_id,
    validate_rel_path,
)

EXCLUDED_NAMES = {".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv"}


def _handle_remove_readonly(func, path, _exc) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _force_rmtree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, onexc=_handle_remove_readonly)


def _ignore_excluded(_directory: str, names: list[str]) -> set[str]:
    return {n for n in names if n in EXCLUDED_NAMES}


class LocalTempSandbox(SandboxBackend):
    """Explicit fallback sandbox using an isolated temp directory and subprocess timeout."""

    isolation_mode = "local_temp_fallback"

    def __init__(self, default_timeout_sec: int = 20) -> None:
        self.default_timeout_sec = default_timeout_sec
        self._ws_dir: Path | None = None

    @property
    def workspace_dir(self) -> Path:
        if not self._ws_dir:
            raise RuntimeError("Workspace not prepared yet. Call prepare_workspace() first.")
        return self._ws_dir

    def _safe_resolve(self, rel_path: str, *, allow_dot: bool = False) -> Path:
        norm = validate_rel_path(rel_path, allow_dot=allow_dot)
        ws = self.workspace_dir.resolve()
        candidate = (ws / norm).resolve() if norm != "." else ws
        if candidate != ws and not str(candidate).startswith(str(ws) + os.sep):
            raise ValueError(f"Path escape rejected: {rel_path!r}")
        return candidate

    def prepare_workspace(self, source_repo_dir: Path | str, run_id: str) -> None:
        src = Path(source_repo_dir).resolve()
        if not src.is_dir():
            raise FileNotFoundError(f"Source repo directory not found: {src}")
        safe_id = sanitize_run_id(run_id)
        ws = Path(tempfile.gettempdir()) / "tracecode_local_ws" / safe_id
        _force_rmtree(ws)
        ws.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, ws, ignore=_ignore_excluded, symlinks=False)
        subprocess.run(["git", "-C", str(ws), "init", "-q"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(ws), "config", "user.email", "tracecode@local"], check=True)
        subprocess.run(["git", "-C", str(ws), "config", "user.name", "TraceCode"], check=True)
        subprocess.run(["git", "-C", str(ws), "config", "core.quotepath", "false"], check=True)
        subprocess.run(["git", "-C", str(ws), "config", "core.autocrlf", "false"], check=True)
        subprocess.run(["git", "-C", str(ws), "add", "-A"], check=True, capture_output=True)
        subprocess.run(
            ["git", "-C", str(ws), "commit", "-q", "--allow-empty", "-m", "base"],
            check=True,
            capture_output=True,
        )
        self._ws_dir = ws

    def copy_dir_into_workspace(self, host_dir: Path | str, dest_rel_dir: str) -> None:
        src = Path(host_dir).resolve()
        dst = self._safe_resolve(dest_rel_dir)
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst, ignore=_ignore_excluded, symlinks=False)

    def exec_cmd(self, cmd: str, timeout_sec: int | None = None) -> CommandResult:
        t_sec = timeout_sec if timeout_sec is not None else self.default_timeout_sec
        t0 = time.monotonic()
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTEST_ADDOPTS"] = "-p no:cacheprovider"
        scripts_dir = str(Path(sys.executable).resolve().parent)
        env["PATH"] = scripts_dir + os.pathsep + env.get("PATH", "")
        try:
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=str(self.workspace_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=t_sec,
                env=env,
            )
            return CommandResult(
                exit_code=proc.returncode,
                stdout=proc.stdout,
                stderr=proc.stderr,
                timed_out=False,
                duration_ms=int((time.monotonic() - t0) * 1000),
            )
        except subprocess.TimeoutExpired as exc:
            return CommandResult(
                exit_code=-1,
                stdout=exc.stdout if isinstance(exc.stdout, str) else "",
                stderr=f"Command timed out after {t_sec}s.",
                timed_out=True,
                duration_ms=int((time.monotonic() - t0) * 1000),
            )

    def read_file(self, rel_path: str) -> str:
        target = self._safe_resolve(rel_path)
        if not target.is_file():
            raise FileNotFoundError(rel_path)
        return target.read_text(encoding="utf-8", errors="replace")

    def write_file(self, rel_path: str, content: str) -> None:
        target = self._safe_resolve(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def list_files(self, rel_dir: str = ".") -> list[str]:
        base = self._safe_resolve(rel_dir, allow_dot=True)
        ws = self.workspace_dir.resolve()
        out: list[str] = []
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in sorted(dirs) if d not in EXCLUDED_NAMES]
            for f in sorted(files):
                rel = (Path(root) / f).relative_to(ws).as_posix()
                out.append(rel)
        return sorted(out)

    def git_diff(self) -> str:
        ws = str(self.workspace_dir)
        env = dict(os.environ)
        env["GIT_PAGER"] = "cat"
        chunks: list[str] = []
        d = subprocess.run(
            ["git", "-C", ws, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        if d.stdout:
            chunks.append(d.stdout)
        u = subprocess.run(
            ["git", "-C", ws, "ls-files", "--others", "--exclude-standard", "-z"],
            capture_output=True,
            env=env,
        )
        for raw in u.stdout.split(b"\x00"):
            if not raw:
                continue
            rel = raw.decode("utf-8", errors="replace")
            if "__pycache__/" in rel or ".pytest_cache/" in rel or rel.endswith(".pyc"):
                continue
            nd = subprocess.run(
                [
                    "git",
                    "-C",
                    ws,
                    "diff",
                    "--no-color",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--no-index",
                    "--",
                    "/dev/null",
                    rel,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
            )
            if nd.stdout:
                chunks.append(nd.stdout)
        return "".join(chunks)

    def modified_files(self) -> list[str]:
        ws = str(self.workspace_dir)
        files: set[str] = set()
        d = subprocess.run(["git", "-C", ws, "diff", "--name-only", "-z", "HEAD"], capture_output=True)
        for raw in d.stdout.split(b"\x00"):
            if raw:
                files.add(raw.decode("utf-8", errors="replace"))
        u = subprocess.run(
            ["git", "-C", ws, "ls-files", "--others", "--exclude-standard", "-z"],
            capture_output=True,
        )
        for raw in u.stdout.split(b"\x00"):
            if not raw:
                continue
            rel = raw.decode("utf-8", errors="replace")
            if "__pycache__/" in rel or ".pytest_cache/" in rel or rel.endswith(".pyc"):
                continue
            files.add(rel)
        return sorted(files)

    def apply_patch(self, patch_diff: str) -> CommandResult:
        if not patch_diff.strip():
            return CommandResult(exit_code=0, stdout="", stderr="", duration_ms=0)
        ws = str(self.workspace_dir)
        t0 = time.monotonic()
        chk = subprocess.run(
            ["git", "-C", ws, "apply", "--whitespace=nowarn", "--check", "-"],
            input=patch_diff.encode("utf-8"),
            capture_output=True,
        )
        if chk.returncode != 0:
            return CommandResult(
                exit_code=chk.returncode,
                stdout=chk.stdout.decode("utf-8", errors="replace"),
                stderr=chk.stderr.decode("utf-8", errors="replace"),
                duration_ms=int((time.monotonic() - t0) * 1000),
            )
        ap = subprocess.run(
            ["git", "-C", ws, "apply", "--whitespace=nowarn", "-"],
            input=patch_diff.encode("utf-8"),
            capture_output=True,
        )
        return CommandResult(
            exit_code=ap.returncode,
            stdout=ap.stdout.decode("utf-8", errors="replace"),
            stderr=ap.stderr.decode("utf-8", errors="replace"),
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    def cleanup(self) -> None:
        if self._ws_dir and self._ws_dir.exists():
            _force_rmtree(self._ws_dir)
        self._ws_dir = None
