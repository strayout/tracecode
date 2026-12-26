"""Verify transactional apply, rollback, and conflict refusal on a Git-initialized OpenHarmony RAG copy.

Safety: NEVER touches E:\\resume\\01-求职\\实战交付\\harmony-doc-qa-local!
Uses the archived real gpt-6.3-astra patch from demo_openharmony_rag.json ($0 API cost).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tracecode.config import load_settings
from tracecode.models import RunTrace, utc_now_iso
from tracecode.runtime.workspace import WorkspaceService
from tracecode.storage.sqlite_repo import SqliteTraceRepository

ROOT = Path(__file__).resolve().parent.parent
SRC_REPO = Path(r"E:\resume\01-求职\实战交付\harmony-doc-qa-local")
DEMO_TRACE = ROOT / "benchmarks" / "results" / "real_project_demo" / "demo_openharmony_rag.json"
OUT_JSON = ROOT / "benchmarks" / "results" / "real_project_demo" / "git_apply_rollback_proof.json"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git(cwd: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)
    return r.stdout.strip()


def main() -> int:
    if not SRC_REPO.is_dir():
        raise SystemExit(f"Source repo not found: {SRC_REPO}")
    if not DEMO_TRACE.is_file():
        raise SystemExit(f"Demo trace not found: {DEMO_TRACE}")

    orig_trace = RunTrace.model_validate_json(DEMO_TRACE.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="tracecode_git_oh_", ignore_cleanup_errors=True) as tmp:
        tmp_path = Path(tmp)
        repo_copy = tmp_path / "harmony_rag_git"
        shutil.copytree(
            SRC_REPO,
            repo_copy,
            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".tracecode_backups", ".env", "qa.db"),
        )
        _git(repo_copy, "init", "-q")
        _git(repo_copy, "config", "user.email", "verify@tracecode.local")
        _git(repo_copy, "config", "user.name", "TraceCode Verify")
        _git(repo_copy, "add", "-A")
        _git(repo_copy, "commit", "-q", "-m", "baseline")
        base_head = _git(repo_copy, "rev-parse", "HEAD")

        files = ("src/hybrid.py", "src/cache.py")
        pre_hashes = {f: _sha256(repo_copy / f) for f in files}

        settings = load_settings()
        repo_store = SqliteTraceRepository(tmp_path / "t.db", tmp_path / "runs")
        ws = WorkspaceService(repo_store, settings)
        ws.register_project(repo_copy, name="OH Git Copy", project_id="oh-git-proof")

        bound_trace = orig_trace.model_copy(
            update={
                "run_id": "oh_git_tx_proof",
                "source_repo_dir": str(repo_copy),
                "workspace_type": "local_project",
            }
        )
        repo_store.save_trace(bound_trace)

        # 1. Preview apply
        preview = ws.preview_apply("oh_git_tx_proof")
        assert preview["applicable"] is True, preview

        # 2. Transactional apply
        applied = ws.apply_patch_to_project("oh_git_tx_proof")
        assert applied["status"] == "applied"
        post_hashes = {f: _sha256(repo_copy / f) for f in files}
        assert all(post_hashes[f] != pre_hashes[f] for f in files)
        dirty_status = _git(repo_copy, "status", "--porcelain")

        # 3. Conflict refusal when user modifies applied file
        cache_path = repo_copy / "src/cache.py"
        applied_cache_bytes = cache_path.read_bytes()
        cache_path.write_bytes(applied_cache_bytes + b"\n# user edit\n")
        conflict_refused = False
        conflict_msg = ""
        try:
            ws.rollback_patch("oh_git_tx_proof")
        except Exception as exc:
            conflict_refused = True
            conflict_msg = f"{type(exc).__name__}: {exc}"
        assert conflict_refused, "Rollback must refuse to overwrite user post-apply edits!"
        assert b"# user edit" in cache_path.read_bytes()

        # 4. Restore post-apply exact bytes -> rollback succeeds byte-exact
        cache_path.write_bytes(applied_cache_bytes)
        rb = ws.rollback_patch("oh_git_tx_proof")
        assert rb["status"] == "rolled_back"
        restored_hashes = {f: _sha256(repo_copy / f) for f in files}
        assert restored_hashes == pre_hashes

        # 5. Double-rollback refused
        double_rb_refused = False
        try:
            ws.rollback_patch("oh_git_tx_proof")
        except Exception:
            double_rb_refused = True
        assert double_rb_refused

        # 6. Git working tree clean (ignoring .tracecode_backups if untracked)
        post_rb_tracked = _git(repo_copy, "diff", "--name-only")
        assert post_rb_tracked == "", f"Unexpected tracked diff after rollback: {post_rb_tracked}"

        proof = {
            "generated_at": utc_now_iso(),
            "source_patch_run_id": orig_trace.run_id,
            "is_git_repo": True,
            "base_commit": base_head,
            "files_verified": list(files),
            "preview_applicable": preview["applicable"],
            "git_dirty_after_apply": dirty_status.splitlines(),
            "pre_sha256": pre_hashes,
            "post_apply_sha256": post_hashes,
            "conflict_refused": conflict_refused,
            "conflict_error": conflict_msg,
            "post_rollback_sha256": restored_hashes,
            "rollback_byte_exact": restored_hashes == pre_hashes,
            "double_rollback_refused": double_rb_refused,
            "tracked_diff_after_rollback": post_rb_tracked,
        }
        OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps(proof, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(proof, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
