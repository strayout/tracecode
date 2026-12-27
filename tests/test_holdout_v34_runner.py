from __future__ import annotations

import hashlib
import io
import tarfile

import pytest

from scripts import run_holdout_v34 as runner
from scripts import audit_v34


def _make_sample_archive() -> dict:
    tasks = [
        {
            "task_id": "t_alpha",
            "repository": "https://github.com/org/alpha",
            "pull_request": "https://github.com/org/alpha/pull/10",
            "license": "MIT",
            "base_commit": "a" * 40,
            "fix_commit": "b" * 40,
            "manifest_sha256": "1" * 64,
            "snapshot_sha256": "2" * 64,
            "hidden_sha256": "3" * 64,
        },
        {
            "task_id": "t_beta",
            "repository": "https://github.com/org/beta",
            "pull_request": "https://github.com/org/beta/pull/20",
            "license": "BSD-3-Clause",
            "base_commit": "c" * 40,
            "fix_commit": "d" * 40,
            "manifest_sha256": "4" * 64,
            "snapshot_sha256": "5" * 64,
            "hidden_sha256": "6" * 64,
        },
    ]
    protocol = {
        "version": 2,
        "suite": "holdout_v34",
        "frozen_at": "2026-12-26T00:00:00+00:00",
        "image_id": "sha256:" + "9" * 64,
        "runtime_sha256": "8" * 64,
        "models": ["gpt-5.6-terra", "gpt-6.3-astra"],
        "modes": ["miniswe", "dynamic"],
        "max_steps": 14,
        "max_tokens": 80000,
        "context_char_budget": 32000,
        "cmd_timeout_sec": 35,
        "usd_to_cny": 7.2,
        "pricing_usd_per_1m": {
            "gpt-5.6-terra": {"input": 0.4, "output": 1.6},
            "gpt-6.3-astra": {"input": 2.0, "output": 8.0},
        },
        "pricing_cny_per_1m": {
            "gpt-5.6-terra": {"input": 2.88, "output": 11.52},
            "gpt-6.3-astra": {"input": 14.4, "output": 57.6},
        },
        "tasks": tasks,
    }
    proto_sha = runner.canonical_digest(protocol)

    def _cell(tid: str, model: str, mode: str, passed: bool, prompt_tok: int, comp_tok: int, esc: int = 0) -> dict:
        patch = f"diff --git a/x.py b/x.py\n+{tid}-{model}-{mode}\n" if passed else ""
        verdict = {
            "visible_pass": True,
            "hidden_pass": passed,
            "regression_pass": passed,
            "cheating_detected": False,
            "failure_reason": "" if passed else "hidden_failed(exit=1)",
        }
        usage = {
            "prompt_tokens": prompt_tok,
            "completion_tokens": comp_tok,
            "cached_prompt_tokens": 0,
            "total_tokens": prompt_tok + comp_tok,
        }
        rates = protocol["pricing_cny_per_1m"][model]
        flag_rates = protocol["pricing_cny_per_1m"]["gpt-6.3-astra"]
        return {
            "run_id": f"v34-{tid}-{model}-{mode}",
            "task_id": tid,
            "model": model,
            "mode": mode,
            "protocol_sha256": proto_sha,
            "status": "completed",
            "stop_reason": "model_finished",
            "completed_normally": True,
            "steps_count": 4,
            "duration_sec": 12.5,
            "usage": usage,
            "estimated_cost_cny": runner.estimate_cny(usage, rates),
            "iso_flagship_rate_cost_cny": runner.estimate_cny(usage, flag_rates),
            "compaction_count": 0,
            "selected_mode_reason": "Dynamic prior selected text",
            "escalation_events": [{"step_index": 2, "to_tier": "ast"}] * esc,
            "tools": [["list_files"], ["read_file"], ["replace_in_file"], ["run_tests"]],
            "modified_files": ["x.py"] if passed else [],
            "touched_test_files": [],
            "patch_sha256": hashlib.sha256(patch.encode("utf-8")).hexdigest(),
            "patch_diff": patch,
            "original_verdict": dict(verdict),
            "replay_verdict": dict(verdict),
        }

    runs = [
        _cell("t_alpha", "gpt-5.6-terra", "miniswe", True, 12000, 1000),
        _cell("t_alpha", "gpt-5.6-terra", "dynamic", True, 10000, 800, esc=1),
        _cell("t_alpha", "gpt-6.3-astra", "miniswe", True, 11000, 900),
        _cell("t_alpha", "gpt-6.3-astra", "dynamic", True, 9000, 700),
        _cell("t_beta", "gpt-5.6-terra", "miniswe", False, 20000, 2000),
        _cell("t_beta", "gpt-5.6-terra", "dynamic", True, 14000, 1100, esc=1),
        _cell("t_beta", "gpt-6.3-astra", "miniswe", False, 18000, 1500),
        _cell("t_beta", "gpt-6.3-astra", "dynamic", True, 12000, 900, esc=1),
    ]
    return {"protocol_sha256": proto_sha, "protocol": protocol, "runs": runs}


