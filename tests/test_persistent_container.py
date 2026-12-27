from __future__ import annotations

import subprocess
from pathlib import Path

from tracecode.config import load_settings
from tracecode.sandbox.docker_local import LocalDockerSandbox
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox


def _assert_hardened_start(argv: list[str]) -> None:
    assert argv[:3] == ["docker", "run", "-d"]
    assert "--init" in argv
    assert "--network=none" in argv
    assert "--read-only" in argv
    assert "--cap-drop=ALL" in argv
    assert "--security-opt=no-new-privileges" in argv
    assert "--pids-limit" in argv
    assert "--memory" in argv
    assert "--cpus" in argv
    assert "--user" in argv and argv[argv.index("--user") + 1] == "1000:1000"
    assert argv[-2:] == ["sleep", "infinity"]


def test_local_persistent_container_reuses_single_container_and_cleans_first(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")

    ws_root = tmp_path / "ws"
    sb = LocalDockerSandbox(image="tracecode-sandbox:py311", base_dir=ws_root, reuse_container=True)
    sb.prepare_workspace(repo, "persist-local")

    events: list[tuple[str, list[str]]] = []

    def fake_run(cmd, input=None, capture_output=True, timeout=30):
        events.append(("cmd", list(cmd)))
        if cmd[:3] == ["docker", "run", "-d"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=b"cid123\n", stderr=b"")
        if cmd[:2] == ["docker", "exec"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=b"ok\n", stderr=b"")
        if cmd[:3] == ["docker", "rm", "-f"]:
            assert Path(sb.workspace_path).is_dir(), "workspace must exist until container stops"
            return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")
        if cmd[:3] == ["docker", "container", "inspect"]:
            return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"No such container")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    for _ in range(3):
        res = sb.exec_cmd("python -c 'print(1)'", timeout_sec=10)
        assert res.exit_code == 0 and res.stdout == "ok\n"

    runs = [argv for _, argv in events if argv[:3] == ["docker", "run", "-d"]]
    execs = [argv for _, argv in events if argv[:2] == ["docker", "exec"]]
    assert len(runs) == 1
    assert len(execs) == 3
    _assert_hardened_start(runs[0])

    sb.cleanup()
    assert any(argv[:3] == ["docker", "rm", "-f"] for _, argv in events)
    assert not list(ws_root.glob("persist-local-*"))


def test_local_persistent_container_timeout_destroys_and_respawns(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("pass\n", encoding="utf-8")

    sb = LocalDockerSandbox(base_dir=tmp_path / "ws", reuse_container=True)
    sb.prepare_workspace(repo, "persist-to")

    starts: list[str] = []
    removed: list[str] = []
    state = {"timeout_once": True}

    def fake_run(cmd, input=None, capture_output=True, timeout=30):
        if cmd[:3] == ["docker", "run", "-d"]:
            cname = cmd[cmd.index("--name") + 1]
            starts.append(cname)
            return subprocess.CompletedProcess(cmd, 0, stdout=b"cid\n", stderr=b"")
        if cmd[:2] == ["docker", "exec"]:
            if state["timeout_once"]:
                state["timeout_once"] = False
                raise subprocess.TimeoutExpired(cmd, timeout, output=b"partial", stderr=b"")
            return subprocess.CompletedProcess(cmd, 0, stdout=b"recovered\n", stderr=b"")
        if cmd[:3] == ["docker", "rm", "-f"]:
            removed.append(cmd[3])
            return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")
        if cmd[:3] == ["docker", "container", "inspect"]:
            return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"No such container")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    try:
        res1 = sb.exec_cmd("sleep 99", timeout_sec=5)
        assert res1.timed_out is True
        assert res1.exit_code == -1
        assert "killed and removed" in res1.stderr
        assert len(removed) == 1 and removed[0] == starts[0]

        res2 = sb.exec_cmd("echo hi", timeout_sec=5)
        assert res2.exit_code == 0 and res2.stdout == "recovered\n"
        assert len(starts) == 2 and starts[1] != starts[0]
    finally:
        sb.cleanup()


def test_wsl_persistent_container_lifecycle_mocked(monkeypatch):
    sb = WSL2DockerSandbox(distro="Ubuntu-E", image="tracecode-sandbox:py311", reuse_container=True)
    sb._ws_path = "/var/lib/tracecode_ws/mock-ws"
    sb._run_id = "mock-ws"

    calls: list[list[str]] = []

    def fake_wsl_exec(argv, *, stdin_bytes=None, timeout_sec=30):
        calls.append(list(argv))
        if argv[:3] == ["docker", "run", "-d"]:
            return 0, "cid\n", "", False
        if argv[:2] == ["docker", "exec"]:
            return 0, "wsl-ok\n", "", False
        if argv[:3] == ["docker", "rm", "-f"]:
            return 0, "", "", False
        if argv[:3] == ["docker", "container", "inspect"]:
            return 1, "", "No such container", False
        if argv[:2] == ["rm", "-rf"]:
            return 0, "", "", False
        return 0, "", "", False

    monkeypatch.setattr(sb, "_wsl_exec", fake_wsl_exec)
    for _ in range(3):
        res = sb.exec_cmd("echo ok")
        assert res.exit_code == 0 and res.stdout == "wsl-ok\n"

    runs = [c for c in calls if c[:3] == ["docker", "run", "-d"]]
    execs = [c for c in calls if c[:2] == ["docker", "exec"]]
    assert len(runs) == 1
    assert len(execs) == 3
    _assert_hardened_start(runs[0])

    sb.cleanup()
    rm_c_idx = next(i for i, c in enumerate(calls) if c[:3] == ["docker", "rm", "-f"])
    rm_ws_idx = next(i for i, c in enumerate(calls) if c[:2] == ["rm", "-rf"])
    assert rm_c_idx < rm_ws_idx


def test_docker_reuse_container_config_flag(monkeypatch):
    monkeypatch.setenv("TRACECODE_DOCKER_REUSE_CONTAINER", "true")
    cfg = load_settings(env_file=Path("/nonexistent-env-file"))
    assert cfg.docker_reuse_container is True
    monkeypatch.setenv("TRACECODE_DOCKER_REUSE_CONTAINER", "0")
    cfg2 = load_settings(env_file=Path("/nonexistent-env-file"))
    assert cfg2.docker_reuse_container is False
