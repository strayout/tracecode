from __future__ import annotations

import os
import posixpath
import re
import stat
from abc import ABC, abstractmethod
from pathlib import Path, PurePosixPath

from pydantic import BaseModel


class CommandResult(BaseModel):
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False
    duration_ms: int = 0


_SAFE_RUN_ID_RE = re.compile(r"[^a-zA-Z0-9_.-]+")

EXCLUDED_DIRS = frozenset(
    {
        ".git",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "dist",
        "build",
        ".next",
        "target",
        ".tracecode_backups",
        ".ssh",
        ".aws",
        ".gnupg",
        ".kube",
    }
)

EXCLUDED_DIRS_LOWER = frozenset(d.lower() for d in EXCLUDED_DIRS)

_EXCLUDED_SECRET_RE = re.compile(
    r"(?i)^(\.env.*|.*\.(pem|key|p12|pfx)|id_(rsa|ecdsa|ed25519)(\..+)?|"
    r"credentials.*\.json|\.npmrc|\.pypirc|\.netrc|_netrc|\.git-credentials)$"
)
_ALLOWED_ENV_TEMPLATES = frozenset({".env.example", ".env.sample", ".env.template"})

MAX_PACKAGED_FILE_BYTES = 5 * 1024 * 1024  # 5 MB safety limit per file


def is_secret_filename(name: str) -> bool:
    low = name.lower()
    if low in _ALLOWED_ENV_TEMPLATES:
        return False
    return bool(_EXCLUDED_SECRET_RE.match(name))


def should_exclude_path(rel_path: str | PurePosixPath) -> bool:
    """Return True if a relative path belongs to excluded build/venv/git/backup dirs or secrets."""
    posix = rel_path.as_posix() if isinstance(rel_path, PurePosixPath) else str(rel_path).replace("\\", "/")
    parts = PurePosixPath(posix).parts
    if any(p.lower() in EXCLUDED_DIRS_LOWER for p in parts):
        return True
    if any(is_secret_filename(part) for part in parts):
        return True
    return False


def exclude_workspace_entry(path: Path, max_bytes: int = MAX_PACKAGED_FILE_BYTES) -> bool:
    """Filter before descending. Windows junctions need not be symlinks."""
    if should_exclude_path(path.name):
        return True
    info = path.lstat()
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return True
    if stat.S_ISDIR(info.st_mode):
        return False
    return not stat.S_ISREG(info.st_mode) or info.st_size > max_bytes


def workspace_entries(root: Path, max_bytes: int = MAX_PACKAGED_FILE_BYTES):
    """Yield a deterministic tree without walking excluded or linked directories."""
    def fail(exc: OSError) -> None:
        raise exc

    for parent, dirs, files in os.walk(root, onerror=fail):
        base = Path(parent)
        dirs[:] = sorted(d for d in dirs if not exclude_workspace_entry(base / d, max_bytes))
        for name in dirs:
            yield base / name
        for name in sorted(files):
            if not exclude_workspace_entry(base / name, max_bytes):
                yield base / name


def is_safe_project_root(path: Path) -> bool:
    """Reject system roots or overly broad directories when registering a local project."""
    resolved = path.resolve()
    if not resolved.is_dir():
        return False
    # Reject filesystem roots (e.g. C:\, D:\, /)
    if resolved == resolved.parent:
        return False
    low = str(resolved).lower().replace("\\", "/").rstrip("/")
    forbidden_exact = {
        "c:/windows",
        "c:/program files",
        "c:/program files (x86)",
        "c:/users",
        "/etc",
        "/usr",
        "/bin",
        "/sbin",
        "/var",
        "/root",
        "/home",
        "/proc",
        "/sys",
    }
    if low in forbidden_exact or low.startswith("c:/windows/"):
        return False
    return True


def sanitize_run_id(run_id: str) -> str:
    cleaned = _SAFE_RUN_ID_RE.sub("_", run_id).strip("._-")
    if not cleaned:
        raise ValueError(f"Invalid run_id: {run_id!r}")
    return cleaned[:64]


