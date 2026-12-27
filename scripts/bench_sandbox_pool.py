"""Real WSL2 Docker latency & hardening parity benchmark: ephemeral vs persistent container reuse."""

from __future__ import annotations

import json
import math
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tracecode.config import load_settings
from tracecode.models import utc_now_iso
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = math.ceil((pct / 100.0) * len(ordered)) - 1
    return round(ordered[max(0, min(idx, len(ordered) - 1))], 1)


def _stats(latencies_ms: list[float], total_wall_ms: float) -> dict[str, Any]:
    return {
        "count": len(latencies_ms),
        "latencies_ms": [round(x, 1) for x in latencies_ms],
        "min_ms": round(min(latencies_ms), 1) if latencies_ms else 0.0,
        "p50_ms": _percentile(latencies_ms, 50),
        "p95_ms": _percentile(latencies_ms, 95),
        "mean_ms": round(statistics.mean(latencies_ms), 1) if latencies_ms else 0.0,
        "max_ms": round(max(latencies_ms), 1) if latencies_ms else 0.0,
        "total_wall_ms": round(total_wall_ms, 1),
    }


def _run_scenario(repo_dir: Path, distro: str, image: str, *, reuse: bool, kind: str, n: int) -> dict[str, Any]:
    sb = WSL2DockerSandbox(distro=distro, image=image, default_timeout_sec=30, reuse_container=reuse)
    tag = f"bench-{kind}-{'persist' if reuse else 'ephem'}"
    sb.prepare_workspace(repo_dir, tag)
    latencies: list[float] = []
    t_all = time.monotonic()
    startup_ms = 0.0
    try:
        for i in range(n):
            t0 = time.monotonic()
            if kind == "light":
                res = sb.exec_cmd("python -c \"print('ok')\"")
            else:
                res = sb.exec_pytest()
            elapsed = (time.monotonic() - t0) * 1000.0
            if res.exit_code != 0 and kind == "light":
                raise RuntimeError(f"{tag} iteration {i} failed: {res.stderr or res.stdout}")
            if reuse and i == 0:
                startup_ms = elapsed
            latencies.append(elapsed)
        total_wall_ms = (time.monotonic() - t_all) * 1000.0
        t_clean = time.monotonic()
        sb.cleanup()
        cleanup_ms = (time.monotonic() - t_clean) * 1000.0
    finally:
        if sb._ws_path or sb._container_name:
            sb.cleanup()
    out = _stats(latencies, total_wall_ms)
    out["startup_incl_first_cmd_ms"] = round(startup_ms, 1) if reuse else None
    out["steady_state_after_first"] = _stats(latencies[1:], sum(latencies[1:])) if reuse and len(latencies) > 1 else None
    out["cleanup_ms"] = round(cleanup_ms, 1)
    return out


def _hardening_audit(repo_dir: Path, distro: str, image: str) -> dict[str, Any]:
    sb = WSL2DockerSandbox(distro=distro, image=image, default_timeout_sec=20, reuse_container=True)
    sb.prepare_workspace(repo_dir, "bench-harden")
    checks: dict[str, Any] = {}
    try:
        uid_res = sb.exec_cmd("id -u")
        checks["uid_1000"] = uid_res.exit_code == 0 and uid_res.stdout.strip() == "1000"

        ro_res = sb.exec_cmd("touch /root_write_test")
        checks["readonly_rootfs"] = ro_res.exit_code != 0 and "read-only" in (ro_res.stderr + ro_res.stdout).lower()

        status_res = sb.exec_cmd("grep -E '^(NoNewPrivs|CapEff):' /proc/self/status")
        status_text = status_res.stdout
        checks["no_new_privs_1"] = "NoNewPrivs:\t1" in status_text
        checks["cap_eff_zero"] = "CapEff:\t0000000000000000" in status_text

        net_res = sb.exec_cmd(
            "python -c \"import socket; s=socket.socket(); s.settimeout(2); s.connect(('1.1.1.1', 53))\""
        )
        checks["network_disabled"] = net_res.exit_code != 0

        # Ensure tmpfs /tmp and /workspace are writable
        rw_res = sb.exec_cmd("touch /tmp/t && echo ok > /workspace/.bench_rw && rm /tmp/t /workspace/.bench_rw")
        checks["tmp_and_workspace_writable"] = rw_res.exit_code == 0
    finally:
        sb.cleanup()

    ps_proc = subprocess.run(
        ["wsl", "-d", distro, "-e", "docker", "ps", "-a", "--filter", "name=tracecode-sess-", "--format", "{{.Names}}"],
        capture_output=True,
        timeout=15,
    )
    leftover = [
        ln.strip()
        for ln in (ps_proc.stdout or b"").decode("utf-8", errors="replace").splitlines()
        if ln.strip()
    ]
    checks["no_leftover_session_containers"] = len(leftover) == 0
    checks["leftover_names"] = leftover
    checks["all_passed"] = all(
        checks[k]
        for k in (
            "uid_1000",
            "readonly_rootfs",
            "no_new_privs_1",
            "cap_eff_zero",
            "network_disabled",
            "tmp_and_workspace_writable",
            "no_leftover_session_containers",
        )
    )
    return checks


