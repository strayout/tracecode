from __future__ import annotations

import hashlib
import io
import os
import sys
import tarfile
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from tracecode.config import Settings
from tracecode.eval.verification import TestEvidence as Evidence, _probe, compare_tests, pytest_target, verify_patch
from tracecode.models import RunStatus, RunTrace
from tracecode.sandbox.base import CommandResult
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox, _tar_directory_bytes
from tracecode.sandbox.local_temp import LocalTempSandbox
from tracecode.server.app import create_app


PATCH = """diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -1 +1 @@
-VALUE = 1
+VALUE = 2
"""


def _project(tmp_path: Path) -> Path:
    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_bytes(b"VALUE = 1\n")
    (src / "test_app.py").write_bytes(
        b"from app import VALUE\ndef test_fix(): assert VALUE == 2\ndef test_keep(): assert VALUE > 0\n"
    )
    return src


def _trace(src: Path, pid: str = "p") -> RunTrace:
    return RunTrace(run_id="verify-case", task_id=f"proj:{pid}", workspace_type="local_project",
                    source_repo_dir=str(src), status=RunStatus.COMPLETED, patch_diff=PATCH)


@pytest.mark.parametrize("old,new,verdict", [
    ({"a": "failed"}, {"a": "passed"}, "fixed"),
    ({"a": "passed"}, {"a": "passed"}, "clean"),
    ({"a": "passed"}, {"a": "failed"}, "failed"),
    ({"a": "failed"}, {"b": "passed"}, "inconclusive"),
    ({"a": "failed"}, {"a": "skipped"}, "inconclusive"),
    ({"a": "missing"}, {"a": "passed"}, "inconclusive"),
    ({"a": "skipped"}, {"a": "skipped"}, "inconclusive"),
    ({}, {}, "inconclusive"),
])
def test_verdict(old, new, verdict):
    def suite(outcomes):
        return Evidence(exit_code=int("failed" in outcomes.values()), duration_ms=1, cases=outcomes)
    assert compare_tests(suite(old), suite(new))["verdict"] == verdict


def test_rejects_inconsistent_evidence():
    suite = Evidence(exit_code=1, duration_ms=1, cases={"a": "passed"})
    assert compare_tests(suite, suite)["verdict"] == "inconclusive"


def test_project_target_is_one_pytest_argument():
    assert pytest_target("python -m pytest -q") == ""
    assert pytest_target('pytest -q "test dir/app.py::test_x"') == "test dir/app.py::test_x"
    assert pytest_target("tests/test_app.py") == "tests/test_app.py"
    for bad in ("pytest -q -p plugin", "pytest @args", "../test", "C:\\outside", ".git/test", "-x"):
        with pytest.raises(ValueError):
            pytest_target(bad)


def test_no_raw_results_or_secrets_in_snapshot_or_subprocess(tmp_path, monkeypatch):
    src = _project(tmp_path)
    for name in (".env", ".npmrc", ".netrc", "id_ed25519", "key.pfx"):
        (src / name).write_text("sensitive")
    for name in (".ssh", ".aws", ".venv", "node_modules", ".tracecode_backups"):
        (src / name).mkdir()
        (src / name / "private").write_text("sensitive")
    (src / ".env.example").write_text("template")
    with tarfile.open(fileobj=io.BytesIO(_tar_directory_bytes(src))) as tar:
        assert set(tar.getnames()) == {"test_app.py", "app.py", ".env.example"}
    with pytest.raises(ValueError, match="size limit"):
        _tar_directory_bytes(src, max_archive_bytes=100)
    monkeypatch.setenv("KNOWN_ONLY_BY_PARENT", "sensitive")
    sandbox = LocalTempSandbox()
    try:
        sandbox.prepare_workspace(src, "filter")
        assert set(sandbox.list_files()) == {"test_app.py", "app.py", ".env.example"}
        result = sandbox.exec_cmd(f"\"{sys.executable}\" -c \"import os;print('KNOWN_ONLY_BY_PARENT' in os.environ)\"")
        assert result.exit_code == 0 and result.stdout.strip() == "False"
        assert os.environ["KNOWN_ONLY_BY_PARENT"] == "sensitive"
    finally:
        sandbox.cleanup()


def test_cleanup_on_timeout_or_invalid_response():
    for timed_out, error in ((True, TimeoutError), (False, RuntimeError)):
        box = Mock()
        box.exec_cmd.return_value = CommandResult(exit_code=0, timed_out=timed_out, stdout="wrong", stderr="")
        with pytest.raises(error):
            _probe(box, b"snapshot", "", "")
        box.cleanup.assert_called_once()