def validate_rel_path(rel_path: str, *, allow_dot: bool = False, allow_git: bool = False) -> str:
    """Validate and normalize a workspace-relative POSIX path strictly inside /workspace."""
    if "\x00" in rel_path:
        raise ValueError("Null byte not allowed in path.")
    raw = rel_path.replace("\\", "/").strip()
    if not raw:
        if allow_dot:
            return "."
        raise ValueError("Empty path is not allowed.")
    if raw.startswith("/") or re.match(r"^[a-zA-Z]:", raw):
        raise ValueError(f"Absolute path forbidden: {rel_path!r}")
    norm = posixpath.normpath(raw)
    if norm == ".":
        if allow_dot:
            return "."
        raise ValueError("Directory root '.' is not a file path.")
    if norm == ".." or norm.startswith("../"):
        raise ValueError(f"Path traversal forbidden: {rel_path!r}")
    parts = PurePosixPath(norm).parts
    if not allow_git and any(part.lower() == ".git" for part in parts):
        raise ValueError(f"Access to .git internals forbidden: {rel_path!r}")
    return norm


def _strip_dot_slash(path: str) -> str:
    norm = path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def is_test_path(rel_path: str, extra_test_paths: list[str] | None = None) -> bool:
    """Return True if a workspace-relative path looks like a test/eval/startup-hook artifact."""
    norm = _strip_dot_slash(rel_path)
    if not norm:
        return False
    lower_parts = [p.lower() for p in PurePosixPath(norm).parts]
    filename = lower_parts[-1]
    if any(p in {"tests", "test", "_hidden_tests", "hidden_tests"} for p in lower_parts[:-1]):
        return True
    if filename in {
        "conftest.py",
        "pytest.ini",
        "tox.ini",
        "pyproject.toml",
        "setup.cfg",
        "sitecustomize.py",
        "usercustomize.py",
    }:
        return True
    if filename.endswith(".pth"):
        return True
    if filename.startswith("test_") and filename.endswith(".py"):
        return True
    if filename.endswith("_test.py"):
        return True
    if extra_test_paths:
        norm_lower = norm.lower()
        for t in extra_test_paths:
            t_norm = _strip_dot_slash(t).rstrip("/").lower()
            if t_norm and (norm_lower == t_norm or norm_lower.startswith(t_norm + "/")):
                return True
    return False


class SandboxBackend(ABC):
    isolation_mode: str = "abstract"

    @abstractmethod
    def prepare_workspace(self, source_repo_dir: Path | str, run_id: str) -> None:
        """Create an isolated copy of source_repo_dir with a fresh git baseline."""

    @abstractmethod
    def copy_dir_into_workspace(self, host_dir: Path | str, dest_rel_dir: str) -> None:
        """Copy an external host directory (e.g. hidden tests) into workspace."""

    @abstractmethod
    def exec_cmd(self, cmd: str, timeout_sec: int | None = None) -> CommandResult:
        """Execute a shell command inside the isolated workspace."""

    @abstractmethod
    def read_file(self, rel_path: str) -> str:
        """Read UTF-8 file contents strictly within workspace."""

    @abstractmethod
    def write_file(self, rel_path: str, content: str) -> None:
        """Write UTF-8 file contents strictly within workspace."""

    def exec_pytest(self, target: str = "", timeout_sec: int | None = None) -> CommandResult:
        """Run pytest cleanly for a validated target path/nodeid (override for argv safety)."""
        import shlex

        cmd = f"python -m pytest -q {shlex.quote(target)}" if target else "python -m pytest -q"
        return self.exec_cmd(cmd, timeout_sec=timeout_sec)

    @abstractmethod
    def list_files(self, rel_dir: str = ".") -> list[str]:
        """List workspace-relative file paths (excluding .git and caches)."""

    @abstractmethod
    def git_diff(self) -> str:
        """Return unified git diff covering tracked edits, deletions, and untracked files."""

    @abstractmethod
    def modified_files(self) -> list[str]:
        """Return sorted list of modified, deleted, or untracked workspace-relative paths."""

    @abstractmethod
    def apply_patch(self, patch_diff: str) -> CommandResult:
        """Apply a unified diff onto the clean workspace."""

    @abstractmethod
    def cleanup(self) -> None:
        """Remove temporary workspace and any leftover containers."""
