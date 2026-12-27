from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from tracecode.config import Settings
from tracecode.eval.harness import split_diff_sections
from tracecode.models import TaskSpec, utc_now_iso
from tracecode.runtime.permissions import is_secret_path
from tracecode.sandbox.base import (
    MAX_PACKAGED_FILE_BYTES,
    exclude_workspace_entry,
    is_safe_project_root,
    should_exclude_path,
    validate_rel_path,
)
from tracecode.storage.base import validate_run_id
from tracecode.sandbox.docker_wsl import verification_snapshot

def _default_seed_project_path() -> Path | None:
    raw = os.getenv("TRACECODE_DEFAULT_PROJECT_PATH", "").strip()
    return Path(raw) if raw else None


DEFAULT_OPENHARMONY_PATH: Path | None = _default_seed_project_path()
BACKUP_ROOT_NAME = ".tracecode_backups"


def _slugify(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip().lower()).strip("-_")
    return cleaned[:48] or f"proj-{uuid.uuid4().hex[:6]}"


def _extract_patch_paths(patch_diff: str) -> list[str]:
    """Return validated unique relative paths referenced in a unified git diff."""
    paths: list[str] = []
    seen: set[str] = set()
    for sec_paths, _sec_text in split_diff_sections(patch_diff):
        for p in sec_paths:
            if not p or p == "/dev/null":
                continue
            norm = validate_rel_path(p)
            if is_secret_path(norm) or should_exclude_path(norm):
                raise PermissionError(f"Patch touches forbidden/excluded path: {norm!r}")
            if norm not in seen:
                seen.add(norm)
                paths.append(norm)
    return paths


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_child(root: Path, rel: str) -> Path:
    """Check every component before accessing project files or private backups."""
    cur = root
    for part in validate_rel_path(rel).split("/"):
        if os.name == "nt" and (":" in part or part.endswith((" ", ".")) or Path(part).is_reserved()):
            raise PermissionError(f"Unsafe Windows path: {rel!r}")
        cur = cur / part
        try:
            info = cur.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise PermissionError(f"Symlink or junction rejected: {rel!r}")
    if cur == root or not cur.is_relative_to(root):
        raise ValueError(f"Path escapes project root: {rel!r}")
    return cur


def _assert_inside_root(root: Path, rel: str) -> Path:
    norm = validate_rel_path(rel)
    if is_secret_path(norm) or should_exclude_path(norm):
        raise PermissionError(f"Path touches forbidden/excluded location: {norm!r}")
    return _safe_child(root, norm)


def _digest(path: Path) -> str | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise RuntimeError(f"Expected a regular file: {path}")
    return _sha256_file(path)


def _check_state(root: Path, rel: str, expected: str | None, action: str) -> Path:
    path = _assert_inside_root(root, rel)
    if _digest(path) != expected:
        raise RuntimeError(f"{action} conflict: {rel!r} changed or its existence differs from the expected state.")
    return path


@contextmanager
def _project_lock(root: Path) -> Iterator[None]:
    """Serialize cooperating writers across runs and processes, releasing on close."""
    lock = _safe_child(root, f"{BACKUP_ROOT_NAME}/.lock")
    lock.parent.mkdir(exist_ok=True)
    with lock.open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Project is busy with another patch operation.") from exc
        yield


def _manifest_path(root: Path, safe_id: str) -> Path:
    return _safe_child(root, f"{BACKUP_ROOT_NAME}/{safe_id}/manifest.json")