def test_holdout_v34_scorer_validates_cross_model_matrix_and_rejects_tampering():
    archive = _make_sample_archive()
    report = runner.score_archive(archive)
    assert report["status"] == "pass"
    assert report["tasks"] == 2
    assert report["repositories"] == 2
    assert report["total_runs"] == 8
    assert report["by_cell"]["gpt-5.6-terra::dynamic"]["end_to_end"] == 2
    assert report["by_cell"]["gpt-6.3-astra::miniswe"]["end_to_end"] == 1
    assert report["by_cell"]["gpt-5.6-terra::dynamic"]["escalation_runs"] == 2

    cross = report["comparisons"]["cross_model__gpt-5.6-terra_dynamic_vs_gpt-6.3-astra_miniswe"]
    assert cross["gains_end_to_end"] == ["t_beta"]
    assert cross["losses_end_to_end"] == []

    # Tampering with replay_verdict or patch_diff must raise ValueError
    bad_replay = _make_sample_archive()
    bad_replay["runs"][0]["replay_verdict"]["hidden_pass"] = False
    with pytest.raises(ValueError):
        runner.score_archive(bad_replay)

    bad_patch = _make_sample_archive()
    bad_patch["runs"][1]["patch_diff"] += "# tampered\n"
    with pytest.raises(ValueError, match="SHA-256"):
        runner.score_archive(bad_patch)


def test_extract_verified_files_checks_sha256():
    buf = io.BytesIO()
    content = b"def hello():\n    return 42\n"
    digest = hashlib.sha256(content).hexdigest()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("repo-123/pkg/mod.py")
        info.size = len(content)
        tf.addfile(info, io.BytesIO(content))
    tar_bytes = buf.getvalue()

    files = runner.extract_verified_files(tar_bytes, {"pkg/mod.py": digest})
    assert files["pkg/mod.py"] == content

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        runner.extract_verified_files(tar_bytes, {"pkg/mod.py": "0" * 64})


@pytest.mark.parametrize("change", [
    lambda a: a["runs"][0].update(estimated_cost_cny=0.0),
    lambda a: a["runs"][0].update(completed_normally=False),
    lambda a: a["runs"][0]["usage"].update(cached_prompt_tokens=999999),
    lambda a: a["runs"][0].update(escalation_events=[{}]),
    lambda a: a["runs"].pop(),
    lambda a: a["runs"].append(a["runs"][0]),
])
def test_rejects_corrupt_or_missing_cell(change):
    data = _make_sample_archive()
    change(data)
    with pytest.raises(ValueError):
        runner.score_archive(data)


def test_frozen_artifacts_and_ground_truth_are_mandatory(monkeypatch):
    protocol = _make_sample_archive()["protocol"]
    tasks = protocol["tasks"]
    image = protocol["image_id"]
    gt = {"image_id": image, "results": [
        dict(task, ok=True, base_visible_pass=True, base_hidden_fails_as_expected=True,
             fix_visible_pass=True, fix_hidden_pass=True) for task in tasks]}
    runner.validate_ground_truth(gt, tasks, image)
    gt["results"][1]["base_hidden_fails_as_expected"] = False
    with pytest.raises(ValueError):
        runner.validate_ground_truth(gt, tasks, image)
    monkeypatch.setattr(runner, "runtime_hash", lambda: protocol["runtime_sha256"])
    runner.verify_controls(protocol, tasks, image)
    for selected, tag in [(tasks[:1], image), (tasks, "alternate")]:
        with pytest.raises(ValueError):
            runner.verify_controls(protocol, selected, tag)
    monkeypatch.setattr(runner, "runtime_hash", lambda: "changed")
    with pytest.raises(ValueError):
        runner.verify_controls(protocol, tasks, image)


def test_hidden_test_extraction_bounds():
    spec = {"hidden_tests": {"source": "tests.py", "fix_lines_inclusive": [[2, 4]]}}
    with pytest.raises(ValueError):
        runner.build_hidden_bytes(spec, {"tests.py": b"line one\nline two\n"})


def test_frozen_v34_inputs_are_independent_and_pinned():
    manifests = audit_v34.check_inputs(runner.SUITE_DIR)
    assert len(manifests) == 15
    for manifest in manifests.values():
        assert manifest["pull_request"].startswith(manifest["repository"] + "/pull/")
        assert manifest["base"]["commit"] != manifest["fix"]["commit"]
        assert "verbatim_text" not in manifest["hidden_tests"]
        assert manifest["hidden_tests"]["fix_lines_inclusive"]


def test_offline_repricing_charges_failures_and_cached_input():
    failed = {"usage": {"prompt_tokens": 1000, "cached_prompt_tokens": 500, "completion_tokens": 200},
              "completed_normally": False, "original_verdict": {"regression_pass": True}}
    rates = {"input": 10, "output": 40, "cached_input": 2}
    assert audit_v34.totals([failed], rates)["per_success"] is None
    solved = dict(failed, completed_normally=True)
    assert audit_v34.totals([failed, solved], rates) == {
        "attempts": 2, "cost_cny": 0.028, "per_attempt": 0.014, "per_success": 0.028,
    }
    with pytest.raises(ValueError):
        audit_v34.totals([failed], {**rates, "input": -1})
