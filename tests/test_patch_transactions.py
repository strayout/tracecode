from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from tracecode.runtime import workspace as ws
from tracecode.sandbox.local_temp import LocalTempSandbox


RUN = "transaction-1"
PATCH = """diff --git a/a.txt b/a.txt
--- a/a.txt
+++ b/a.txt
@@ -1 +1 @@
-old a
+new a
diff --git a/b.txt b/b.txt
--- a/b.txt
+++ b/b.txt
@@ -1 +1 @@
-old b
+new b
diff --git a/nested/new.txt b/nested/new.txt
new file mode 100644
--- /dev/null
+++ b/nested/new.txt
@@ -0,0 +1 @@
+added
diff --git a/z.txt b/z.txt
deleted file mode 100644
--- a/z.txt
+++ /dev/null
@@ -1 +0,0 @@
-removed
"""
BEFORE = {"a.txt": b"old a\n", "b.txt": b"old b\n", "z.txt": b"removed\n"}
AFTER = {"a.txt": b"new a\n", "b.txt": b"new b\n", "nested/new.txt": b"added\n"}


def _files(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if ws.BACKUP_ROOT_NAME not in p.parts and p.is_file()
    }


def _service(root: Path, patch: str) -> ws.WorkspaceService:
    trace = SimpleNamespace(source_repo_dir=str(root), patch_diff=patch)
    return ws.WorkspaceService(SimpleNamespace(load_full_run=lambda run: (trace, None)))


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    for rel, data in BEFORE.items():
        (root / rel).write_bytes(data)
    return _service(root, PATCH), root, root / ws.BACKUP_ROOT_NAME / RUN / "manifest.json"


def test_mixed_operations_and_backup_history(project):
    service, root, manifest = project
    assert service.preview_apply(RUN)["applicable"]
    assert not manifest.parent.parent.exists()
    service.apply_patch_to_project(RUN)
    assert _files(root) == AFTER
    assert service.rollback_patch(RUN)["removed_files"] == ["nested/new.txt"]
    assert _files(root) == BEFORE
    service.apply_patch_to_project(RUN)
    [archived] = (manifest.parent / "history").iterdir()
    assert json.loads((archived / "manifest.json").read_bytes())["rolled_back"]
    assert _files_from_backup(archived) == BEFORE
    service.rollback_patch(RUN)
    assert _files(root) == BEFORE


def _files_from_backup(directory: Path):
    return {rel: (directory / "files" / rel).read_bytes() for rel in BEFORE}


@pytest.mark.parametrize("rel", ["z.txt", "nested/new.txt", "a.txt"])
def test_rollback_rejects_changed_existence_and_edits(project, rel):
    service, root, manifest = project
    service.apply_patch_to_project(RUN)
    if rel == "nested/new.txt":
        (root / rel).unlink()
    else:
        (root / rel).write_bytes(b"editor change\n")
    original = _files(root)
    with pytest.raises(RuntimeError, match="Rollback conflict"):
        service.rollback_patch(RUN)
    assert _files(root) == original
    assert json.loads(manifest.read_bytes())["applied"]


@pytest.mark.parametrize("damage", ["bytes", "missing", "pre_sha256", "post_sha256", "path"])
def test_corrupt_backups_rejected_before_first_write(project, damage):
    service, root, manifest = project
    service.apply_patch_to_project(RUN)
    backup = manifest.parent / "files" / "z.txt"
    if damage == "bytes":
        backup.write_bytes(b"corrupt\n")
    elif damage == "missing":
        backup.unlink()
    else:
        meta = json.loads(manifest.read_bytes())
        if damage == "path":
            meta["created_files"].append("unrelated.txt")
        else:
            del meta[damage]["b.txt"]
        manifest.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(RuntimeError, match="backup"):
        service.rollback_patch(RUN)
    assert _files(root) == AFTER