def _save_manifest(path: Path, meta: dict[str, Any]) -> None:
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with stream:
            stream.write(json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(Path(stream.name), path)
    except BaseException:
        Path(stream.name).unlink(missing_ok=True)
        raise


def _load_manifest(path: Path, safe_id: str) -> dict[str, Any]:
    meta = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(meta, dict) or meta.get("run_id") != safe_id:
        raise ValueError("Invalid backup manifest: run ID mismatch.")
    if meta.get("pending") or meta.get("recovery_required"):
        raise RuntimeError(f"Unfinished patch operation requires manual recovery: {path}")
    return meta


def _check_backup(base: Path, rel: str, digest: str) -> Path:
    source = _safe_child(base, rel)
    if _digest(source) != digest:
        raise RuntimeError(f"Invalid backup: file missing or checksum mismatch for {rel!r}")
    return source


def _snapshot(root: Path, dest: Path, expected: dict[str, str], action: str) -> None:
    for rel, digest in expected.items():
        source = _check_state(root, rel, digest, action)
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        _check_backup(dest, rel, digest)


def _change_file(
    root: Path, rel: str, before: str | None, after: str | None, source: Path, action: str
) -> None:
    """Prepare a verified sibling file, then recheck the target immediately before publishing."""
    dst = _check_state(root, rel, before, action)
    if after is None:
        dst.unlink()
        return

    src = _safe_child(source, rel)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dst.parent, prefix=".tracecode-", delete=False) as stream:
        temp = Path(stream.name)
    try:
        shutil.copy2(src, temp)
        if _digest(temp) != after:
            raise RuntimeError(f"{action} source checksum mismatch: {rel!r}")
        _check_state(root, rel, before, action)
        if before is not None:
            os.replace(temp, dst)
        elif os.name == "nt":
            os.rename(temp, dst)  # Windows refuses to replace an existing destination.
        else:
            os.link(temp, dst)  # POSIX rename would clobber a concurrent creation.
    finally:
        temp.unlink(missing_ok=True)


def _commit_changes(
    root: Path,
    manifest: Path,
    previous: dict[str, Any],
    committed: dict[str, Any],
    *,
    source: Path,
    undo: Path,
    before: dict[str, str],
    after: dict[str, str],
    action: str,
) -> None:
    """Preflight all paths, publish each file atomically, and compensate in reverse order."""
    paths = list(dict.fromkeys([*after, *before]))
    for rel in paths:
        _check_state(root, rel, before.get(rel), action)
        if rel in before:
            _check_backup(undo, rel, before[rel])
    pending = {**previous, "pending": action, "undo_dir": undo.name}
    _save_manifest(manifest, pending)
    completed: list[str] = []
    try:
        for rel in paths:
            _change_file(root, rel, before.get(rel), after.get(rel), source, action)
            completed.append(rel)
        for rel in paths:
            _check_state(root, rel, after.get(rel), action)
        _save_manifest(manifest, committed)
    except Exception as exc:
        failures = []
        for rel in reversed(completed):
            try:
                _change_file(root, rel, after.get(rel), before.get(rel), undo, "Compensation")
            except Exception as undo_exc:
                failures.append(f"{rel}: {undo_exc}")
        failed = {**previous, "error": f"{type(exc).__name__}: {exc}"}
        if failures:
            failed.update(recovery_required=failures, undo_dir=undo.name)
        try:
            _save_manifest(manifest, failed)
        except OSError as save_exc:
            failures.append(str(save_exc))
        if failures:
            raise RuntimeError(f"{action} failed. Manual recovery required at {manifest}: {failures}") from exc
        if isinstance(exc, OSError):
            raise RuntimeError(f"{action} failed: {exc}") from exc
        raise


def _check_git_baseline(stage: Path, patch_diff: str) -> str:
    """Git apply can accept stale files if an edit occurred outside the diff context."""
    indexed = subprocess.run(
        ["git", "-C", str(stage), "ls-files", "--stage", "-z"], check=True, capture_output=True
    ).stdout
    blobs = {}
    for entry in indexed.split(b"\0"):
        if entry:
            info, path = entry.split(b"\t", 1)
            blobs[path.decode("utf-8")] = info.split()[1].decode("ascii")
    for paths, section in split_diff_sections(patch_diff):
        match = re.search(r"^index ([0-9a-f]+)\.\.", section, re.MULTILINE)
        if paths and match and match[1].strip("0"):
            rel = validate_rel_path(paths[0])
            if not blobs.get(rel, "").startswith(match[1]):
                return f"Apply conflict: {rel!r} differs from the patch baseline."
    return ""


