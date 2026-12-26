"""Repeatable before/after evidence for a stored local patch. No model calls."""
from __future__ import annotations

import base64
import hashlib
import json
import shlex
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from tracecode.config import Settings
from tracecode.eval.harness import audit_and_filter_patch, split_diff_sections
from tracecode.models import RunTrace, utc_now_iso
from tracecode.sandbox.base import is_safe_project_root, should_exclude_path, validate_rel_path
from tracecode.sandbox.docker_local import LocalDockerSandbox
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox, _tar_directory_bytes

# Runs inside the disposable container. Use pytest's structured outcomes rather than
# trusting summaries printed by tests. Keep exceptions, capture and source out of exports.
_PROBE = """
import json, os, sys, pytest
class Recorder:
    def __init__(self):
        self.cases = {}
    def pytest_collection_finish(self, session):
        self.cases = {i.nodeid: 'missing' for i in session.items}
        if len(self.cases) != len(session.items):
            raise ValueError('duplicate node id')
    def pytest_runtest_logreport(self, report):
        if report.failed:
            self.cases[report.nodeid] = 'failed'
        elif report.skipped and self.cases.get(report.nodeid) != 'failed':
            self.cases[report.nodeid] = 'skipped'
        elif report.when == 'call' and self.cases.get(report.nodeid) == 'missing':
            self.cases[report.nodeid] = 'passed'
rec = Recorder()
with open(os.devnull, 'w') as sink:
    import contextlib
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        code = pytest.main(['-q', '-p', 'no:cacheprovider', '--tb=no', '--', *sys.argv[1:]], plugins=[rec])
payload = json.dumps(rec.cases)
if len(payload) > 2000000:
    sys.exit(4)
print(payload)
sys.exit(int(code))
"""


class TestEvidence(BaseModel):
    exit_code: int
    duration_ms: int
    cases: dict[str, Literal["passed", "failed", "skipped", "missing"]]


class Verification(BaseModel):
    schema_version: Literal[1] = 1
    run_id: str
    checked_at: str = Field(default_factory=utc_now_iso)
    image: str
    target: str
    snapshot_sha256: str
    patch_sha256: str
    before: TestEvidence
    after: TestEvidence
    verdict: Literal["fixed", "clean", "failed", "inconclusive"]
    fixed: list[str]
    regressions: list[str]
    missing: list[str]


def compare_tests(before: TestEvidence, after: TestEvidence) -> dict:
    a, b = before.cases, after.cases
    fixed = sorted(k for k in a if a[k] == "failed" and b.get(k) == "passed")
    regressions = sorted(k for k in a if a[k] == "passed" and b.get(k) == "failed")
    missing = sorted(k for k in a if k not in b or (a[k] != "skipped" and b[k] == "skipped"))
    incomplete = any(
        not ev.cases or "missing" in ev.cases.values() or
        ev.exit_code != int("failed" in ev.cases.values())
        for ev in (before, after)
    )
    if incomplete or missing or not any(v != "skipped" for v in a.values()):
        verdict = "inconclusive"
    elif after.exit_code:
        verdict = "failed"
    else:
        verdict = "fixed" if fixed else "clean"
    return dict(verdict=verdict, fixed=fixed, regressions=regressions, missing=missing)


def pytest_target(command: str) -> str:
    """Accept one node/path, never interpret a saved project command as shell."""
    command = command.strip().replace("\\", "/")
    for prefix in ("python -m pytest", "pytest"):
        if command == prefix or command.startswith(prefix + " "):
            args = [s for s in shlex.split(command[len(prefix):]) if s != "-q"]
            if len(args) > 1:
                raise ValueError("Verification supports one pytest path or node ID.")
            command = args[0] if args else ""
            break
    if not command:
        return ""
    path = command.split("::", 1)[0]
    if command.startswith(("-", "@")) or should_exclude_path(path) or any(c in command for c in "\r\n\x00"):
        raise ValueError("Unsupported pytest target.")
    validate_rel_path(path, allow_dot=True)
    return command


def _probe(box: WSL2DockerSandbox, snapshot: bytes, target: str, patch: str) -> TestEvidence:
    try:
        box.prepare_archive(snapshot, "verify-after" if patch else "verify-before")
        if patch:
            applied = box.apply_patch(patch)
            if applied.exit_code or applied.timed_out:
                raise ValueError("Patch no longer applies to the current project snapshot.")
        encoded = base64.b64encode(_PROBE.encode()).decode()
        cmd = ["python", "-c", f"import base64; exec(base64.b64decode('{encoded}'))"]
        result = box.exec_cmd(shlex.join(cmd + ([target] if target else [])))
        if result.timed_out:
            raise TimeoutError("Verification timed out. No verdict was recorded.")
        if result.exit_code not in (0, 1):
            raise RuntimeError(f"pytest could not complete (exit {result.exit_code}). Check test discovery and image dependencies.")
        try:
            return TestEvidence(exit_code=result.exit_code, duration_ms=result.duration_ms,
                                cases=json.loads(result.stdout))
        except ValueError as exc:
            raise RuntimeError("Invalid pytest evidence. No verdict was recorded.") from exc
    finally:
        box.cleanup()


def verify_patch(trace: RunTrace, root: Path, command: str, cfg: Settings) -> Verification:
    if cfg.sandbox_backend not in {"docker_wsl", "docker_local"}:
        raise ValueError("Clean verification requires docker_wsl or docker_local.")
    if not is_safe_project_root(root) or not trace.patch_diff.strip():
        raise ValueError("A local project and a nonempty patch are required.")
    target = pytest_target(command)
    extra = [target.split("::", 1)[0]] if target else []
    _, paths, touched = audit_and_filter_patch(trace.patch_diff, trace.modified_files, extra)
    if touched or any(not p for p, _ in split_diff_sections(trace.patch_diff)):
        raise ValueError("Verification requires a source-only Git patch with unchanged tests and configuration.")
    if any(should_exclude_path(validate_rel_path(p)) for p in paths):
        raise ValueError("Patch touches an excluded path.")

    snapshot = _tar_directory_bytes(root, max_archive_bytes=128 * 1024 * 1024)
    if cfg.sandbox_backend == "docker_local":
        image = LocalDockerSandbox(image=cfg.docker_image).image_id()
        def sandbox():
            return LocalDockerSandbox(image=image, default_timeout_sec=cfg.cmd_timeout_sec)
    else:
        image = WSL2DockerSandbox(distro=cfg.wsl_distro, image=cfg.docker_image).image_id()
        def sandbox():
            return WSL2DockerSandbox(distro=cfg.wsl_distro, image=image,
                                     default_timeout_sec=cfg.cmd_timeout_sec)

    before = _probe(sandbox(), snapshot, target, "")
    after = _probe(sandbox(), snapshot, target, trace.patch_diff)
    return Verification(
        run_id=trace.run_id, target=target, image=image,
        snapshot_sha256=hashlib.sha256(snapshot).hexdigest(),
        patch_sha256=hashlib.sha256(trace.patch_diff.encode()).hexdigest(),
        before=before, after=after, **compare_tests(before, after),
    )
