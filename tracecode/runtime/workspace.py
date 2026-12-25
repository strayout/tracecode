from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any

from tracecode.config import Settings
from tracecode.eval.harness import split_diff_sections
from tracecode.models import TaskSpec, utc_now_iso
from tracecode.runtime.permissions import is_secret_path
from tracecode.sandbox.base import is_safe_project_root, should_exclude_path, validate_rel_path
from tracecode.storage.base import validate_run_id

DEFAULT_OPENHARMONY_PATH = Path(r"E:\resume\01-求职\实战交付\harmony-doc-qa-local")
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


def _assert_inside_root(root: Path, rel: str) -> Path:
    """Resolve `root / rel` strictly inside `root`, rejecting symlinks/junctions and exclusions."""
    norm = validate_rel_path(rel)
    if is_secret_path(norm) or should_exclude_path(norm):
        raise PermissionError(f"Path touches forbidden/excluded location: {norm!r}")
    root_res = root.resolve()
    cur = root_res
    for part in norm.split("/"):
        cur = cur / part
        if cur.is_symlink():
            raise PermissionError(f"Symlink path rejected inside project root: {norm!r}")
    resolved = cur.resolve()
    if resolved == root_res or not resolved.is_relative_to(root_res):
        raise ValueError(f"Path escapes project root: {rel!r}")
    return resolved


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
        existing_before: set[str] = set()
        root_res = root.resolve()
        for rel in rel_paths:
            src = _assert_inside_root(root_res, rel)
            if src.is_file():
                existing_before.add(rel)
                dst = stage / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)

        for cmd in (
            ["init", "-q"],
            ["config", "user.email", "tracecode@local"],
            ["config", "user.name", "TraceCode"],
            ["config", "core.autocrlf", "false"],
            ["add", "-A"],
            ["commit", "-q", "--allow-empty", "-m", "stage_base"],
        ):
            subprocess.run(["git", "-C", str(stage), *cmd], check=True, capture_output=True)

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
            staged_file = stage / rel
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