def _stage_and_check_patch(
    root: Path,
    patch_diff: str,
    rel_paths: list[str],
) -> tuple[bool, str, Path | None, list[str], list[str], list[str]]:
    """Stage referenced files into a temp git dir and test/apply patch safely.

    Returns (ok, error_msg, staging_dir_or_None, existing_files, created_files, deleted_files).
    Caller MUST remove staging_dir if not None.
    """
    if not patch_diff.strip() or not rel_paths:
        return False, "Empty patch diff.", None, [], [], []

    stage = Path(tempfile.mkdtemp(prefix="tracecode_apply_"))
    try:
        existing_before: dict[str, str] = {}
        root_res = root.resolve()
        for rel in rel_paths:
            src = _assert_inside_root(root_res, rel)
            if src.is_file():
                dst = stage / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                existing_before[rel] = _sha256_file(dst)

        for cmd in (
            ["init", "-q"],
            ["config", "core.autocrlf", "false"],
            ["add", "-f", "-A"],
        ):
            subprocess.run(["git", "-C", str(stage), *cmd], check=True, capture_output=True)

        err = _check_git_baseline(stage, patch_diff)
        if err:
            shutil.rmtree(stage, ignore_errors=True)
            return False, err, None, sorted(existing_before), [], []
        patch_bytes = patch_diff.encode("utf-8")
        chk = subprocess.run(
            ["git", "-C", str(stage), "apply", "--binary", "--whitespace=nowarn", "--check", "-"],
            input=patch_bytes,
            capture_output=True,
        )
        if chk.returncode != 0:
            err = chk.stderr.decode("utf-8", errors="replace").strip()
            shutil.rmtree(stage, ignore_errors=True)
            return False, err or "Patch check failed.", None, sorted(existing_before), [], []

        ap = subprocess.run(
            ["git", "-C", str(stage), "apply", "--binary", "--whitespace=nowarn", "-"],
            input=patch_bytes,
            capture_output=True,
        )
        if ap.returncode != 0:
            err = ap.stderr.decode("utf-8", errors="replace").strip()
            shutil.rmtree(stage, ignore_errors=True)
            return False, err or "Patch apply failed in staging.", None, sorted(existing_before), [], []

        created: list[str] = []
        deleted: list[str] = []
        modified: list[str] = []
        for rel in rel_paths:
            if _digest(_assert_inside_root(root_res, rel)) != existing_before.get(rel):
                shutil.rmtree(stage, ignore_errors=True)
                return False, f"Apply conflict: {rel!r} changed during staging.", None, [], [], []
            staged_file = _assert_inside_root(stage, rel)
            existed = rel in existing_before
            if (not existed) and staged_file.is_file():
                created.append(rel)
            elif existed and (not staged_file.is_file()):
                deleted.append(rel)
            elif existed and staged_file.is_file():
                modified.append(rel)

        return True, "", stage, sorted(modified), sorted(created), sorted(deleted)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def build_local_project_task(
    project: dict[str, Any],
    prompt: str,
    *,
    test_cmd: str | None = None,
    title: str | None = None,
) -> TaskSpec:
    """Create a TaskSpec targeting a real local project workspace."""
    pid = str(project["project_id"])
    cmd = (test_cmd or project.get("default_test_cmd") or "pytest -q").strip()
    visible_hints = [cmd] if cmd else ["pytest -q"]
    short_title = title or (prompt.strip().splitlines()[0][:80] if prompt.strip() else "Local project task")
    return TaskSpec(
        task_id=f"proj:{pid}",
        title=short_title,
        description=prompt.strip(),
        repo_dir=str(Path(project["root_path"]).resolve()),
        visible_tests=visible_hints,
        hidden_tests_dir="",
        target_files=[],
        category="workspace",
        difficulty="real",
        allow_test_edits_in_sandbox=False,
    )


def _detect_git_branch(root: Path) -> str:
    if not (root / ".git").exists():
        return ""
    try:
        res = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except Exception:
        pass
    head_file = root / ".git" / "HEAD"
    if head_file.is_file():
        try:
            raw = head_file.read_text(encoding="utf-8", errors="replace").strip()
            if raw.startswith("ref: refs/heads/"):
                return raw[len("ref: refs/heads/") :]
            return raw[:12]
        except OSError:
            pass
    return ""


