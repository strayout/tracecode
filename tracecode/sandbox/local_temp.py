from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from tracecode.sandbox.base import (
    EXCLUDED_DIRS,
    EXCLUDED_DIRS_LOWER,
    exclude_workspace_entry,
    should_exclude_path,
    CommandResult,
    SandboxBackend,
    sanitize_run_id,
    validate_rel_path,
)

EXCLUDED_NAMES = EXCLUDED_DIRS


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


def _ignore_excluded(directory: str, names: list[str]) -> set[str]:
    return {name for name in names if exclude_workspace_entry(Path(directory) / name)}


class LocalTempSandbox(SandboxBackend):
    """Trusted projects only. A temporary copy does not isolate OS access."""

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
        if candidate != ws and not candidate.is_relative_to(ws):
            raise ValueError(f"Path escape rejected: {rel_path!r}")
        return candidate

    def prepare_workspace(self, source_repo_dir: Path | str, run_id: str) -> None:
        src = Path(source_repo_dir).resolve()
        if not src.is_dir():
            raise FileNotFoundError(f"Source repo directory not found: {src}")
        prefix = sanitize_run_id(run_id)[:40]
        base = Path(tempfile.gettempdir()) / "tracecode_local_ws"
        base.mkdir(parents=True, exist_ok=True)
        ws = Path(tempfile.mkdtemp(prefix=f"{prefix}-", dir=str(base)))
        # Pre-register immediately so cleanup() removes partial state on failure.
        self._ws_dir = ws
        try:
            _force_rmtree(ws)
            shutil.copytree(src, ws, ignore=_ignore_excluded, symlinks=False)
            for args in (
                ["init", "-q"],
                ["config", "user.email", "tracecode@local"],
                ["config", "user.name", "TraceCode"],
                ["config", "core.quotepath", "false"],
                ["config", "core.autocrlf", "false"],
                ["add", "-A"],
                ["commit", "-q", "--allow-empty", "-m", "base"],
            ):
                subprocess.run(["git", "-C", str(ws), *args], check=True, capture_output=True,
                               env=self._build_env())
        except Exception:
            self.cleanup()
            raise

    def copy_dir_into_workspace(self, host_dir: Path | str, dest_rel_dir: str) -> None:
        src = Path(host_dir).resolve()
        dst = self._safe_resolve(dest_rel_dir)
        _force_rmtree(dst)
        shutil.copytree(src, dst, ignore=_ignore_excluded, symlinks=False)

    def _build_env(self) -> dict[str, str]:
        # Do not forward the relay, DB or arbitrary provider credentials to project code.
        keep = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR",
                "LANG", "LC_ALL", "LC_CTYPE", "SYSTEMDRIVE"}
        env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        env["GIT_CONFIG_GLOBAL"] = os.devnull
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTEST_ADDOPTS"] = "-p no:cacheprovider"
        scripts_dir = str(Path(sys.executable).resolve().parent)
        env["PATH"] = scripts_dir + os.pathsep + env.get("PATH", "")
        return env

    def exec_cmd(self, cmd: str, timeout_sec: int | None = None) -> CommandResult:
        t_sec = timeout_sec if timeout_sec is not None else self.default_timeout_sec
        t0 = time.monotonic()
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
                env=self._build_env(),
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

    def exec_pytest(self, target: str = "", timeout_sec: int | None = None) -> CommandResult:
        t_sec = timeout_sec if timeout_sec is not None else self.default_timeout_sec
        argv = [sys.executable, "-m", "pytest", "-q"]
        if target:
            argv.append(target)
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                argv,
                shell=False,
                cwd=str(self.workspace_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=t_sec,
                env=self._build_env(),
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
        raw = target.read_bytes()
        return raw.decode("utf-8")

    def write_file(self, rel_path: str, content: str) -> None:
        target = self._safe_resolve(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))

    def list_files(self, rel_dir: str = ".") -> list[str]:
        base = self._safe_resolve(rel_dir, allow_dot=True)
        ws = self.workspace_dir.resolve()
        if base.is_file():
            return [base.relative_to(ws).as_posix()]
        if not base.exists():
            return []
        out: list[str] = []
        for root, dirs, files in os.walk(base):
            dirs[:] = [
                d
                for d in sorted(dirs)
                if d.lower() not in EXCLUDED_DIRS_LOWER
                and not should_exclude_path((Path(root) / d).relative_to(ws).as_posix())
            ]
            for f in sorted(files):
                rel = (Path(root) / f).relative_to(ws).as_posix()
                if should_exclude_path(rel):
                    continue
                out.append(rel)
        return sorted(out)

    def _run_git(self, args: list[str], *, allow_exit_1: bool = False) -> bytes:
        env = self._build_env()
        env["GIT_PAGER"] = "cat"
        proc = subprocess.run(
            ["git", "-C", str(self.workspace_dir), *args],
            capture_output=True,
            env=env,
        )
        ok_codes = (0, 1) if allow_exit_1 else (0,)
        if proc.returncode not in ok_codes:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"git {' '.join(args)} failed ({proc.returncode}): {err}")
        return proc.stdout

    def git_diff(self) -> str:
        chunks: list[bytes] = []
        tracked = self._run_git(
            ["diff", "--no-color", "--no-ext-diff", "--no-textconv", "--binary", "HEAD"]
        )
        if tracked:
            chunks.append(tracked)
        untracked = self._run_git(["ls-files", "--others", "--exclude-standard", "-z"])
        for raw in untracked.split(b"\x00"):
            if not raw:
                continue
            rel = raw.decode("utf-8", errors="replace")
            if "__pycache__/" in rel or ".pytest_cache/" in rel or rel.endswith(".pyc"):
                continue
            nd = self._run_git(
                [
                    "diff",
                    "--no-color",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--binary",
                    "--no-index",
                    "--",
                    "/dev/null",
                    rel,
                ],
                allow_exit_1=True,
            )
            if nd:
                chunks.append(nd)
        # Use latin-1 lossless fallback only if non-UTF8 bytes exist so CRLF/binary bytes stay exact.
        raw_patch = b"".join(chunks)
        try:
            return raw_patch.decode("utf-8")
        except UnicodeDecodeError:
            return raw_patch.decode("latin-1")

    def modified_files(self) -> list[str]:
        files: set[str] = set()
        tracked = self._run_git(["diff", "--name-only", "-z", "HEAD"])
        for raw in tracked.split(b"\x00"):
            if raw:
                files.add(raw.decode("utf-8", errors="replace"))
        untracked = self._run_git(["ls-files", "--others", "--exclude-standard", "-z"])
        for raw in untracked.split(b"\x00"):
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
        patch_bytes = patch_diff.encode("utf-8")
        chk = subprocess.run(
            ["git", "-C", ws, "apply", "--binary", "--whitespace=nowarn", "--check", "-"],
            input=patch_bytes,
            capture_output=True,
            env=self._build_env(),
        )
        if chk.returncode != 0:
            return CommandResult(
                exit_code=chk.returncode,
                stdout=chk.stdout.decode("utf-8", errors="replace"),
                stderr=chk.stderr.decode("utf-8", errors="replace"),
                duration_ms=int((time.monotonic() - t0) * 1000),
            )
        ap = subprocess.run(
            ["git", "-C", ws, "apply", "--binary", "--whitespace=nowarn", "-"],
            input=patch_bytes,
            capture_output=True,
            env=self._build_env(),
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
