from __future__ import annotations

import base64
import io
import json
import re
import shlex
import subprocess
import tarfile
import time
import uuid
from pathlib import Path

from tracecode.sandbox.base import (
    MAX_PACKAGED_FILE_BYTES,
    CommandResult,
    SandboxBackend,
    sanitize_run_id,
    workspace_entries,
    validate_rel_path,
)

EXCLUDED_NAMES = {".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv"}

_EXEC_B64_LOADER = "import base64, sys; exec(base64.b64decode(sys.argv[1]).decode('utf-8'), {'__name__': '__main__'})"


def _clean_wsl_stderr(raw_bytes: bytes) -> str:
    """Decode WSL stderr cleanly while stripping only leading UTF-16LE NAT proxy warnings."""
    if not raw_bytes:
        return ""
    data = raw_bytes
    if data.startswith(b"w\x00s\x00l\x00:"):
        end_marker = b"\r\x00\n\x00"
        idx = data.find(end_marker)
        if idx != -1:
            data = data[idx + len(end_marker) :]
        else:
            nl_marker = b"\n\x00"
            idx2 = data.find(nl_marker)
            if idx2 != -1:
                data = data[idx2 + len(nl_marker) :]
    text = data.decode("utf-8", errors="replace")
    return text.replace("\x00", "").strip()


