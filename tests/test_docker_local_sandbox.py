from __future__ import annotations

import io
import subprocess
import tarfile
from pathlib import Path

import pytest

from tracecode.config import load_settings
from tracecode.sandbox.docker_local import LocalDockerSandbox, _safe_extract_tar


def test_local_docker_sandbox_hardened_argv_no_wsl(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")

    sb = LocalDockerSandbox(image="tracecode-sandbox:py311", base_dir=tmp_path / "ws")
    assert sb.isolation_mode == "docker_local"
    sb.prepare_workspace(repo, "local-docker-test")
    try:
        captured: list[list[str]] = []

        def fake_run(cmd, input=None, capture_output=True, timeout=30):
            captured.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout=b"ok\n", stderr=b"")

        monkeypatch.setattr(subprocess, "run", fake_run)
        res = sb.exec_cmd("python -c 'print(1)'", timeout_sec=10)
        assert res.exit_code == 0
        assert res.stdout == "ok\n"
        assert len(captured) == 1
        argv = captured[0]
        assert argv[0] == "docker"
        assert "wsl" not in argv[0].lower()
        assert "--network=none" in argv
        assert "--read-only" in argv
        assert "--cap-drop=ALL" in argv
        assert "--security-opt=no-new-privileges" in argv
        assert "--pids-limit" in argv
        assert "--memory" in argv
        assert "--cpus" in argv
    finally:
        sb.cleanup()
    assert not list((tmp_path / "ws").glob("local-docker-test-*"))


def test_local_docker_sandbox_timeout_removes_container(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("pass\n", encoding="utf-8")

    sb = LocalDockerSandbox(base_dir=tmp_path / "ws")
    sb.prepare_workspace(repo, "timeout-case")
    try:
        calls: list[list[str]] = []

        def fake_run(cmd, input=None, capture_output=True, timeout=30):
            calls.append(list(cmd))
            if cmd[:2] == ["docker", "run"]:
                raise subprocess.TimeoutExpired(cmd, timeout, output=b"partial", stderr=b"")
            if cmd[:3] == ["docker", "rm", "-f"]:
                return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")
            if cmd[:3] == ["docker", "container", "inspect"]:
                return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"No such container")
            return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

        monkeypatch.setattr(subprocess, "run", fake_run)
        res = sb.exec_cmd("sleep 99", timeout_sec=5)
        assert res.timed_out is True
        assert res.exit_code == -1
        assert "killed and removed" in res.stderr
        assert any(c[:3] == ["docker", "rm", "-f"] for c in calls)
    finally:
        sb.cleanup()


def test_local_docker_sandbox_safe_tar_rejects_traversal_and_symlink(tmp_path: Path):
    dest = tmp_path / "out"
    dest.mkdir()

    # Path traversal archive
    buf1 = io.BytesIO()
    with tarfile.open(fileobj=buf1, mode="w") as tf:
        ti = tarfile.TarInfo("../evil.py")
        data = b"boom"
        ti.size = len(data)
        tf.addfile(ti, io.BytesIO(data))
    with pytest.raises(ValueError, match="PATH_ESCAPE"):
        _safe_extract_tar(buf1.getvalue(), dest)

    # Symlink archive
    buf2 = io.BytesIO()
    with tarfile.open(fileobj=buf2, mode="w") as tf:
        ti = tarfile.TarInfo("link.py")
        ti.type = tarfile.SYMTYPE
        ti.linkname = "/etc/passwd"
        tf.addfile(ti)
    with pytest.raises(ValueError, match="PATH_ESCAPE"):
        _safe_extract_tar(buf2.getvalue(), dest)


def test_local_docker_backend_config_accepted(monkeypatch):
    monkeypatch.setenv("TRACECODE_SANDBOX_BACKEND", "docker_local")
    cfg = load_settings(env_file=Path("/nonexistent-env-file"))
    assert cfg.sandbox_backend == "docker_local"
