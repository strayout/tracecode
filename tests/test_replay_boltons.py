"""Evidence integrity checks and offline replay tests. Never run candidate code here."""

import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import replay_boltons as replay
from tracecode.models import TaskSpec
from tracecode.sandbox.base import CommandResult


@pytest.fixture
def archive():
    return (
        json.loads(replay.verify_upstream.MANIFEST.read_text(encoding="utf-8")),
        json.loads(replay.EVIDENCE.read_text(encoding="utf-8")),
    )


def test_archive_keeps_budget_exhaustion_separate_from_patch_success(archive):
    case, evidence = archive
    replay.check_evidence(case, evidence)
    license_text = replay.EVIDENCE.with_name(evidence["license_file"]).read_text(encoding="utf-8")
    # Git may normalize line endings. Upstream's LICENSE uses CRLF.
    replay.check_hash(license_text.replace("\n", "\r\n").encode(), case["base"]["sha256"]["LICENSE"], "license")
    assert [(g["max_steps"], g["max_tokens"]) for g in evidence["rounds"]] == [(12, 65000), (16, 120000)]
    runs = [run for group in evidence["rounds"] for run in group["runs"]]
    assert [r["completed_normally"] for r in runs] == [False, False, True, True]
    assert [r["original_verdict"]["regression_pass"] for r in runs] == [True, False, True, True]
    assert runs[1]["patch_diff"] == ""
    for run in runs:
        assert not {"steps", "prompt", "thought", "final_summary", "tool_calls"} & run.keys()
        usage = run["usage"]
        assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
        estimate = (2 * usage["prompt_tokens"] + 8 * usage["completion_tokens"]) * 7.2 / 1e6
        assert run["estimated_cost_cny"] == round(estimate, 6)


def test_modified_patch_is_rejected(archive):
    case, evidence = archive
    evidence["rounds"][1]["runs"][0]["patch_diff"] += "\n"
    with pytest.raises(ValueError, match="SHA-256"):
        replay.check_evidence(case, evidence)


def test_offline_snapshot_only_copies_verified_files(tmp_path, archive):
    case, evidence = archive
    src = tmp_path / "boltons-513"
    src.mkdir()
    (src / "task.json").write_text(json.dumps(case["task"]), encoding="utf-8")
    (src / "repo").mkdir()
    (src / "repo/injected.py").write_bytes(b"extra")
    (src / "repo/source.py").write_bytes(b"checked")
    (src / "hidden_tests").mkdir()
    hidden = src / "hidden_tests/test_regression.py"
    hidden.write_bytes(b"tests")
    case["base"]["sha256"] = {"source.py": hashlib.sha256(b"checked").hexdigest()}
    evidence["hidden_test_sha256"] = hashlib.sha256(b"tests").hexdigest()
    task = replay.snapshot(case, evidence, tmp_path, tmp_path / "snapshot")
    assert [p.name for p in Path(task.repo_dir).iterdir()] == ["source.py"]
    hidden.write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256"):
        replay.snapshot(case, evidence, tmp_path, tmp_path / "bad")


@pytest.mark.parametrize("hidden_exit", [1, 2])
def test_docker_only_replay_distinguishes_failed_tests_from_infrastructure(monkeypatch, archive, hidden_exit):
    case, evidence = archive
    task = TaskSpec(**case["task"], repo_dir="repo", hidden_tests_dir="hidden")
    image = "sha256:" + "0" * 64
    instances = []

    def fake_docker(**kwargs):
        sb = Mock()
        sb.image_id.return_value = image
        if kwargs["image"] == image:
            instances.append(sb)
            # The second run has no patch and is expected to fail its hidden suite.
            rc = hidden_exit if len(instances) == 4 else 0
            sb.apply_patch.return_value = CommandResult(exit_code=0, stdout="", stderr="")
            sb.exec_pytest.return_value = CommandResult(exit_code=rc, stdout="", stderr="")
        return sb

    monkeypatch.setattr(replay, "WSL2DockerSandbox", fake_docker)
    assert replay.replay(task, evidence, "stub", "tag") is (hidden_exit == 1)
    assert len(instances) == 8
    for i, sb in enumerate(instances):
        sb.cleanup.assert_called_once()
        assert sb.copy_dir_into_workspace.called == bool(i % 2)