def main() -> int:
    settings = load_settings()
    repo_dir = ROOT / "benchmarks" / "tasks" / "task_01_interval_scheduler" / "repo"
    if not repo_dir.is_dir():
        raise SystemExit(f"Missing benchmark repo: {repo_dir}")

    image_id = WSL2DockerSandbox(distro=settings.wsl_distro, image=settings.docker_image).image_id()
    print(f"Benchmarking image {settings.docker_image} ({image_id}) on WSL2 {settings.wsl_distro}", flush=True)

    light_ephem = _run_scenario(repo_dir, settings.wsl_distro, image_id, reuse=False, kind="light", n=15)
    light_persist = _run_scenario(repo_dir, settings.wsl_distro, image_id, reuse=True, kind="light", n=15)
    pytest_ephem = _run_scenario(repo_dir, settings.wsl_distro, image_id, reuse=False, kind="pytest", n=10)
    pytest_persist = _run_scenario(repo_dir, settings.wsl_distro, image_id, reuse=True, kind="pytest", n=10)
    hardening = _hardening_audit(repo_dir, settings.wsl_distro, image_id)

    report = {
        "generated_at": utc_now_iso(),
        "sandbox_backend": "docker_wsl",
        "wsl_distro": settings.wsl_distro,
        "docker_image": settings.docker_image,
        "docker_image_id": image_id,
        "repo": "benchmarks/tasks/task_01_interval_scheduler/repo",
        "scenarios": {
            "lightweight_python_15x": {
                "command": "python -c \"print('ok')\"",
                "ephemeral": light_ephem,
                "persistent": light_persist,
                "wall_speedup_factor": round(light_ephem["total_wall_ms"] / light_persist["total_wall_ms"], 2)
                if light_persist["total_wall_ms"] > 0 else None,
                "steady_p50_speedup_factor": round(
                    light_ephem["p50_ms"] / light_persist["steady_state_after_first"]["p50_ms"], 2
                )
                if light_persist.get("steady_state_after_first") and light_persist["steady_state_after_first"]["p50_ms"] > 0 else None,
            },
            "pytest_10x": {
                "command": "python -m pytest -q",
                "ephemeral": pytest_ephem,
                "persistent": pytest_persist,
                "wall_speedup_factor": round(pytest_ephem["total_wall_ms"] / pytest_persist["total_wall_ms"], 2)
                if pytest_persist["total_wall_ms"] > 0 else None,
                "steady_p50_speedup_factor": round(
                    pytest_ephem["p50_ms"] / pytest_persist["steady_state_after_first"]["p50_ms"], 2
                )
                if pytest_persist.get("steady_state_after_first") and pytest_persist["steady_state_after_first"]["p50_ms"] > 0 else None,
            },
        },
        "hardening_parity_audit": hardening,
    }

    out_path = ROOT / "benchmarks" / "results" / "sandbox_latency.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if hardening["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
