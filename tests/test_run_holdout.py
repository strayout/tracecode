from __future__ import annotations

import hashlib

import pytest

from scripts import run_holdout as runner
from tracecode.models import RunTrace, TaskSpec


def test_holdout_tree_hash_ignores_directory_and_mtime_but_not_contents(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for root in (a, b):
        root.mkdir()
        (root / "module.py").write_bytes(b"abc")
    assert runner.tree_hash(a) == runner.tree_hash(b)
    (b / "module.py").write_bytes(b"abd")
    assert runner.tree_hash(a) != runner.tree_hash(b)
    (b / "module.py").rename(b / "test.py")
    (b / "test.py").write_bytes(b"abc")
    assert runner.tree_hash(a) != runner.tree_hash(b)


def test_holdout_protocol_binds_sources_and_normalized_manifests():
    protocol = runner.read(runner.CASES / "protocol.json")
    assert [t["task_id"] for t in protocol["tasks"]] == list(runner.IDS)
    assert protocol["modes"] == ["text", "ast"]
    assert len({t["repository"] for t in protocol["tasks"]}) == len(runner.IDS)
    for task in protocol["tasks"]:
        folder = runner.CASES / task["task_id"]
        manifest = runner.read(folder / "manifest.json")
        assert runner.digest(manifest) == task["manifest_sha256"]
        for key in ("repository", "pull_request"):
            assert manifest[key] == task[key]
        for version in ("base", "fix"):
            ref = manifest[version]
            assert ref["commit"] == task[version + "_commit"]
            assert all(len(h) == 64 for h in ref["sha256"].values())
        assert (folder / "LICENSE").is_file()


def test_holdout_preserves_completed_trace_on_resume_and_rejects_changed_config(tmp_path):
    protocol = {"model": "model", "max_steps": 12}
    task = TaskSpec(task_id="abc", title="A", description="d", repo_dir="repo", hidden_tests_dir="hidden")
    trace = RunTrace(task_id="abc", mode="text", model="model", run_id="a", sandbox_backend="docker_wsl",
                     finished_at="2026-01-01T00:00:00+00:00",
                     status="completed", stop_reason="model_finished", config_fingerprint=runner.digest(protocol))
    (tmp_path / "traces").mkdir()
    path = tmp_path / "traces" / "abc__text.json"
    runner.write_record(path, trace.model_dump(mode="json"))
    assert runner.run_case(tmp_path, task, "text", protocol, None, None) == trace
    with pytest.raises(ValueError, match="frozen"):
        runner.run_case(tmp_path, task, "text", {**protocol, "max_steps": 13}, None, None)
    trace.finished_at = None
    runner.write_record(path, trace.model_dump(mode="json"))
    with pytest.raises(RuntimeError, match="Inspect"):
        runner.run_case(tmp_path, task, "text", protocol, None, None)


def test_published_holdout_has_exactly_one_fresh_run_per_cell():
    archive = runner.read(runner.CASES / "evidence.json")
    assert archive["protocol"] == runner.read(runner.CASES / "protocol.json")
    assert archive["protocol_sha256"] == runner.digest(archive["protocol"])
    summary = runner.score(archive)
    assert summary["tasks"] == summary["repositories"] == 3
    assert len({row["run_id"] for row in archive["runs"]}) == 6
    for row in archive["runs"]:
        assert row["usage"]["total_tokens"] > 0
        assert len(row["tools"]) == row["steps_count"]
        assert row["patch_sha256"] == hashlib.sha256(row["patch_diff"].encode()).hexdigest()


@pytest.mark.parametrize("change", ["protocol", "patch", "mode", "missing", "duplicate", "wrong_replay"])
def test_replay_rejects_invalid_evidence_before_or_during_testing(change, monkeypatch):
    archive = runner.read(runner.CASES / "evidence.json")
    row = archive["runs"][0]
    if change == "protocol":
        archive["protocol"]["model"] += "-other"
    elif change == "missing":
        archive["runs"].pop()
    elif change == "duplicate":
        archive["runs"].append(row)
    elif change == "patch":
        row["patch_diff"] += "# changed"
    elif change == "mode":
        row["mode"] = "unexpected"
    else:
        row["replay_verdict"]["hidden_pass"] = not row["replay_verdict"]["hidden_pass"]

    def evaluate(task, trace, *args):
        assert change == "wrong_replay"
        return next(r["original_verdict"] for r in archive["runs"]
                    if r["task_id"] == trace.task_id and r["mode"] == trace.mode)

    monkeypatch.setattr(runner, "evaluate", evaluate)
    with pytest.raises(ValueError):
        runner.replay(dict.fromkeys(runner.IDS), archive, None, 1)



def test_only_fresh_candidates_can_omit_previous_replay(monkeypatch):
    archive = runner.read(runner.CASES / "evidence.json")
    for row in archive["runs"]:
        del row["replay_verdict"]
    tasks = dict.fromkeys(runner.IDS)
    with pytest.raises(ValueError, match="replay_verdict"):
        runner.replay(tasks, archive, None, 1)
    verdicts = {(r["task_id"], r["mode"]): r["original_verdict"] for r in archive["runs"]}
    monkeypatch.setattr(runner, "evaluate", lambda task, tr, *args: verdicts[tr.task_id, tr.mode])
    verified = runner.replay(tasks, archive, None, 1, candidate=True)
    assert verified == runner.read(runner.CASES / "evidence.json")


def test_compatibility_probe_is_bound_to_the_archived_patches():
    probe = runner.read(runner.CASES / "compatibility.json")
    evidence = runner.read(runner.CASES / "evidence.json")
    manifest = runner.read(runner.CASES / probe["task_id"] / "manifest.json")
    assert probe["post_hoc"] is True
    assert probe["protocol_sha256"] == evidence["protocol_sha256"]
    assert probe["image_id"] == evidence["protocol"]["image_id"]
    assert probe["fixed_sha256"] == manifest["fix"]["sha256"]["src/humanize/filesize.py"]
    assert probe["patches"] == {r["mode"]: r["patch_sha256"] for r in evidence["runs"]
                                if r["task_id"] == probe["task_id"]}
    values = probe["outputs"]
    assert all(len(rows) == len(probe["cases"]) == 5 for rows in values.values())
    assert values["text"] == values["upstream"]
    assert [i for i, r in enumerate(values["text"]) if r.get("error") == "ValueError"] == [1, 2, 4]
    assert values["ast"][:3] == values["base"][:3]
    assert values["ast"][4] == {"value": "~1.0 MB"}
