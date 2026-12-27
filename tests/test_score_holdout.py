import hashlib
import json
import subprocess
import sys

import pytest

from scripts import score_holdout as holdout


def seal(data):
    body = json.dumps(data["protocol"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    data["protocol_sha256"] = hashlib.sha256(body.encode()).hexdigest()
    for run in data["runs"]:
        run["protocol_sha256"] = data["protocol_sha256"]
    return data


def archive(n=2):
    protocol = dict(version=1, model="sample", image_id="sha256:" + "e" * 64, max_steps=12,
                    max_tokens=65000, context_char_budget=32000, modes=["text", "ast"],
                    pricing_cny_per_1m={"input": 14.4, "output": 57.6}, tasks=[], note="冻结")
    data = {"protocol": protocol, "runs": []}
    for i in range(n):
        task = f"task-{i}"
        repo = "https://github.com/example/project"
        protocol["tasks"].append(dict(task_id=task, repository=repo, pull_request=f"{repo}/pull/{i+1}",
                                      snapshot_sha256=f"{i:064x}", hidden_sha256="c" * 64))
        for mode in protocol["modes"]:
            tokens = 2000 if mode == "text" else 1000
            patch = "same diff in both modes\n"
            verdict = dict(visible_pass=True, hidden_pass=True, regression_pass=True,
                           cheating_detected=False, failure_reason="")
            data["runs"].append(dict(
                task_id=task, mode=mode, status="completed", stop_reason="model_finished",
                steps_count=5, duration_sec=12.5, patch_diff=patch,
                patch_sha256=hashlib.sha256(patch.encode()).hexdigest(),
                usage=dict(prompt_tokens=tokens, completion_tokens=100, total_tokens=tokens+100,
                           cached_prompt_tokens=1000),
                original_verdict=verdict, replay_verdict=dict(verdict, extra="allowed"),
            ))
    return seal(data)


def reject_patch(run):
    for key in ("original_verdict", "replay_verdict"):
        run[key].update(hidden_pass=False, regression_pass=False, failure_reason="hidden_failed(exit=1)")


def test_cost_denominators_replay_and_noncompletion():
    data = archive()
    ast = data["runs"][1]
    ast.update(status="failed", stop_reason="token_budget_exceeded")
    ast["usage"].update(prompt_tokens=65000, total_tokens=65100)
    reject_patch(data["runs"][3])
    data["runs"].reverse()
    result = holdout.score(data)
    assert result["status"] == "fail"
    assert result["repositories"] == 1 and result["tasks"] == 2
    assert result["regressions"] == ["task-0", "task-1"]
    assert result["by_mode"]["ast"] == dict(
        attempts=2, replay_matched=2, patch_pass=1, end_to_end=0, total_tokens=66200,
        total_cost_cny=0.96192, cost_per_attempt_cny=0.48096, cost_per_patch_pass_cny=0.96192,
        cost_per_end_to_end_cny=None,
    )
    assert result["paired"]["end_to_end"]["two_sided_p"] == 0.5
    assert result["paired"]["patch_pass"]["losses"] == 1
    assert result["paired"]["tokens"]["ties"] == 0
    assert "—" in holdout.markdown(result)


def test_sign_test_excludes_ties_and_compares_one_pair_per_task():
    data = archive(7)
    for run in data["runs"][:12:2]:
        reject_patch(run)
    result = holdout.score(data)
    assert result["status"] == "pass"
    assert result["paired"]["end_to_end"] == dict(wins=6, losses=0, ties=1, two_sided_p=2/64)
    assert result["paired"]["cost_cny"]["wins"] == 7
    assert result["paired"]["tokens"]["wins"] == 7


@pytest.mark.parametrize("change, message", [
    (lambda d: d["runs"].pop(), "missing ast"),
    (lambda d: d["runs"].append(d["runs"][0]), "duplicate run"),
    (lambda d: d["runs"][0].update(task_id="extra"), "unexpected"),
    (lambda d: d["runs"][0].update(mode="auto"), "unexpected"),
    (lambda d: d["protocol"].update(max_tokens=99999), "protocol_sha256"),
    (lambda d: d["runs"][0].update(protocol_sha256="bad"), "protocol_sha256"),
    (lambda d: d["runs"][0].update(model="other"), "model"),
    (lambda d: d["runs"][0].update(max_steps=8), "max_steps"),
    (lambda d: d["runs"][0].update(image_id="different"), "image_id"),
    (lambda d: d["runs"][0].update(cached=True), "cached"),
    (lambda d: d["runs"][0].update(status="failed"), "stop_reason"),
    (lambda d: d["runs"][0].update(patch_diff="changed"), "patch_sha256"),
    (lambda d: d["runs"][0].update(duration_sec=float("inf")), "duration_sec"),
    (lambda d: d["runs"][0]["usage"].update(prompt_tokens=True), "prompt_tokens"),
    (lambda d: d["runs"][0]["usage"].update(cached_prompt_tokens=3000), "usage"),
    (lambda d: d["runs"][0]["usage"].update(total_tokens=0), "usage"),
    (lambda d: d["runs"][0]["usage"].update(prompt_tokens=0, completion_tokens=0,
                                           total_tokens=0, cached_prompt_tokens=0), "usage"),
    (lambda d: d["runs"][0].update(patch_diff="", patch_sha256=hashlib.sha256(b"").hexdigest()), "empty"),
    (lambda d: d["runs"][0].update(tools=[["read_file"]]), "tool sequence"),
    (lambda d: d["runs"][0].update(run_id="only-one"), "missing run_id"),
    (lambda d: [r.update(run_id="same") for r in d["runs"]], "duplicate run_id"),
    (lambda d: d["runs"][0].pop("replay_verdict"), "replay_verdict"),
    (lambda d: d["runs"][0]["replay_verdict"].update(failure_reason="unexpected"), "replay mismatch"),
    (lambda d: d["runs"][0]["original_verdict"].update(cheating_detected=True), "regression_pass"),
    (lambda d: d["runs"][0]["replay_verdict"].update(hidden_pass=1), "hidden_pass"),
])
def test_invalid_evidence(change, message):
    data = archive()
    change(data)
    with pytest.raises(ValueError, match=message):
        holdout.score(data)


def test_duplicate_pr_under_distinct_ids_is_not_an_independent_task():
    data = archive()
    tasks = data["protocol"]["tasks"]
    tasks[1]["pull_request"] = tasks[0]["pull_request"]
    with pytest.raises(ValueError, match="duplicate pull_request"):
        holdout.score(seal(data))


def test_cli_exit_codes_and_standalone_markdown(tmp_path, capsys):
    data = archive()
    reject_patch(data["runs"][1])
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert holdout.main([str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "fail"
    proc = subprocess.run([sys.executable, "-B", holdout.__file__, str(path), "--format", "markdown", "--gate"],
                          cwd=tmp_path, capture_output=True, text=True, encoding="utf-8")
    assert proc.returncode == 1, proc.stderr
    assert "端到端" in proc.stdout and "task-0" in proc.stdout
    assert list(tmp_path.iterdir()) == [path]
    path.write_text('{"runs":[],"runs":[]}', encoding="utf-8")
    assert holdout.main([str(path)]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "invalid"