@pytest.mark.parametrize("rollback", [False, True])
@pytest.mark.parametrize("target", ["b.txt", "manifest.json", "unlink"])
def test_partial_write_failure_compensates_and_allows_retry(project, monkeypatch, rollback, target):
    service, root, manifest = project
    if rollback:
        service.apply_patch_to_project(RUN)
    operation = service.rollback_patch if rollback else service.apply_patch_to_project
    original_replace, original_unlink = ws.os.replace, Path.unlink
    manifest_writes = 0

    def replace(src, dst):
        nonlocal manifest_writes
        if dst == manifest:
            manifest_writes += 1
        if (target == "manifest.json" and dst == manifest and manifest_writes == 2) or dst == root / target:
            raise OSError("injected replacement failure")
        original_replace(src, dst)

    def unlink(path, *args, **kwargs):
        if target == "unlink" and path == root / ("nested/new.txt" if rollback else "z.txt"):
            raise OSError("injected delete failure")
        original_unlink(path, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(ws.os, "replace", replace)
        m.setattr(Path, "unlink", unlink)
        with pytest.raises(RuntimeError, match="injected"):
            operation(RUN)
    assert _files(root) == (AFTER if rollback else BEFORE)
    meta = json.loads(manifest.read_bytes())
    assert meta["applied"] is rollback and "pending" not in meta
    assert _files_from_backup(manifest.parent) == BEFORE
    operation(RUN)
    assert _files(root) == (BEFORE if rollback else AFTER)


@pytest.mark.parametrize("rel", ["a.txt", "nested/new.txt"])
def test_editor_change_after_staging_aborts_without_writes(project, monkeypatch, rel):
    service, root, _ = project
    original = ws._stage_and_check_patch

    def stage(*args):
        result = original(*args)
        (root / rel).parent.mkdir(exist_ok=True)
        (root / rel).write_bytes(b"edited\n")
        return result

    monkeypatch.setattr(ws, "_stage_and_check_patch", stage)
    with pytest.raises(RuntimeError, match="Apply conflict"):
        service.apply_patch_to_project(RUN)
    assert _files(root) == {**BEFORE, rel: b"edited\n"}


@pytest.mark.parametrize("rollback", [False, True])
def test_recheck_after_copy_preserves_editor_change(project, monkeypatch, rollback):
    service, root, manifest = project
    if rollback:
        service.apply_patch_to_project(RUN)
    original = ws.shutil.copy2

    def copy(src, dst, *args, **kwargs):
        result = original(src, dst, *args, **kwargs)
        if Path(src).name == "b.txt" and Path(dst).parent == root:
            (root / "b.txt").write_bytes(b"editor change\n")
        return result

    monkeypatch.setattr(ws.shutil, "copy2", copy)
    with pytest.raises(RuntimeError, match="conflict"):
        (service.rollback_patch if rollback else service.apply_patch_to_project)(RUN)
    assert _files(root) == {**(AFTER if rollback else BEFORE), "b.txt": b"editor change\n"}
    assert json.loads(manifest.read_bytes())["applied"] is rollback


def test_compensation_does_not_overwrite_user_edits_or_discard_recovery_files(project, monkeypatch):
    service, root, manifest = project
    service.apply_patch_to_project(RUN)
    original = ws.os.replace

    def replace(src, dst):
        if dst == root / "b.txt":
            (root / "a.txt").write_bytes(b"editor change\n")
            raise OSError("injected failure")
        original(src, dst)

    monkeypatch.setattr(ws.os, "replace", replace)
    with pytest.raises(RuntimeError, match="Manual recovery"):
        service.rollback_patch(RUN)
    assert _files(root) == {**AFTER, "a.txt": b"editor change\n"}
    meta = json.loads(manifest.read_bytes())
    assert meta["recovery_required"]
    assert (manifest.parent / meta["undo_dir"] / "a.txt").read_bytes() == AFTER["a.txt"]
    assert not service.preview_apply(RUN)["applicable"]
    with pytest.raises(RuntimeError, match="manual recovery"):
        service.rollback_patch(RUN)


def test_competing_writer_cannot_modify_project(project):
    service, root, _ = project
    with ws._project_lock(root):
        with pytest.raises(RuntimeError, match="busy"):
            service.apply_patch_to_project(RUN)
    assert _files(root) == BEFORE
    service.apply_patch_to_project(RUN)
    assert _files(root) == AFTER


def test_git_patch_rejects_stale_changes_outside_hunk(project):
    _, root, _ = project
    path = root / "a.txt"
    old = "first\n2\n3\n4\n5\n6\n7\nlast\n"
    path.write_bytes(old.encode())
    sandbox = LocalTempSandbox()
    try:
        sandbox.prepare_workspace(root, RUN)
        sandbox.write_file("a.txt", old.replace("first", "changed"))
        patch = sandbox.git_diff()
    finally:
        sandbox.cleanup()
    service = _service(root, patch)
    assert service.preview_apply(RUN)["applicable"]
    edited = old.replace("last", "editor").encode()
    path.write_bytes(edited)
    assert not service.preview_apply(RUN)["applicable"]
    with pytest.raises(RuntimeError, match="baseline"):
        service.apply_patch_to_project(RUN)
    assert path.read_bytes() == edited


def test_partial_copy_never_truncates_live_file(project, monkeypatch):
    service, root, manifest = project
    original = ws.shutil.copy2

    def copy(src, dst, *args, **kwargs):
        if Path(src).name == "b.txt" and Path(dst).parent == root:
            Path(dst).write_bytes(b"truncated")
            raise OSError("out of disk space")
        return original(src, dst, *args, **kwargs)

    monkeypatch.setattr(ws.shutil, "copy2", copy)
    with pytest.raises(RuntimeError, match="disk space"):
        service.apply_patch_to_project(RUN)
    assert _files(root) == BEFORE
    assert not json.loads(manifest.read_bytes())["applied"]


def test_linked_backup_directory_is_rejected(project, tmp_path):
    service, root, manifest = project
    service.apply_patch_to_project(RUN)
    backup = manifest.parent / "files"
    moved = tmp_path / "external"
    backup.rename(moved)
    if os.name == "nt":
        # Junctions exercise Windows reparse points without requiring symlink privileges.
        import _winapi

        _winapi.CreateJunction(str(moved), str(backup))
    else:
        backup.symlink_to(moved, target_is_directory=True)
    with pytest.raises(PermissionError, match="Symlink"):
        service.rollback_patch(RUN)
    assert _files(root) == AFTER


def test_unfinished_operation_blocks_further_writes(project):
    service, root, manifest = project
    service.apply_patch_to_project(RUN)
    meta = json.loads(manifest.read_bytes())
    meta["pending"] = "Rollback"
    manifest.write_text(json.dumps(meta), encoding="utf-8")
    for operation in (service.apply_patch_to_project, service.rollback_patch):
        with pytest.raises(RuntimeError, match="manual recovery"):
            operation(RUN)
    assert _files(root) == AFTER