@pytest.mark.parametrize("backend", ["docker_wsl", "docker_local"])
def test_project_binding_and_same_snapshot(tmp_path, monkeypatch, backend):
    cfg = Settings(db_path=tmp_path/"db", runs_dir=tmp_path/"runs", sandbox_backend=backend)
    root = _project(tmp_path)
    app = create_app(settings=cfg, results_dir=tmp_path, demo_dir=tmp_path/"d", real_demo_dir=tmp_path/"r")
    service = app.state.workspace_service
    service.register_project(root, project_id="p")
    service.register_project(root, project_id="other")
    app.state.store.save_trace(_trace(root))
    calls = []
    monkeypatch.setattr(WSL2DockerSandbox, "image_id", lambda self: "sha256:" + "a" * 64)

    def fake(box, snapshot, target, patch):
        assert box.isolation_mode == backend
        calls.append((box, snapshot, target, patch))
        return Evidence(exit_code=int(not patch), cases={"case": "passed" if patch else "failed"}, duration_ms=1)

    monkeypatch.setattr("tracecode.eval.verification._probe", fake)
    url = "/api/runs/verify-case/verify"
    with TestClient(app, base_url="http://127.0.0.1:18879") as client:
        for origin in ("http://127.0.0.1:18880", "https://example.org", "null"):
            assert client.post(url, json={"project_id": "p"}, headers={"Origin": origin}).status_code == 403
        for payload, status in [({"project_id": "p", "command": "other"}, 422),
                                ({"project_id": "other"}, 403), ({"project_id": "unknown"}, 404)]:
            assert client.post(url, json=payload).status_code == status
        assert calls == []
        data = client.post(url, json={"project_id": "p"}, headers={"Origin": "http://127.0.0.1:18879"}).json()
        assert data["verdict"] == "fixed"
        assert data["patch_sha256"] == hashlib.sha256(PATCH.encode()).hexdigest()
        assert data["snapshot_sha256"] == hashlib.sha256(calls[0][1]).hexdigest()
        assert calls[0][0] is not calls[1][0] and calls[0][1] == calls[1][1]
        assert [c[3] for c in calls] == ["", PATCH]

        # A concurrent edit outside the patch would pass git apply --check.
        condition = {k: data[k] for k in ("snapshot_sha256", "patch_sha256")}
        apply = "/api/runs/verify-case/apply"
        assert client.post(apply, json={"precondition": {"patch_sha256": data["patch_sha256"]}}).status_code == 422
        wrong_patch = {**condition, "patch_sha256": "0" * 64}
        assert client.post(apply, json={"precondition": wrong_patch}).status_code == 409
        (root / "test_app.py").write_text("def test_other(): assert True\n")
        stale = client.post(apply, json={"precondition": condition})
        assert stale.status_code == 409 and "Project changed" in stale.json()["detail"]
        assert (root / "app.py").read_bytes() == b"VALUE = 1\n"
        fresh = client.post(url, json={"project_id": "p"}).json()
        condition["snapshot_sha256"] = fresh["snapshot_sha256"]
        applied = client.post(apply, json={"precondition": condition})
        assert applied.status_code == 200, applied.text
        assert applied.json()["apply_precondition"] == condition
        assert (root / "app.py").read_bytes() == b"VALUE = 2\n"
        assert client.post("/api/runs/verify-case/rollback").status_code == 200
        assert (root / "app.py").read_bytes() == b"VALUE = 1\n"


def test_rejects_test_edits_and_local_fallback(tmp_path):
    root = _project(tmp_path)
    trace = _trace(root)
    with pytest.raises(ValueError, match="docker_wsl"):
        verify_patch(trace, root, "", Settings(sandbox_backend="local_temp"))
    trace.patch_diff = PATCH.replace("app.py", "test_app.py")
    with pytest.raises(ValueError, match="source-only"):
        verify_patch(trace, root, "", Settings())


@pytest.mark.skipif(os.getenv("TRACECODE_VERIFY_DOCKER") != "1", reason="opt-in Docker integration")
def test_real_docker_verification(tmp_path):
    root = _project(tmp_path)
    backend = os.getenv("TRACECODE_VERIFY_BACKEND", "docker_wsl")
    report = verify_patch(_trace(root), root, "pytest -q", Settings(cmd_timeout_sec=45, sandbox_backend=backend))
    assert report.verdict == "fixed"
    assert report.fixed == ["test_app.py::test_fix"]
    assert report.before.cases["test_app.py::test_keep"] == "passed"
    assert report.after.cases["test_app.py::test_keep"] == "passed"
    assert (root / "app.py").read_bytes() == b"VALUE = 1\n"