class WorkspaceService:
    """Unified local project registry + safe staging apply & rollback service."""

    def __init__(self, repo, settings: Settings | None = None) -> None:
        self.repo = repo
        self.settings = settings

    def seed_default_projects(self) -> None:
        """Auto-register OpenHarmony RAG if present on this machine (read-only registration)."""
        if DEFAULT_OPENHARMONY_PATH.is_dir():
            existing = self.repo.get_project("openharmony-rag")
            if existing is None:
                self.repo.upsert_project(
                    {
                        "project_id": "openharmony-rag",
                        "name": "OpenHarmony RAG (harmony-doc-qa)",
                        "root_path": str(DEFAULT_OPENHARMONY_PATH.resolve()),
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
                    "is_git": (p / ".git").is_dir(),
                }
            )
        return out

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
        backup_manifest = root / BACKUP_ROOT_NAME / safe_id / "manifest.json"
        applied = False
        rolled_back = False
        if backup_manifest.is_file():
            meta = json.loads(backup_manifest.read_text(encoding="utf-8"))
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

    def apply_patch_to_project(self, run_id: str, *, target_root: str | Path | None = None) -> dict[str, Any]:
        safe_id, root, patch_diff = self._resolve_target_root(run_id, target_root)
        backup_dir = root / BACKUP_ROOT_NAME / safe_id
        files_backup = backup_dir / "files"
        manifest_path = backup_dir / "manifest.json"
        if manifest_path.is_file():
            existing_meta = json.loads(manifest_path.read_text(encoding="utf-8"))
            if existing_meta.get("applied") and not existing_meta.get("rolled_back"):
                raise RuntimeError("Patch is already applied; roll back first before re-applying.")

        rel_paths = _extract_patch_paths(patch_diff)
        ok, err, stage, modified, created, deleted = _stage_and_check_patch(root, patch_diff, rel_paths)
        if not ok or stage is None:
            raise RuntimeError(f"Patch cannot be applied cleanly: {err}")

        if manifest_path.is_file():
            # Preserve prior backup history under history/<id> instead of deleting.
            hist_dir = backup_dir / "history" / f"{uuid.uuid4().hex[:8]}"
            hist_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(manifest_path, hist_dir / "manifest.json")
            if files_backup.is_dir():
                shutil.copytree(files_backup, hist_dir / "files")
            shutil.rmtree(files_backup, ignore_errors=True)

        # Validate every target path BEFORE mutating disk.
        root_res = root.resolve()
        for rel in modified + created + deleted:
            _assert_inside_root(root_res, rel)

        try:
            files_backup.mkdir(parents=True, exist_ok=True)

            # 1. Byte-for-byte backup + pre/post SHA-256 hashes.
            pre_hashes: dict[str, str] = {}
            post_hashes: dict[str, str] = {}
            for rel in modified + deleted:
                src = _assert_inside_root(root_res, rel)
                dst = files_backup / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                pre_hashes[rel] = _sha256_file(src)
            for rel in modified + created:
                post_hashes[rel] = _sha256_file(stage / rel)

            manifest = {
                "run_id": safe_id,
                "applied_at": utc_now_iso(),
                "applied": False,
                "rolled_back": False,
                "modified_files": modified,
                "created_files": created,
                "deleted_files": deleted,
                "pre_sha256": pre_hashes,
                "post_sha256": post_hashes,
            }
            manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

            # 2. Apply staged outputs onto target root with rollback compensation on failure.
            written: list[str] = []
            removed: list[str] = []
            try:
                for rel in modified + created:
                    src = stage / rel
                    dst = _assert_inside_root(root_res, rel)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    written.append(rel)
                for rel in deleted:
                    dst = _assert_inside_root(root_res, rel)
                    if dst.is_file():
                        dst.unlink()
                        removed.append(rel)
            except Exception as apply_exc:
                # Compensate: restore backed-up files and delete newly created files.
                for rel in removed + [r for r in written if r in modified]:
                    bak = files_backup / rel
                    if bak.is_file():
                        dst = _assert_inside_root(root_res, rel)
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(bak, dst)
                for rel in [r for r in written if r in created]:
                    dst = _assert_inside_root(root_res, rel)
                    if dst.is_file():
                        dst.unlink()
                manifest["error"] = f"{type(apply_exc).__name__}: {apply_exc}"
                manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
                raise

            manifest["applied"] = True
            manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
            return {"status": "applied", "target_root": str(root), "backup_dir": str(backup_dir), **manifest}
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    def rollback_patch(self, run_id: str, *, target_root: str | Path | None = None) -> dict[str, Any]:
        safe_id, root, _patch_diff = self._resolve_target_root(run_id, target_root)
        root_res = root.resolve()
        backup_dir = root_res / BACKUP_ROOT_NAME / safe_id
        manifest_path = backup_dir / "manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"No backup manifest found for run {safe_id!r} in {root}")
        meta = json.loads(manifest_path.read_text(encoding="utf-8"))
        if meta.get("rolled_back") or not meta.get("applied", False):
            raise RuntimeError(f"Patch {safe_id!r} is not currently applied (already rolled back or incomplete).")

        files_backup = backup_dir / "files"
        mod_and_del = [validate_rel_path(r) for r in list(meta.get("modified_files", [])) + list(meta.get("deleted_files", []))]
        created_list = [validate_rel_path(r) for r in list(meta.get("created_files", []))]
        post_hashes: dict[str, str] = dict(meta.get("post_sha256") or {})

        # Pre-flight validation: ALL backups must exist, paths must be safe, and no user edits may be clobbered.
        for norm in mod_and_del:
            dst = _assert_inside_root(root_res, norm)
            bak = files_backup / norm
            if not bak.is_file() or bak.is_symlink():
                raise RuntimeError(f"Rollback aborted: backup file missing or unsafe for {norm!r}")
            if norm in post_hashes and norm in set(meta.get("modified_files", [])):
                if not dst.is_file() or _sha256_file(dst) != post_hashes[norm]:
                    raise RuntimeError(f"Rollback conflict: {norm!r} was modified since patch apply.")
        for norm in created_list:
            dst = _assert_inside_root(root_res, norm)
            if norm in post_hashes and dst.is_file() and _sha256_file(dst) != post_hashes[norm]:
                raise RuntimeError(f"Rollback conflict: created file {norm!r} was modified since patch apply.")

        restored: list[str] = []
        removed: list[str] = []
        for norm in mod_and_del:
            bak = files_backup / norm
            dst = _assert_inside_root(root_res, norm)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(bak, dst)
            restored.append(norm)
        for norm in created_list:
            dst = _assert_inside_root(root_res, norm)
            if dst.is_file():
                dst.unlink()
                removed.append(norm)

        meta["applied"] = False
        meta["rolled_back"] = True
        meta["rolled_back_at"] = utc_now_iso()
        manifest_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        return {
            "status": "rolled_back",
            "run_id": safe_id,
            "target_root": str(root),
            "restored_files": restored,
            "removed_files": removed,
        }
