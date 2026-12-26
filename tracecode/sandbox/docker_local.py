from __future__ import annotations

import io
import os
import posixpath
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from pathlib import Path

from tracecode.sandbox.base import CommandResult, sanitize_run_id, validate_rel_path
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox, _tar_directory_bytes


def _handle_remove_readonly(func, path, _exc) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _force_rmtree(path: Path) -> None:
    if not path.exists():
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_handle_remove_readonly)
    else:
        shutil.rmtree(path, onerror=_handle_remove_readonly)


def _best_effort_chown(root: Path, uid: int = 1000, gid: int = 1000) -> None:
    if not hasattr(os, "chown") or not hasattr(os, "geteuid"):
        return
    if os.geteuid() != 0:
        return
    for r, dirs, files in os.walk(root):
        os.chown(r, uid, gid)
        for name in dirs + files:
            p = os.path.join(r, name)
            if not os.path.islink(p):
                os.chown(p, uid, gid)


def _safe_extract_tar(tar_bytes: bytes, dest: Path) -> None:
    dest_real = dest.resolve()
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
        for member in tf.getmembers():
            if member.issym() or member.islnk() or member.isdev():
                raise ValueError(f"PATH_ESCAPE: unsupported tar member type {member.name!r}")
            norm = posixpath.normpath(member.name)
            if norm.startswith("/") or norm == ".." or norm.startswith("../"):
                raise ValueError(f"PATH_ESCAPE: invalid tar path {member.name!r}")
            dst = (dest_real / norm).resolve()
            if dst != dest_real and not dst.is_relative_to(dest_real):
                raise ValueError(f"PATH_ESCAPE: tar escape {member.name!r}")
        if sys.version_info >= (3, 12):
            tf.extractall(dest_real, filter="data")
        else:
            tf.extractall(dest_real)


class LocalDockerSandbox(WSL2DockerSandbox):
    """Cross-platform hardened Docker sandbox invoking local `docker` directly without WSL."""

    isolation_mode = "docker_local"

    def __init__(
        self,
        image: str = "tracecode-sandbox:py311",
        default_timeout_sec: int = 20,
        memory_limit: str = "512m",
        cpus: str = "1",
        pids_limit: int = 64,
        base_dir: Path | str | None = None,
    ) -> None:
        super().__init__(
            distro="",
            image=image,
            default_timeout_sec=default_timeout_sec,
            memory_limit=memory_limit,
            cpus=cpus,
            pids_limit=pids_limit,
        )
        self._base_dir = (
            Path(base_dir)
            if base_dir is not None
            else Path(tempfile.gettempdir()) / "tracecode_docker_ws"
        )

    def _wsl_exec(
        self,
        argv: list[str],
        *,
        stdin_bytes: bytes | None = None,
        timeout_sec: int = 30,
    ) -> tuple[int, str, str, bool]:
        cmd = list(argv)
        if cmd and cmd[0] == "python3":
            cmd[0] = sys.executable
        try:
            proc = subprocess.run(
                cmd,
                input=stdin_bytes,
                capture_output=True,
                timeout=timeout_sec,
            )
            stdout = proc.stdout.decode("utf-8", errors="replace")
            stderr = proc.stderr.decode("utf-8", errors="replace").strip()
            return proc.returncode, stdout, stderr, False
        except subprocess.TimeoutExpired as exc:
            out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else ""
            err = exc.stderr.decode("utf-8", errors="replace").strip() if isinstance(exc.stderr, bytes) else ""
            return -1, out, err, True

    def prepare_archive(self, tar_bytes: bytes, run_id: str) -> None:
        prefix = sanitize_run_id(run_id)[:40]
        unique_id = f"{prefix}-{uuid.uuid4().hex[:8]}"
        self._base_dir.mkdir(parents=True, exist_ok=True)
        ws = (self._base_dir / unique_id).resolve()
        ws.mkdir(parents=False, exist_ok=False)
        self._ws_path = str(ws)
        self._run_id = unique_id

        try:
            _safe_extract_tar(tar_bytes, ws)
            git_base = ["git", "-c", f"safe.directory={ws}", "-C", str(ws)]
            for args in (
                ["init", "-q"],
                ["config", "user.email", "tracecode@local"],
                ["config", "user.name", "TraceCode"],
                ["config", "core.quotepath", "false"],
                ["config", "core.autocrlf", "false"],
                ["add", "-A"],
                ["commit", "-q", "--allow-empty", "-m", "base"],
            ):
                subprocess.run(git_base + args, check=True, capture_output=True)
            _best_effort_chown(ws)
        except Exception:
            self.cleanup()
            raise

    def copy_dir_into_workspace(self, host_dir: Path | str, dest_rel_dir: str) -> None:
        src = Path(host_dir).resolve()
        if not src.is_dir():
            raise FileNotFoundError(f"Host directory not found: {src}")
        norm = validate_rel_path(dest_rel_dir)
        ws = Path(self.workspace_path).resolve()
        target = (ws / norm).resolve()
        if not target.is_relative_to(ws) or target == ws:
            raise ValueError(f"Path escape rejected: {dest_rel_dir!r}")
        if target.exists():
            _force_rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
        _safe_extract_tar(_tar_directory_bytes(src), target)
        _best_effort_chown(target)

    def apply_patch(self, patch_diff: str) -> CommandResult:
        if not patch_diff.strip():
            return CommandResult(exit_code=0, stdout="", stderr="", duration_ms=0)
        ws = Path(self.workspace_path).resolve()
        git_base = ["git", "-c", f"safe.directory={ws}", "-C", str(ws)]
        patch_bytes = patch_diff.encode("utf-8")
        t0 = time.monotonic()
        chk = subprocess.run(
            git_base + ["apply", "--binary", "--whitespace=nowarn", "--check", "-"],
            input=patch_bytes,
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
            git_base + ["apply", "--binary", "--whitespace=nowarn", "-"],
            input=patch_bytes,
            capture_output=True,
        )
        if ap.returncode == 0:
            _best_effort_chown(ws)
        return CommandResult(
            exit_code=ap.returncode,
            stdout=ap.stdout.decode("utf-8", errors="replace"),
            stderr=ap.stderr.decode("utf-8", errors="replace"),
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    def cleanup(self) -> None:
        if not self._ws_path:
            return
        ws = Path(self._ws_path)
        _force_rmtree(ws)
        self._ws_path = None
        self._run_id = None
