from __future__ import annotations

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
from tracecode.sandbox.base import is_safe_project_root, validate_rel_path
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
            if is_secret_path(norm):
                raise PermissionError(f"Patch touches forbidden secret file: {norm!r}")
            if norm not in seen:
                seen.add(norm)
                paths.append(norm)
    return paths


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
        for rel in rel_paths:
            src = (root / rel).resolve()
            if not str(src).startswith(str(root.resolve())):
                raise ValueError(f"Path escapes project root: {rel!r}")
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
        rel_paths = _extract_patch_paths(patch_diff)
        ok, err, stage, modified, created, deleted = _stage_and_check_patch(root, patch_diff, rel_paths)
        if not ok or stage is None:
            raise RuntimeError(f"Patch cannot be applied cleanly: {err}")

        backup_dir = root / BACKUP_ROOT_NAME / safe_id
        files_backup = backup_dir / "files"
        try:
            if backup_dir.exists():
                shutil.rmtree(backup_dir)
            files_backup.mkdir(parents=True, exist_ok=True)

            # 1. Byte-for-byte backup of every existing modified/deleted file.
            for rel in modified + deleted:
                src = root / rel
                dst = files_backup / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)

            manifest = {
                "run_id": safe_id,
                "applied_at": utc_now_iso(),
                "applied": True,
                "rolled_back": False,
                "modified_files": modified,
                "created_files": created,
                "deleted_files": deleted,
            }
            (backup_dir / "manifest.json").write_text(
                json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
            )

            # 2. Apply staged outputs onto target root.
            for rel in modified + created:
                src = stage / rel
                dst = root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            for rel in deleted:
                dst = root / rel
                if dst.is_file():
                    dst.unlink()
            return {"status": "applied", "target_root": str(root), "backup_dir": str(backup_dir), **manifest}
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    def rollback_patch(self, run_id: str, *, target_root: str | Path | None = None) -> dict[str, Any]:
        safe_id, root, _patch_diff = self._resolve_target_root(run_id, target_root)
        backup_dir = root / BACKUP_ROOT_NAME / safe_id
        manifest_path = backup_dir / "manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"No backup manifest found for run {safe_id!r} in {root}")
        meta = json.loads(manifest_path.read_text(encoding="utf-8"))
        files_backup = backup_dir / "files"

        restored: list[str] = []
        removed: list[str] = []
        for rel in list(meta.get("modified_files", [])) + list(meta.get("deleted_files", [])):
            norm = validate_rel_path(rel)
            bak = files_backup / norm
            dst = root / norm
            if bak.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(bak, dst)
                restored.append(norm)
        for rel in list(meta.get("created_files", [])):
            norm = validate_rel_path(rel)
            dst = root / norm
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