class WorkspaceService:
    """Unified local project registry + safe staging apply & rollback service."""

    def __init__(self, repo, settings: Settings | None = None) -> None:
        self.repo = repo
        self.settings = settings

    def seed_default_projects(self) -> None:
        """Auto-register an optional default project configured via TRACECODE_DEFAULT_PROJECT_PATH."""
        seed_path = DEFAULT_OPENHARMONY_PATH or _default_seed_project_path()
        if seed_path is not None and seed_path.is_dir():
            existing = self.repo.get_project("openharmony-rag")
            if existing is None:
                self.repo.upsert_project(
                    {
                        "project_id": "openharmony-rag",
                        "name": seed_path.name,
                        "root_path": str(seed_path.resolve()),
                        "default_test_cmd": "tests/test_rag.py",
                    }
                )

    def register_project(
        self,
        root_path: str | Path,
        *,
        name: str | None = None,
        default_test_cmd: str = "pytest -q",
        project_id: str | None = None,
    ) -> dict[str, Any]:
        p = Path(root_path).resolve()
        if not is_safe_project_root(p):
            raise ValueError(f"Unsafe or non-existent project directory rejected: {root_path!r}")
        display_name = (name or p.name).strip()
        pid = project_id or f"{_slugify(display_name)}-{uuid.uuid4().hex[:6]}"
        return self.repo.upsert_project(
            {
                "project_id": pid,
                "name": display_name,
                "root_path": str(p),
                "default_test_cmd": (default_test_cmd or "pytest -q").strip(),
            }
        )

    def list_projects(self) -> list[dict[str, Any]]:
        out = []
        for proj in self.repo.list_projects():
            p = Path(proj["root_path"])
            out.append(
                {
                    **proj,
                    "exists": p.is_dir(),
                    "is_git": (p / ".git").exists(),
                }
            )
        return out

    def list_project_tree(self, project_id: str, *, max_entries: int = 300) -> dict[str, Any]:
        proj = self.repo.get_project(project_id)
        if proj is None:
            raise KeyError(f"Project not found: {project_id!r}")
        root = Path(proj["root_path"]).resolve()
        if not is_safe_project_root(root):
            raise ValueError(f"Project root is unsafe or missing: {root}")
        limit = max(1, min(int(max_entries), 2000))
        entries: list[dict[str, Any]] = []

        for dirpath, dirs, files in os.walk(root, followlinks=False):
            cur = Path(dirpath)
            kept_dirs: list[str] = []
            for d in sorted(dirs):
                full_d = cur / d
                try:
                    if exclude_workspace_entry(full_d):
                        continue
                    resolved_d = full_d.resolve()
                except OSError:
                    continue
                rel_d = full_d.relative_to(root).as_posix()
                if should_exclude_path(rel_d):
                    continue
                if not resolved_d.is_relative_to(root):
                    continue
                kept_dirs.append(d)
                if len(entries) < limit:
                    entries.append({"path": rel_d, "type": "dir", "size_bytes": 0})
            dirs[:] = kept_dirs

            for fname in sorted(files):
                if len(entries) >= limit:
                    break
                full_f = cur / fname
                try:
                    if exclude_workspace_entry(full_f):
                        continue
                    resolved_f = full_f.resolve()
                except OSError:
                    continue
                rel_f = full_f.relative_to(root).as_posix()
                if is_secret_path(rel_f) or should_exclude_path(rel_f):
                    continue
                if not resolved_f.is_relative_to(root):
                    continue
                try:
                    sz = full_f.stat().st_size
                except OSError:
                    continue
                entries.append({"path": rel_f, "type": "file", "size_bytes": int(sz)})

            if len(entries) >= limit:
                break

        is_git = (root / ".git").exists()
        return {
            "project_id": str(proj["project_id"]),
            "name": str(proj["name"]),
            "root_path": str(root),
            "is_git": is_git,
            "git_branch": _detect_git_branch(root) if is_git else "",
            "entries": entries,
        }

    def read_project_file(
        self,
        project_id: str,
        rel_path: str,
        *,
        start_line: int = 1,
        end_line: int = 400,
    ) -> dict[str, Any]:
        proj = self.repo.get_project(project_id)
        if proj is None:
            raise KeyError(f"Project not found: {project_id!r}")
        root = Path(proj["root_path"]).resolve()
        if not is_safe_project_root(root):
            raise ValueError(f"Project root is unsafe or missing: {root}")
        norm = validate_rel_path(rel_path)
        target = _assert_inside_root(root, norm)
        if not target.is_file():
            raise FileNotFoundError(f"File not found: {norm!r}")
        if target.stat().st_size > MAX_PACKAGED_FILE_BYTES:
            raise ValueError(f"File exceeds {MAX_PACKAGED_FILE_BYTES} byte preview limit: {norm!r}")
        text = target.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        total = len(lines)
        lo = max(1, int(start_line))
        hi = max(lo, int(end_line))
        hi = min(hi, lo + 999)
        if total == 0:
            return {
                "path": norm,
                "start_line": 1,
                "end_line": 0,
                "total_lines": 0,
                "content": "",
            }
        if lo > total:
            return {
                "path": norm,
                "start_line": lo,
                "end_line": total,
                "total_lines": total,
                "content": "",
            }
        eff_end = min(hi, total)
        return {
            "path": norm,
            "start_line": lo,
            "end_line": eff_end,
            "total_lines": total,
            "content": "\n".join(lines[lo - 1 : eff_end]),
        }

    def _resolve_target_root(self, run_id: str, override_root: str | Path | None = None) -> tuple[str, Path, str]:
        loaded = self.repo.load_full_run(run_id)
        if loaded is None:
            raise KeyError(f"Run not found: {run_id!r}")
        trace, _ = loaded
        root_str = str(override_root) if override_root else (trace.source_repo_dir or "")
        if not root_str:
            raise ValueError(f"Run {run_id!r} has no associated local source_repo_dir.")
        root = Path(root_str).resolve()
        if not is_safe_project_root(root):
            raise ValueError(f"Target project root is unsafe or missing: {root}")
        return validate_run_id(run_id), root, trace.patch_diff

    def preview_apply(self, run_id: str, *, target_root: str | Path | None = None) -> dict[str, Any]:
        safe_id, root, patch_diff = self._resolve_target_root(run_id, target_root)
        rel_paths = _extract_patch_paths(patch_diff)
        ok, err, stage, modified, created, deleted = _stage_and_check_patch(root, patch_diff, rel_paths)
        if stage is not None:
            shutil.rmtree(stage, ignore_errors=True)
        backup_manifest = _manifest_path(root, safe_id)
        applied = False
        rolled_back = False
        if backup_manifest.is_file():
            meta = json.loads(backup_manifest.read_text(encoding="utf-8"))
            if not isinstance(meta, dict) or meta.get("run_id") != safe_id:
                raise ValueError("Invalid backup manifest: run ID mismatch.")
            if meta.get("pending") or meta.get("recovery_required"):
                ok, err = False, f"Unfinished patch operation requires manual recovery: {backup_manifest}"
            applied = bool(meta.get("applied", False))
            rolled_back = bool(meta.get("rolled_back", False))
        return {
            "run_id": safe_id,
            "target_root": str(root),
            "applicable": ok,
            "error": err,
            "modified_files": modified,
            "created_files": created,
            "deleted_files": deleted,
            "applied": applied,
            "rolled_back": rolled_back,
        }

    def apply_patch_to_project(
        self, run_id: str, *, target_root: str | Path | None = None,
        precondition: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        safe_id, root, patch_diff = self._resolve_target_root(run_id, target_root)
        with _project_lock(root):
            manifest_path = _manifest_path(root, safe_id)
            backup_dir = manifest_path.parent
            files_backup = _safe_child(backup_dir, "files")
            if manifest_path.is_file():
                previous = _load_manifest(manifest_path, safe_id)
                if previous.get("applied") and not previous.get("rolled_back"):
                    raise RuntimeError("Patch is already applied; roll back first before re-applying.")

            paths = _extract_patch_paths(patch_diff)
            baseline = {rel: _digest(_assert_inside_root(root, rel)) for rel in paths}
            ok, err, stage, modified, created, deleted = _stage_and_check_patch(root, patch_diff, paths)
            if not ok or stage is None:
                raise RuntimeError(f"Patch cannot be applied cleanly: {err}")

            try:
                for rel, digest in baseline.items():
                    _check_state(root, rel, digest, "Apply")
                # A clean git apply can still be stale if a test or a dependency
                # changed since the verification. Compare under the writer lock.
                if precondition is not None:
                    if hashlib.sha256(patch_diff.encode()).hexdigest() != precondition.get("patch_sha256"):
                        raise RuntimeError("Patch changed since verification. Verify it again before applying.")
                    current = hashlib.sha256(verification_snapshot(root)).hexdigest()
                    if current != precondition.get("snapshot_sha256"):
                        raise RuntimeError("Project changed since verification. Verify it again before applying.")
                pre = {rel: digest for rel, digest in baseline.items() if digest is not None}
                post = {rel: _sha256_file(stage / rel) for rel in modified + created}
                if set(pre) != set(modified + deleted) or set(paths) != pre.keys() | post.keys():
                    raise RuntimeError("Apply conflict: staged paths differ from the project snapshot.")

                backup_dir.mkdir(exist_ok=True)
                with tempfile.TemporaryDirectory(dir=backup_dir) as temp:
                    fresh = Path(temp) / "files"
                    fresh.mkdir()
                    _snapshot(root, fresh, pre, "Apply")
                    if manifest_path.exists() or files_backup.exists():
                        history = _safe_child(backup_dir, f"history/{uuid.uuid4().hex}")
                        history.mkdir(parents=True)
                        if manifest_path.exists():
                            shutil.copy2(manifest_path, history / "manifest.json")
                        if files_backup.exists():
                            files_backup.rename(history / "files")
                    fresh.rename(files_backup)

                manifest = {
                    "run_id": safe_id,
                    "applied_at": utc_now_iso(),
                    "applied": False,
                    "rolled_back": False,
                    "modified_files": modified,
                    "created_files": created,
                    "deleted_files": deleted,
                    "pre_sha256": pre,
                    "post_sha256": post,
                    "apply_precondition": precondition,
                }
                committed = {**manifest, "applied": True}
                _commit_changes(
                    root, manifest_path, manifest, committed,
                    source=stage, undo=files_backup, before=pre, after=post, action="Apply",
                )
                return {"status": "applied", "target_root": str(root), "backup_dir": str(backup_dir), **committed}
            finally:
                shutil.rmtree(stage, ignore_errors=True)

    def rollback_patch(self, run_id: str, *, target_root: str | Path | None = None) -> dict[str, Any]:
        safe_id, root, patch_diff = self._resolve_target_root(run_id, target_root)
        with _project_lock(root):
            manifest_path = _manifest_path(root, safe_id)
            if not manifest_path.is_file():
                raise FileNotFoundError(f"No backup manifest found for run {safe_id!r} in {root}")
            meta = _load_manifest(manifest_path, safe_id)
            if meta.get("rolled_back") or not meta.get("applied", False):
                raise RuntimeError(f"Patch {safe_id!r} is not currently applied (already rolled back or incomplete).")

            modified = meta.get("modified_files")
            created = meta.get("created_files")
            deleted = meta.get("deleted_files")
            if not all(isinstance(group, list) and all(isinstance(p, str) for p in group)
                       for group in (modified, created, deleted)):
                raise RuntimeError("Invalid backup manifest: file lists missing or malformed.")
            paths = modified + created + deleted
            if len(paths) != len(set(paths)) or set(paths) != set(_extract_patch_paths(patch_diff)):
                raise RuntimeError("Invalid backup manifest: paths differ from the run patch.")
            pre, post = meta.get("pre_sha256"), meta.get("post_sha256")
            for hashes, expected in ((pre, modified + deleted), (post, modified + created)):
                if not isinstance(hashes, dict) or set(hashes) != set(expected) or not all(
                    isinstance(h, str) and re.fullmatch("[0-9a-f]{64}", h) for h in hashes.values()
                ):
                    raise RuntimeError("Invalid backup manifest: incomplete or malformed checksums.")

            files_backup = _safe_child(manifest_path.parent, "files")
            for rel, digest in pre.items():
                _check_backup(files_backup, rel, digest)

            undo = Path(tempfile.mkdtemp(prefix="rollback-", dir=manifest_path.parent))
            try:
                _snapshot(root, undo, post, "Rollback")
                committed = {**meta, "applied": False, "rolled_back": True, "rolled_back_at": utc_now_iso()}
                committed.pop("error", None)
                _commit_changes(
                    root, manifest_path, meta, committed,
                    source=files_backup, undo=undo, before=post, after=pre, action="Rollback",
                )
            finally:
                # Keep the post-apply snapshot if compensation or manifest publication failed.
                current = json.loads(manifest_path.read_text(encoding="utf-8"))
                if current.get("undo_dir") != undo.name:
                    shutil.rmtree(undo, ignore_errors=True)
            return {
                "status": "rolled_back",
                "run_id": safe_id,
                "target_root": str(root),
                "restored_files": modified + deleted,
                "removed_files": created,
            }
