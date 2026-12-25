from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tracecode.sandbox.docker_wsl import WSL2DockerSandbox


def _docker_available() -> bool:
    try:
        proc = subprocess.run(
            ["wsl", "-d", "Ubuntu-E", "--", "docker", "image", "inspect", "tracecode-sandbox:py311"],
            capture_output=True,
            timeout=15,
        )
        return proc.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


pytestmark = pytest.mark.skipif(not _docker_available(), reason="WSL2 Docker sandbox image unavailable")


def test_docker_sandbox_isolation_and_cleanup(tmp_path: Path):
    host_repo = tmp_path / "host_repo"
    host_repo.mkdir()
    orig_file = host_repo / "app.py"
    orig_file.write_text("VALUE = 1\n", encoding="utf-8")

    sb = WSL2DockerSandbox(distro="Ubuntu-E", image="tracecode-sandbox:py311", default_timeout_sec=15)
    try:
        sb.prepare_workspace(host_repo, "sec-test-run")

        # 1. Non-root uid=1000
        uid_res = sb.exec_cmd("python -c 'import os; print(os.getuid())'")
        assert uid_res.exit_code == 0, uid_res.stderr
        assert uid_res.stdout.strip() == "1000"

        # 2. --network=none blocks outbound network connections (explicit errno check)
        net_res = sb.exec_cmd(
            "python -c \"import socket, sys\n"
            "try:\n"
            "    s = socket.socket(); s.settimeout(2); s.connect(('1.1.1.1', 53))\n"
            "    sys.exit(0)\n"
            "except OSError as e:\n"
            "    print(type(e).__name__, e.errno)\n"
            "    sys.exit(42)\""
        )
        assert net_res.exit_code == 42, f"Expected OSError(42), got {net_res}"

        # 3. --read-only blocks writes outside /workspace and /tmp
        ro_res = sb.exec_cmd(
            "python -c \"import sys\n"
            "try:\n"
            "    open('/etc/tracecode_ro_test', 'w').write('x')\n"
            "    sys.exit(0)\n"
            "except OSError:\n"
            "    sys.exit(43)\""
        )
        assert ro_res.exit_code == 43, f"Expected read-only OSError(43), got {ro_res}"

        # 4. Writing inside /workspace does NOT mutate host repo
        sb.write_file("app.py", "VALUE = 999\n")
        assert orig_file.read_text(encoding="utf-8") == "VALUE = 1\n"
        assert "VALUE = 999" in sb.git_diff()
        assert sb.modified_files() == ["app.py"]
        assert sb.list_files("app.py") == ["app.py"]

        # 5. Path traversal and symlink escape rejected
        with pytest.raises(ValueError):
            sb.read_file("../etc/passwd")
        sym_res = sb.exec_cmd("ln -s /etc/passwd leak_link")
        assert sym_res.exit_code == 0
        with pytest.raises(ValueError):
            sb.read_file("leak_link")

        # 6. Hard timeout kills runaway loop and leaves zero lingering containers
        to_res = sb.exec_cmd("python -c 'while True: pass'", timeout_sec=2)
        assert to_res.timed_out is True
        assert "killed and removed" in to_res.stderr
        ps = subprocess.run(
            ["wsl", "-d", "Ubuntu-E", "-e", "docker", "ps", "-a", "--format", "{{.Names}}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        assert ps.returncode == 0, ps.stderr
        assert "tracecode-sec-test-run" not in ps.stdout
    finally:
        sb.cleanup()
