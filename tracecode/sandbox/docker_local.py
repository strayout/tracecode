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
import uuid
from pathlib import Path

from tracecode.sandbox.base import CommandResult, sanitize_run_id, validate_rel_path, workspace_entries
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox, _tar_directory_bytes
from tracecode.sandbox.local_temp import LocalTempSandbox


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


class _WorkspaceFiles(LocalTempSandbox):
    """In-process file and Git operations only. This is never the command backend."""

    def __init__(self, workspace: Path) -> None:
        super().__init__()
        self._ws_dir = workspace

    def _build_env(self) -> dict[str, str]:
        env = super()._build_env()
        # Keep repository metadata outside the container's writable bind mount.
        ws = self.workspace_dir
        env.update(
            GIT_DIR=str(ws.parent / "git"),
            GIT_WORK_TREE=str(ws),
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0="safe.directory",
            GIT_CONFIG_VALUE_0=ws.as_posix(),
        )
        return env

    def _safe_resolve(self, rel_path: str, *, allow_dot: bool = False) -> Path:
        norm = validate_rel_path(rel_path, allow_dot=allow_dot)
        current = self.workspace_dir
        for part in Path(norm).parts:
            if os.name == "nt" and (":" in part or part.endswith((" ", ".")) or Path(part).is_reserved()):
                raise ValueError(f"Unsafe Windows path: {rel_path!r}")
            current = current / part
            try:
                info = current.lstat()
            except FileNotFoundError:
                continue
            if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))):
                raise ValueError(f"Linked or special file rejected: {rel_path!r}")
        return super()._safe_resolve(norm, allow_dot=allow_dot)

    def write_file(self, rel_path: str, content: str) -> None:
        super().write_file(rel_path, content)
        if hasattr(os, "chown") and hasattr(os, "geteuid") and os.geteuid() == 0:
            path = self._safe_resolve(rel_path)
            while path != self.workspace_dir:
                os.chown(path, 1000, 1000, follow_symlinks=False)
                path = path.parent

    def list_files(self, rel_dir: str = ".") -> list[str]:
        base = self._safe_resolve(rel_dir, allow_dot=True)
        if base.is_file() or not base.exists():
            return super().list_files(rel_dir)
        return sorted(p.relative_to(self.workspace_dir).as_posix() for p in workspace_entries(base) if p.is_file())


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
        reuse_container: bool = False,
    ) -> None:
        super().__init__(
            distro="",
            image=image,
            default_timeout_sec=default_timeout_sec,
            memory_limit=memory_limit,
            cpus=cpus,
            pids_limit=pids_limit,
            reuse_container=reuse_container,
        )
        self._base_dir = (
            Path(base_dir)
            if base_dir is not None
            else Path(tempfile.gettempdir()) / "tracecode_docker_ws"
        )
        self._run_dir: Path | None = None

    @property
    def _files(self) -> _WorkspaceFiles:
        return _WorkspaceFiles(Path(self.workspace_path))

    def read_file(self, rel_path: str) -> str:
        return self._files.read_file(rel_path)

    def write_file(self, rel_path: str, content: str) -> None:
        self._files.write_file(rel_path, content)

    def list_files(self, rel_dir: str = ".") -> list[str]:
        return self._files.list_files(rel_dir)

    def git_diff(self) -> str:
        return self._files.git_diff()

    def modified_files(self) -> list[str]:
        return self._files.modified_files()

    def _wsl_exec(
        self,
        argv: list[str],
        *,
        stdin_bytes: bytes | None = None,
        timeout_sec: int = 30,
    ) -> tuple[int, str, str, bool]:
        if not argv or argv[0] != "docker":
            raise ValueError("Local Docker command transport only accepts docker.")
        try:
            proc = subprocess.run(
                argv,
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
        if self._run_dir is not None:
            raise RuntimeError("Clean up the existing Docker workspace first.")
        prefix = sanitize_run_id(run_id)[:40]
        unique_id = f"{prefix}-{uuid.uuid4().hex[:8]}"
        self._base_dir.mkdir(parents=True, exist_ok=True)
        run_dir = self._base_dir.resolve() / unique_id
        run_dir.mkdir(mode=0o700)
        self._run_dir = run_dir
        ws = run_dir / "workspace"
        self._ws_path = str(ws)
        self._run_id = unique_id

        try:
            ws.mkdir()
            _safe_extract_tar(tar_bytes, ws)
            files = self._files
            for args in (
                ["init", "-q"],
                ["config", "user.email", "tracecode@local"],
                ["config", "user.name", "TraceCode"],
                ["config", "core.quotepath", "false"],
                ["config", "core.autocrlf", "false"],
                ["add", "-A"],
                ["commit", "-q", "--allow-empty", "-m", "base"],
            ):
                files._run_git(args)
            _best_effort_chown(ws)
        except Exception:
            self.cleanup()
            raise

    def copy_dir_into_workspace(self, host_dir: Path | str, dest_rel_dir: str) -> None:
        src = Path(host_dir).resolve()
        if not src.is_dir():
            raise FileNotFoundError(f"Host directory not found: {src}")
        target = self._files._safe_resolve(dest_rel_dir)
        if target.exists():
            _force_rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
        _safe_extract_tar(_tar_directory_bytes(src), target)
        _best_effort_chown(target)

    def apply_patch(self, patch_diff: str) -> CommandResult:
        result = self._files.apply_patch(patch_diff)
        if result.exit_code == 0 and patch_diff.strip():
            _best_effort_chown(Path(self.workspace_path))
        return result

    def cleanup(self) -> None:
        if self._container_name:
            gone, detail = self._stop_persistent_container()
            if not gone:
                raise RuntimeError(f"Failed to clean up persistent Docker container: {detail}")
        if self._run_dir is None:
            return
        _force_rmtree(self._run_dir)
        self._run_dir = None
        self._ws_path = None
        self._run_id = None
