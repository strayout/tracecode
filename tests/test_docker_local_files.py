from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tracecode.sandbox.docker_local import LocalDockerSandbox
from tracecode.sandbox.docker_wsl import _tar_directory_bytes
from tracecode.sandbox.local_temp import LocalTempSandbox


@pytest.fixture
def repo(tmp_path: Path):
    root = tmp_path / "source"
    (root / "src").mkdir(parents=True)
    (root / "src" / "main.py").write_bytes(b"answer = 1\r\n")
    (root / "old.txt").write_bytes(b"remove me\n")
    (root / ".env").write_bytes(b"not packaged\n")
    return root


@pytest.mark.skipif(os.getenv("TRACECODE_VERIFY_BACKEND") != "docker_local", reason="opt-in native Docker")
def test_native_reproduction_is_isolated(repo):
    from tracecode.models import ToolCall
    from tracecode.tools import build_tool_registry

    sandbox = LocalDockerSandbox(default_timeout_sec=30)
    try:
        sandbox.prepare_workspace(repo, "reproduction")
        snippets = build_tool_registry(sandbox)
        code = """import os
from pathlib import Path
assert os.getuid() == 1000
assert not Path('.git').exists()
assert not Path('.env').exists()
assert set(os.listdir('/sys/class/net')) <= {'lo'}
assert os.statvfs('/').f_flag & os.ST_RDONLY
from src.main import answer
assert answer == 1
print('reproduction passed')
"""
        res = snippets.execute(ToolCall(id="check", name="run_python", arguments={"code": code}))
        assert res.ok and res.output.startswith("[EXIT=0") and "reproduction passed" in res.output, res
        assert sandbox.git_diff() == ""
    finally:
        sandbox.cleanup()


def test_frozen_sidecar_file_and_git_round_trip(repo, tmp_path, monkeypatch):
    real_run = subprocess.run
    commands = []

    def git_only(argv, **kwargs):
        assert argv[0] == "git" and not kwargs.get("shell")
        assert "OPENAI_API_KEY" not in kwargs["env"]
        commands.append(argv)
        return real_run(argv, **kwargs)

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "nonexistent sidecar.exe"))
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-reach-git")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "unrelated-repo"))
    monkeypatch.setattr(subprocess, "run", git_only)
    parent = tmp_path / "work spaces"
    first = LocalDockerSandbox(base_dir=parent)
    second = LocalDockerSandbox(base_dir=parent)
    try:
        first.prepare_workspace(repo, "roundtrip")
        ws = Path(first.workspace_path)
        assert not (ws / ".git").exists()
        assert first.list_files() == ["old.txt", "src/main.py"]
        assert first.list_files("src") == first.list_files("src/main.py") == ["src/main.py"]
        assert first.list_files("missing") == []
        assert first.read_file("src/main.py") == "answer = 1\r\n"
        assert first.git_diff() == "" and first.modified_files() == []
        first.write_file("src/main.py", "answer = 42\r\n")
        first.write_file("new dir/说明.txt", "第一行\n第二行\r\n")
        (ws / "old.txt").unlink()
        (ws / "data.bin").write_bytes(b"\x00\xfa\xfb\xfc")
        first.write_file("__pycache__/temp.pyc", "ignored")
        expected = ["data.bin", "new dir/说明.txt", "old.txt", "src/main.py"]
        assert first.modified_files() == expected
        patch = first.git_diff()
        assert "GIT binary patch" in patch
        assert "deleted file mode" in patch
        assert "__pycache__" not in patch

        second.prepare_archive(_tar_directory_bytes(repo), "roundtrip")
        assert second.workspace_path != first.workspace_path
        applied = second.apply_patch(patch)
        assert applied.exit_code == 0, applied.stderr
        assert second.modified_files() == expected
        assert second.read_file("src/main.py") == "answer = 42\r\n"
        assert second.read_file("new dir/说明.txt") == "第一行\n第二行\r\n"
        assert (Path(second.workspace_path) / "data.bin").read_bytes() == b"\x00\xfa\xfb\xfc"
        with pytest.raises(FileNotFoundError):
            second.read_file("old.txt")
        assert second.apply_patch(patch).exit_code != 0
        assert second.git_diff() == patch
        assert (repo / "src/main.py").read_bytes() == b"answer = 1\r\n"
        assert (repo / "old.txt").exists()
        assert commands
    finally:
        first.cleanup()
        second.cleanup()
    assert not list(parent.iterdir())
    assert not (tmp_path / "unrelated-repo").exists()
    with pytest.raises(RuntimeError, match="not prepared"):
        first.git_diff()


def test_file_boundaries_and_injected_tests(repo, tmp_path):
    sb = LocalDockerSandbox(base_dir=tmp_path / "runs")
    try:
        sb.prepare_workspace(repo, "guards")
        external = tmp_path / "external"
        external.mkdir()
        (external / "probe.py").write_bytes(b"assert True\n")
        (external / ".env").write_bytes(b"excluded\n")
        sb.copy_dir_into_workspace(external, "_hidden_tests")
        assert sb.list_files("_hidden_tests") == ["_hidden_tests/probe.py"]
        assert sb.read_file("_hidden_tests/probe.py") == "assert True\n"
        alias = Path(sb.workspace_path) / "alias"
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(external), str(alias))
        else:
            alias.symlink_to(external, target_is_directory=True)
        assert "alias/probe.py" not in sb.list_files()
        for rel in ("../probe.py", ".GIT/config", "alias/probe.py", str(external / "probe.py")):
            with pytest.raises(ValueError):
                sb.read_file(rel)
            with pytest.raises(ValueError):
                sb.write_file(rel, "edited")
            with pytest.raises(ValueError):
                sb.list_files(rel)
        with pytest.raises(ValueError):
            sb.copy_dir_into_workspace(repo, "alias")
    finally:
        sb.cleanup()
    assert (external / "probe.py").read_bytes() == b"assert True\n"


def test_commands_and_pytest_never_fall_back_to_host(repo, tmp_path, monkeypatch):
    sb = LocalDockerSandbox(base_dir=tmp_path / "runs")
    sb.prepare_workspace(repo, "isolation")
    calls = []

    def fake_docker(argv, **kwargs):
        assert argv[0] == "docker" and not kwargs.get("shell")
        calls.append(argv)
        if len(calls) == 1:
            return subprocess.CompletedProcess(argv, 0, stdout=b"done", stderr=b"")
        raise FileNotFoundError("docker unavailable")

    def forbid(*args, **kwargs):
        pytest.fail("host execution attempted")

    monkeypatch.setattr(subprocess, "run", fake_docker)
    monkeypatch.setattr(LocalTempSandbox, "exec_cmd", forbid)
    monkeypatch.setattr(LocalTempSandbox, "exec_pytest", forbid)
    try:
        assert sb.exec_pytest("tests/test file.py").stdout == "done"
        assert calls[0][:2] == ["docker", "run"]
        assert calls[0][-3:] == ["sh", "-c", "python -m pytest -q 'tests/test file.py'"]
        assert f"{sb.workspace_path}:/workspace:rw" in calls[0]
        with pytest.raises(FileNotFoundError, match="docker unavailable"):
            sb.exec_pytest()
        with pytest.raises(FileNotFoundError, match="docker unavailable"):
            sb.exec_cmd("echo test")
        with pytest.raises(ValueError):
            sb._wsl_exec(["python3", "-c", "print('test')"])
        assert len(calls) == 3
    finally:
        sb.cleanup()