def _tar_directory_bytes(src_dir: Path, *, max_file_bytes: int = MAX_PACKAGED_FILE_BYTES,
                         max_archive_bytes: int | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", dereference=True) as tf:
        for path in workspace_entries(src_dir, max_file_bytes):
            rel = path.relative_to(src_dir)
            arcname = rel.as_posix()
            info = tf.gettarinfo(str(path), arcname=arcname)
            if max_archive_bytes is not None and buf.tell() + info.size + 2048 > max_archive_bytes:
                raise ValueError("Workspace exceeds the verification snapshot size limit.")
            info.uid = 1000
            info.gid = 1000
            info.uname = "sandbox"
            info.gname = "sandbox"
            if path.is_file():
                with path.open("rb") as f:
                    tf.addfile(info, f)
            elif path.is_dir():
                tf.addfile(info)
    return buf.getvalue()


def verification_snapshot(root: Path) -> bytes:
    """Use identical exclusions, ordering and bounds at verification and apply."""
    return _tar_directory_bytes(root, max_archive_bytes=128 * 1024 * 1024)


class WSL2DockerSandbox(SandboxBackend):
    """Hardened Linux Docker sandbox running inside WSL2 via direct exec (`wsl -e`)."""

    isolation_mode = "docker_wsl"

    def __init__(
        self,
        distro: str = "Ubuntu-E",
        image: str = "tracecode-sandbox:py311",
        default_timeout_sec: int = 20,
        memory_limit: str = "512m",
        cpus: str = "1",
        pids_limit: int = 64,
        reuse_container: bool = False,
    ) -> None:
        self.distro = distro
        self.image = image
        self.default_timeout_sec = default_timeout_sec
        self.memory_limit = memory_limit
        self.cpus = cpus
        self.pids_limit = pids_limit
        self.reuse_container = reuse_container
        self._ws_path: str | None = None
        self._run_id: str | None = None
        self._container_name: str | None = None

    @property
    def workspace_path(self) -> str:
        if not self._ws_path:
            raise RuntimeError("Workspace not prepared yet. Call prepare_workspace() first.")
        return self._ws_path

    def _wsl_exec(
        self,
        argv: list[str],
        *,
        stdin_bytes: bytes | None = None,
        timeout_sec: int = 30,
    ) -> tuple[int, str, str, bool]:
        cmd = ["wsl", "-d", self.distro, "-e", *argv]
        try:
            proc = subprocess.run(
                cmd,
                input=stdin_bytes,
                capture_output=True,
                timeout=timeout_sec,
            )
            stdout = proc.stdout.decode("utf-8", errors="replace")
            stderr = _clean_wsl_stderr(proc.stderr)
            return proc.returncode, stdout, stderr, False
        except subprocess.TimeoutExpired as exc:
            out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else ""
            err = _clean_wsl_stderr(exc.stderr) if isinstance(exc.stderr, bytes) else ""
            return -1, out, err, True

    def image_id(self) -> str:
        """Pin a local image for paired runs, without pulling on a cache miss."""
        rc, out, _, timeout = self._wsl_exec(
            ["docker", "image", "inspect", "--format", "{{.Id}}", self.image], timeout_sec=12
        )
        if timeout or rc or not re.fullmatch(r"sha256:[0-9a-f]{64}", out.strip()):
            raise RuntimeError("Cannot resolve the configured local Docker image.")
        return out.strip()

    def _run_ws_py(
        self,
        py_code: str,
        extra_args: list[str] | tuple[str, ...] = (),
        *,
        stdin_bytes: bytes | None = None,
        timeout_sec: int = 20,
    ) -> str:
        b64 = base64.b64encode(py_code.encode("utf-8")).decode("ascii")
        rc, out, err, timed_out = self._wsl_exec(
            ["python3", "-c", _EXEC_B64_LOADER, b64, *extra_args],
            stdin_bytes=stdin_bytes,
            timeout_sec=timeout_sec,
        )
        if timed_out:
            raise TimeoutError("Workspace helper timed out.")
        if rc != 0:
            if "PATH_ESCAPE" in err or "SYMLINK_ESCAPE" in err:
                raise ValueError(f"Path escape rejected: {err}")
            if "FILE_NOT_FOUND" in err:
                raise FileNotFoundError(err)
            raise RuntimeError(f"Workspace helper failed ({rc}): {err or out}")
        return out

    def prepare_workspace(self, source_repo_dir: Path | str, run_id: str) -> None:
        src = Path(source_repo_dir).resolve()
        if not src.is_dir():
            raise FileNotFoundError(f"Source repo directory not found: {src}")
        self.prepare_archive(_tar_directory_bytes(src), run_id)

    def prepare_archive(self, tar_bytes: bytes, run_id: str) -> None:
        """Materialize the same host-created snapshot in independent workspaces."""
        prefix = sanitize_run_id(run_id)[:40]
        unique_id = f"{prefix}-{uuid.uuid4().hex[:8]}"
        ws = f"/var/lib/tracecode_ws/{unique_id}"
        # Pre-register immediately so cleanup() removes partial state on failure.
        self._ws_path = ws
        self._run_id = unique_id

        py_code = """
import io, os, posixpath, subprocess, sys, tarfile

ws = os.path.realpath(sys.argv[2])
os.makedirs(os.path.dirname(ws), exist_ok=True)
# Atomic exclusive directory creation prevents parallel collisions.
os.mkdir(ws)

raw = sys.stdin.buffer.read()
with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as tf:
    for m in tf.getmembers():
        if m.issym() or m.islnk() or m.isdev():
            raise SystemExit('PATH_ESCAPE: unsupported tar member type')
        norm = posixpath.normpath(m.name)
        if norm.startswith('/') or norm == '..' or norm.startswith('../'):
            raise SystemExit(f'PATH_ESCAPE: invalid tar path {m.name!r}')
        dst = os.path.realpath(os.path.join(ws, norm))
        if not (dst == ws or dst.startswith(ws + os.sep)):
            raise SystemExit(f'PATH_ESCAPE: tar escape {m.name!r}')
    tf.extractall(ws)

safe = f'safe.directory={ws}'
git_base = ['git', '-c', safe, '-C', ws]
subprocess.run(git_base + ['init', '-q'], check=True)
subprocess.run(git_base + ['config', 'user.email', 'tracecode@local'], check=True)
subprocess.run(git_base + ['config', 'user.name', 'TraceCode'], check=True)
subprocess.run(git_base + ['config', 'core.quotepath', 'false'], check=True)
subprocess.run(git_base + ['config', 'core.autocrlf', 'false'], check=True)
subprocess.run(git_base + ['add', '-A'], check=True)
subprocess.run(git_base + ['commit', '-q', '--allow-empty', '-m', 'base'], check=True)

for root, dirs, files in os.walk(ws):
    os.chown(root, 1000, 1000)
    for d in dirs:
        p = os.path.join(root, d)
        if not os.path.islink(p):
            os.chown(p, 1000, 1000)
    for f in files:
        p = os.path.join(root, f)
        if not os.path.islink(p):
            os.chown(p, 1000, 1000)
"""
        try:
            self._run_ws_py(py_code, [ws], stdin_bytes=tar_bytes, timeout_sec=45)
        except Exception:
            self.cleanup()
            raise

    def copy_dir_into_workspace(self, host_dir: Path | str, dest_rel_dir: str) -> None:
        src = Path(host_dir).resolve()
        if not src.is_dir():
            raise FileNotFoundError(f"Host directory not found: {src}")
        norm = validate_rel_path(dest_rel_dir)
        ws = self.workspace_path
        tar_bytes = _tar_directory_bytes(src)

        py_code = """
import io, os, posixpath, shutil, sys, tarfile

ws = os.path.realpath(sys.argv[2])
rel = sys.argv[3]
target = os.path.realpath(os.path.join(ws, rel))
if not target.startswith(ws + os.sep):
    sys.stderr.write(f'PATH_ESCAPE: {target} not under {ws}\\n')
    sys.exit(2)
if os.path.exists(target):
    shutil.rmtree(target)
os.makedirs(target, exist_ok=True)

raw = sys.stdin.buffer.read()
with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as tf:
    for m in tf.getmembers():
        if m.issym() or m.islnk() or m.isdev():
            raise SystemExit('PATH_ESCAPE: unsupported tar member type')
        mn = posixpath.normpath(m.name)
        if mn.startswith('/') or mn == '..' or mn.startswith('../'):
            raise SystemExit(f'PATH_ESCAPE: invalid tar path {m.name!r}')
        dst = os.path.realpath(os.path.join(target, mn))
        if not (dst == target or dst.startswith(target + os.sep)):
            raise SystemExit(f'PATH_ESCAPE: tar escape {m.name!r}')
    tf.extractall(target)

for root, dirs, files in os.walk(target):
    os.chown(root, 1000, 1000)
    for d in dirs:
        p = os.path.join(root, d)
        if not os.path.islink(p):
            os.chown(p, 1000, 1000)
    for f in files:
        p = os.path.join(root, f)
        if not os.path.islink(p):
            os.chown(p, 1000, 1000)
"""
        self._run_ws_py(py_code, [ws, norm], stdin_bytes=tar_bytes, timeout_sec=30)

    def _start_persistent_container(self) -> str:
        if self._container_name:
            return self._container_name
        ws = self.workspace_path
        cname = f"tracecode-sess-{sanitize_run_id(self._run_id or 'run')[:20]}-{uuid.uuid4().hex[:8]}"
        docker_argv = [
            "docker",
            "run",
            "-d",
            "--init",
            "--name",
            cname,
            "--network=none",
            "--memory",
            self.memory_limit,
            "--cpus",
            self.cpus,
            "--pids-limit",
            str(int(self.pids_limit)),
            "--read-only",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,size=64m",
            "--security-opt=no-new-privileges",
            "--cap-drop=ALL",
            "--user",
            "1000:1000",
            "-v",
            f"{ws}:/workspace:rw",
            "-w",
            "/workspace",
            self.image,
            "sleep",
            "infinity",
        ]
        rc, stdout, stderr, timed_out = self._wsl_exec(docker_argv, timeout_sec=30)
        if timed_out or rc != 0:
            self._wsl_exec(["docker", "rm", "-f", cname], timeout_sec=15)
            raise RuntimeError(
                f"Failed to start persistent container {cname} (rc={rc}, timeout={timed_out}): {stderr or stdout}"
            )
        self._container_name = cname
        return cname

    def _stop_persistent_container(self) -> tuple[bool, str]:
        cname = self._container_name
        if not cname:
            return True, ""
        rm_rc, _, rm_err, rm_to = self._wsl_exec(["docker", "rm", "-f", cname], timeout_sec=15)
        insp_rc, _, _, insp_to = self._wsl_exec(["docker", "container", "inspect", cname], timeout_sec=10)
        gone = (not insp_to) and insp_rc != 0
        self._container_name = None
        if gone:
            return True, cname
        return False, f"{cname} unverified (rm_rc={rm_rc}, rm_to={rm_to}, err={rm_err})"

    def exec_cmd(self, cmd: str, timeout_sec: int | None = None) -> CommandResult:
        ws = self.workspace_path
        t_sec = timeout_sec if timeout_sec is not None else self.default_timeout_sec
        if self.reuse_container:
            cname = self._start_persistent_container()
            docker_argv = [
                "docker",
                "exec",
                "-w",
                "/workspace",
                "--user",
                "1000:1000",
                cname,
                "sh",
                "-c",
                cmd,
            ]
            t0 = time.monotonic()
            rc, stdout, stderr, timed_out = self._wsl_exec(docker_argv, timeout_sec=t_sec)
            if timed_out:
                gone, detail = self._stop_persistent_container()
                if gone:
                    msg = f"Command timed out after {t_sec}s (container {detail} killed and removed)."
                else:
                    msg = f"Command timed out after {t_sec}s (WARNING: cleanup of {detail})."
                return CommandResult(
                    exit_code=-1,
                    stdout=stdout,
                    stderr=msg,
                    timed_out=True,
                    duration_ms=int((time.monotonic() - t0) * 1000),
                )
            return CommandResult(
                exit_code=rc,
                stdout=stdout,
                stderr=stderr,
                timed_out=False,
                duration_ms=int((time.monotonic() - t0) * 1000),
            )
        cname = f"tracecode-{sanitize_run_id(self._run_id or 'run')[:24]}-{uuid.uuid4().hex[:8]}"
        docker_argv = [
            "docker",
            "run",
            "--rm",
            "--name",
            cname,
            "--network=none",
            "--memory",
            self.memory_limit,
            "--cpus",
            self.cpus,
            "--pids-limit",
            str(int(self.pids_limit)),
            "--read-only",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,size=64m",
            "--security-opt=no-new-privileges",
            "--cap-drop=ALL",
            "--user",
            "1000:1000",
            "-v",
            f"{ws}:/workspace:rw",
            "-w",
            "/workspace",
            self.image,
            "sh",
            "-c",
            cmd,
        ]
        t0 = time.monotonic()
        rc, stdout, stderr, timed_out = self._wsl_exec(docker_argv, timeout_sec=t_sec)
        if timed_out:
            rm_rc, _, rm_err, rm_to = self._wsl_exec(["docker", "rm", "-f", cname], timeout_sec=15)
            insp_rc, _, _, insp_to = self._wsl_exec(["docker", "container", "inspect", cname], timeout_sec=10)
            gone = (not insp_to) and insp_rc != 0
            if gone:
                msg = f"Command timed out after {t_sec}s (container {cname} killed and removed)."
            else:
                msg = (
                    f"Command timed out after {t_sec}s (WARNING: cleanup of {cname} unverified; "
                    f"rm_rc={rm_rc}, rm_to={rm_to}, err={rm_err})."
                )
            return CommandResult(
                exit_code=-1,
                stdout=stdout,
                stderr=msg,
                timed_out=True,
                duration_ms=int((time.monotonic() - t0) * 1000),
            )
        return CommandResult(
            exit_code=rc,
            stdout=stdout,
            stderr=stderr,
            timed_out=False,
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    def exec_pytest(self, target: str = "", timeout_sec: int | None = None) -> CommandResult:
        cmd = f"python -m pytest -q {shlex.quote(target)}" if target else "python -m pytest -q"
        return self.exec_cmd(cmd, timeout_sec=timeout_sec)

    def read_file(self, rel_path: str) -> str:
        norm = validate_rel_path(rel_path)
        py_code = """
import base64, os, sys

ws = os.path.realpath(sys.argv[2])
rel = base64.b64decode(sys.argv[3]).decode('utf-8')
cand = os.path.join(ws, rel)
real = os.path.realpath(cand)
if not (real == ws or real.startswith(ws + os.sep)):
    sys.stderr.write('SYMLINK_ESCAPE\\n')
    sys.exit(2)
if not os.path.isfile(real):
    sys.stderr.write(f'FILE_NOT_FOUND: {rel}\\n')
    sys.exit(3)
with open(real, 'rb') as f:
    sys.stdout.buffer.write(base64.b64encode(f.read()))
"""
        payload = base64.b64encode(norm.encode("utf-8")).decode("ascii")
        encoded = self._run_ws_py(py_code, [self.workspace_path, payload])
        return base64.b64decode(encoded.strip()).decode("utf-8")

    def write_file(self, rel_path: str, content: str) -> None:
        norm = validate_rel_path(rel_path)
        payload = base64.b64encode(
            json.dumps({"path": norm, "content": content}).encode("utf-8")
        ).decode("ascii")
        py_code = """
import base64, json, os, sys

ws = os.path.realpath(sys.argv[2])
data = json.loads(base64.b64decode(sys.stdin.buffer.read()).decode('utf-8'))
cand = os.path.join(ws, data['path'])
parent = os.path.realpath(os.path.dirname(cand))
if not (parent == ws or parent.startswith(ws + os.sep)):
    sys.stderr.write('SYMLINK_ESCAPE\\n')
    sys.exit(2)
os.makedirs(parent, exist_ok=True)
real = os.path.realpath(cand)
if not real.startswith(ws + os.sep):
    sys.stderr.write('SYMLINK_ESCAPE\\n')
    sys.exit(2)
with open(real, 'wb') as f:
    f.write(data['content'].encode('utf-8'))
os.chown(real, 1000, 1000)
"""
        self._run_ws_py(py_code, [self.workspace_path], stdin_bytes=payload.encode("ascii"))

    def list_files(self, rel_dir: str = ".") -> list[str]:
        norm = validate_rel_path(rel_dir, allow_dot=True)
        payload = base64.b64encode(norm.encode("utf-8")).decode("ascii")
        py_code = """
import base64, json, os, sys

ws = os.path.realpath(sys.argv[2])
rel = base64.b64decode(sys.argv[3]).decode('utf-8')
base = ws if rel == '.' else os.path.realpath(os.path.join(ws, rel))
if not (base == ws or base.startswith(ws + os.sep)):
    sys.stderr.write('SYMLINK_ESCAPE\\n')
    sys.exit(2)
if os.path.isfile(base):
    print(json.dumps([os.path.relpath(base, ws).replace('\\\\', '/')]))
    sys.exit(0)
if not os.path.exists(base):
    print('[]')
    sys.exit(0)
skip = {'.git', '__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache', '.venv'}
out = []
for r, ds, fs in os.walk(base):
    ds[:] = [d for d in sorted(ds) if d not in skip]
    for f in sorted(fs):
        p = os.path.join(r, f)
        out.append(os.path.relpath(p, ws).replace('\\\\', '/'))
print(json.dumps(sorted(out)))
"""
        raw = self._run_ws_py(py_code, [self.workspace_path, payload])
        return json.loads(raw.strip() or "[]")

    def git_diff(self) -> str:
        py_code = """
import base64, os, subprocess, sys

ws = sys.argv[2]
env = dict(os.environ)
env['GIT_PAGER'] = 'cat'
git_base = ['git', '-c', f'safe.directory={ws}', '-C', ws]
chunks = []
d = subprocess.run(
    git_base + ['diff', '--no-color', '--no-ext-diff', '--no-textconv', '--binary', 'HEAD'],
    capture_output=True, env=env,
)
if d.returncode != 0:
    sys.stderr.buffer.write(d.stderr)
    sys.exit(d.returncode)
if d.stdout:
    chunks.append(d.stdout)
u = subprocess.run(
    git_base + ['ls-files', '--others', '--exclude-standard', '-z'],
    capture_output=True, env=env,
)
if u.returncode != 0:
    sys.stderr.buffer.write(u.stderr)
    sys.exit(u.returncode)
skip = ('__pycache__/', '.pytest_cache/')
for raw in u.stdout.split(b'\\x00'):
    if not raw:
        continue
    rel = raw.decode('utf-8', errors='replace')
    if any(s in rel for s in skip) or rel.endswith('.pyc'):
        continue
    nd = subprocess.run(
        git_base + ['diff', '--no-color', '--no-ext-diff', '--no-textconv', '--binary', '--no-index', '--', '/dev/null', rel],
        capture_output=True, env=env,
    )
    if nd.returncode not in (0, 1):
        sys.stderr.buffer.write(nd.stderr)
        sys.exit(nd.returncode)
    if nd.stdout:
        chunks.append(nd.stdout)
sys.stdout.buffer.write(base64.b64encode(b''.join(chunks)))
"""
        encoded = self._run_ws_py(py_code, [self.workspace_path])
        raw_patch = base64.b64decode(encoded.strip()) if encoded.strip() else b""
        try:
            return raw_patch.decode("utf-8")
        except UnicodeDecodeError:
            return raw_patch.decode("latin-1")

    def modified_files(self) -> list[str]:
        py_code = """
import json, os, subprocess, sys

ws = sys.argv[2]
env = dict(os.environ)
env['GIT_PAGER'] = 'cat'
git_base = ['git', '-c', f'safe.directory={ws}', '-C', ws]
files = set()
d = subprocess.run(git_base + ['diff', '--name-only', '-z', 'HEAD'], capture_output=True, env=env)
if d.returncode != 0:
    sys.stderr.buffer.write(d.stderr)
    sys.exit(d.returncode)
for raw in d.stdout.split(b'\\x00'):
    if raw:
        files.add(raw.decode('utf-8', errors='replace'))
u = subprocess.run(git_base + ['ls-files', '--others', '--exclude-standard', '-z'], capture_output=True, env=env)
if u.returncode != 0:
    sys.stderr.buffer.write(u.stderr)
    sys.exit(u.returncode)
skip = ('__pycache__/', '.pytest_cache/')
for raw in u.stdout.split(b'\\x00'):
    if not raw:
        continue
    rel = raw.decode('utf-8', errors='replace')
    if any(s in rel for s in skip) or rel.endswith('.pyc'):
        continue
    files.add(rel)
print(json.dumps(sorted(files)))
"""
        raw = self._run_ws_py(py_code, [self.workspace_path])
        return json.loads(raw.strip() or "[]")

    def apply_patch(self, patch_diff: str) -> CommandResult:
        ws = self.workspace_path
        if not patch_diff.strip():
            return CommandResult(exit_code=0, stdout="", stderr="", duration_ms=0)
        t0 = time.monotonic()
        py_code = """
import os, subprocess, sys

ws = sys.argv[2]
patch = sys.stdin.buffer.read()
git_base = ['git', '-c', f'safe.directory={ws}', '-C', ws]
chk = subprocess.run(git_base + ['apply', '--binary', '--whitespace=nowarn', '--check', '-'], input=patch, capture_output=True)
if chk.returncode != 0:
    sys.stdout.buffer.write(chk.stdout)
    sys.stderr.buffer.write(chk.stderr)
    sys.exit(chk.returncode)
ap = subprocess.run(git_base + ['apply', '--binary', '--whitespace=nowarn', '-'], input=patch, capture_output=True)
if ap.returncode != 0:
    sys.stdout.buffer.write(ap.stdout)
    sys.stderr.buffer.write(ap.stderr)
    sys.exit(ap.returncode)
for root, dirs, files in os.walk(ws):
    os.chown(root, 1000, 1000)
    for d in dirs:
        p = os.path.join(root, d)
        if not os.path.islink(p):
            os.chown(p, 1000, 1000)
    for f in files:
        p = os.path.join(root, f)
        if not os.path.islink(p):
            os.chown(p, 1000, 1000)
"""
        b64 = base64.b64encode(py_code.encode("utf-8")).decode("ascii")
        rc, out, err, timed_out = self._wsl_exec(
            ["python3", "-c", _EXEC_B64_LOADER, b64, ws],
            stdin_bytes=patch_diff.encode("utf-8"),
            timeout_sec=20,
        )
        duration_ms = int((time.monotonic() - t0) * 1000)
        return CommandResult(
            exit_code=rc,
            stdout=out,
            stderr=err,
            timed_out=timed_out,
            duration_ms=duration_ms,
        )

    def cleanup(self) -> None:
        if self._container_name:
            gone, detail = self._stop_persistent_container()
            if not gone:
                raise RuntimeError(f"Failed to clean up persistent Docker container: {detail}")
        if not self._ws_path:
            return
        ws = self._ws_path
        rc, _, err, timed_out = self._wsl_exec(["rm", "-rf", ws], timeout_sec=15)
        if rc == 0 and not timed_out:
            self._ws_path = None
            self._run_id = None
        else:
            # Keep _ws_path so callers can inspect or retry cleanup later.
            raise RuntimeError(f"Failed to clean up WSL2 workspace {ws} (rc={rc}, timeout={timed_out}): {err}")
