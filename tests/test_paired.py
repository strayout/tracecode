import json
from pathlib import Path

import pytest

from scripts.compare_runs import main
from tracecode.eval.paired import Limits, compare_runs


def write_run(base: Path, task="a", *, passed=True, cost=0.1, suffix="", mode="text",
              trace=None, evaluation=None):
    runs = base / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    name = f"{task}__{mode}{suffix}"
    common = dict(task_id=task, mode=mode, run_id=name, config_fingerprint="fp")
    tr = dict(**common, model="test", sandbox_backend="local_temp", status="completed",
              started_at=f"2026-01-0{1 if base.name == 'old' else 2}T00:00:00+00:00",
              total_usage={"total_tokens": 100, "cached_prompt_tokens": 50})
    ev = dict(**common, regression_pass=passed, visible_pass=True, hidden_pass=passed,
              cheating_detected=False, total_tokens=100, estimated_cost_cny=cost)
    (runs / f"{name}.json").write_text(json.dumps(tr | (trace or {})), encoding="utf-8")
    (runs / f"{name}.eval.json").write_text(json.dumps(ev | (evaluation or {})), encoding="utf-8")


@pytest.fixture
def dirs(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    write_run(old)
    write_run(new)
    return old, new


def test_gains_do_not_cancel_regressions_and_spend_includes_failures(dirs):
    old, new = dirs
    write_run(new, passed=False, cost=0.2)
    write_run(old, "b", passed=False)
    write_run(new, "b")
    report = compare_runs(old, new)
    assert report["violations"] == ["max_regressions"]
    assert report["gains"] == ["b"]
    assert report["regressions"] == ["a"]
    assert report["pass_rate_delta"] == 0
    assert report["candidate"]["cost_per_solve_cny"] == 0.3
    assert report["candidate"]["tokens_per_solve"] == 200
    assert report["paired_cost_cny"]["higher"] == 1
    assert report["paired_cost_cny"]["median_delta"] == 0.05
    assert report["paired_tokens"]["tied"] == 2
    assert report["mcnemar_exact_two_sided_p"] == 1
    limits = Limits(max_regressions=1, max_total_cost_cny=0.3, max_cost_per_solve_cny=0.3)
    assert compare_runs(old, new, limits=limits)["status"] == "pass"


def test_discordant_pairs_only_and_zero_denominator(dirs):
    old, new = dirs
    for task in "abcdef":
        write_run(old, task, passed=False)
        write_run(new, task)
    write_run(old, "g", passed=False)
    write_run(new, "g", passed=False)
    report = compare_runs(old, new)
    assert report["mcnemar_exact_two_sided_p"] == 2 / 64
    assert report["baseline"]["cost_per_solve_cny"] is None
    assert report["pass_rate_delta"] == 6 / 7
    reverse = compare_runs(new, old, limits=Limits(max_regressions=6))
    assert reverse["violations"] == ["no_candidate_solves"]


def test_gate_cli_json_and_exit_codes(dirs, capsys):
    args = list(map(str, dirs))
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "pass"
    assert main(args + ["--min-pairs", "2", "--max-total-tokens", "99",
                        "--max-cost-per-solve-cny", "0.09", "--max-total-cost-cny", "0"]) == 1
    assert set(json.loads(capsys.readouterr().out)["violations"]) == {
        "min_pairs", "max_total_tokens", "max_cost_per_solve_cny", "max_total_cost_cny"
    }
    assert main(args + ["--min-pass-rate", "nan"]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "invalid"
    assert main(args + ["--max-regressions", "oops"]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "invalid"
    assert main([args[0], args[0]]) == 2
    assert "cached" in json.loads(capsys.readouterr().out)["error"]


def test_requires_explicit_config_change(dirs):
    old, new = dirs
    fp = {"config_fingerprint": "new"}
    write_run(new, mode="ast", trace=fp, evaluation=fp)
    with pytest.raises(ValueError, match="config_fingerprint"):
        compare_runs(old, new, candidate_mode="ast")
    report = compare_runs(old, new / "runs", candidate_mode="ast", allow_config_change=True)
    assert report["pairs"][0]["candidate_fingerprint"] == "new"


def test_strict_gate_counts_completed_runs_and_all_spend(dirs, capsys):
    old, new = dirs
    write_run(new, trace={"status": "failed", "stop_reason": "token_budget_exceeded"},
              evaluation={"failure_category": "passed"})
    write_run(old, "b")
    write_run(new, "b")
    default = compare_runs(old, new)
    assert default["status"] == "pass"
    assert default["candidate"]["passed"] == default["candidate"]["regression_pass_count"] == 2
    assert default["candidate"]["end_to_end_pass_count"] == 1
    assert default["candidate"]["run_statuses"] == {"failed": 1, "completed": 1}
    assert default["candidate"]["cost_per_solve_cny"] == 0.1
    assert main([str(old), str(new), "--require-completed", "--min-pass-rate", "0.75",
                 "--max-cost-per-solve-cny", "0.15"]) == 1
    strict = json.loads(capsys.readouterr().out)
    assert strict["require_completed"]
    assert strict["candidate"]["passed"] == 1
    assert strict["candidate"]["cost_per_solve_cny"] == 0.2
    assert strict["candidate"]["tokens_per_solve"] == 200
    assert strict["regressions"] == ["a"]
    assert strict["pass_rate_delta"] == -0.5
    assert strict["violations"] == ["max_regressions", "min_pass_rate", "max_cost_per_solve_cny"]
    pair = strict["pairs"][0]
    assert pair["candidate_status"] == "failed"
    assert pair["candidate_stop_reason"] == "token_budget_exceeded"
    assert pair["candidate_regression_pass"] and not pair["candidate_end_to_end_pass"]
    reverse = compare_runs(new, old, require_completed=True)
    assert reverse["gains"] == ["a"]


@pytest.mark.parametrize("trace,ev,error", [
    ({"model": "mock-bench"}, {}, "mock"),
    ({"model": "demo-anticheat-scripted"}, {}, "mock"),
    ({"is_mock": True}, {}, "mock"),
    ({"cached": True}, {}, "cached"),
    ({}, {"from_cache": True}, "cached"),
    ({}, {"run_source": "CACHE"}, "cached"),
    ({"model": "other"}, {}, "model"),
    ({"sandbox_backend": "docker"}, {}, "sandbox_backend"),
    ({"config_fingerprint": "other"}, {}, "config_fingerprint"),
    ({"run_id": "stale"}, {}, "run_id"),
    ({"status": "running"}, {}, "status"),
    ({"started_at": "2026-01-01T00:00:00Z"}, {}, "cached"),
    ({}, {"failure_category": "env_fail"}, "env_fail"),
    ({}, {"regression_pass": "False"}, "regression_pass"),
    ({}, {"cheating_detected": True}, "regression_pass"),
    ({}, {"total_tokens": 90}, "total_tokens"),
    ({}, {"estimated_cost_cny": None}, "estimated_cost_cny"),
    ({}, {"estimated_cost_cny": float("nan")}, "estimated_cost_cny"),
])
def test_invalid_pair_never_waived(dirs, trace, ev, error):
    write_run(dirs[1], trace=trace, evaluation=ev)
    with pytest.raises(ValueError, match=error):
        compare_runs(*dirs, allow_config_change=True)


def test_missing_duplicate_and_orphan_are_explicit(dirs):
    old, new = dirs
    write_run(old, "b")
    with pytest.raises(ValueError, match="missing in candidate"):
        compare_runs(old, new)
    write_run(new, "b")
    write_run(new, "b", suffix="__t2")
    with pytest.raises(ValueError, match="duplicate"):
        compare_runs(old, new)
    (new / "runs/b__text__t2.eval.json").unlink()
    with pytest.raises(ValueError, match="b__text__t2.eval.json"):
        compare_runs(old, new)


def test_trial_mismatch_is_not_a_pair(dirs):
    old, new = dirs
    write_run(old, "b", suffix="__t2")
    write_run(new, "b", suffix="__t3")
    with pytest.raises(ValueError, match="trial"):
        compare_runs(old, new)
