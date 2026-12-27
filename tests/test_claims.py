"""Read the actual archive. Inject inconsistent values in memory only."""

import json

import pytest

from scripts import check_claims as claims


def test_published_claims_and_denominators():
    report = claims.audit()
    upstream = report["upstream"]
    assert len(upstream["repositories"]) == 3 and upstream["prs"] == 4
    assert upstream["archived_verdicts_matched"] == upstream["runs"] == 13
    assert (upstream["patch_pass"], upstream["end_to_end"]) == (9, 8)
    assert (upstream["empty_patches"], upstream["distinct_nonempty_patches"]) == (3, 6)
    v3 = report["v30"]
    assert sum(x["cache_hits"] for x in v3.values()) == 36
    assert sum(x["live_runs"] for x in v3.values()) == 48
    for mode, passed, completed in [("miniswe", 20, 19), ("text", 24, 24)]:
        stats = v3["realworld_multitrial::" + mode]
        assert (stats["regression_pass_count"], stats["end_to_end"]) == (passed, completed)
        assert stats["unique_tasks_solved"] == 8
    assert report["multitrial_text_vs_miniswe"] == {
        "wins": 4, "losses": 0, "ties": 4, "two_sided_p": 0.125,
        "cost_per_attempt_delta_pct": -12.86, "cost_per_solved_delta_pct": -27.38,
    }
    assert v3["recovery::goal"]["end_to_end"] == 4
    assert v3["longhorizon::auto"]["corrected_tokens"] == 387673
    assert report["v31"]["longhorizon::auto"]["corrected_tokens"] == 285746
    assert report["router_vs_adjusted_upper_estimate"]["cost_delta_pct"] == -28.08
    compare = report["tooling_comparison"]
    assert compare["v31"]["solved"] == compare["v32"]["solved"] == 4
    assert (compare["pairs"], compare["token_delta_pct"], compare["cost_delta_pct"]) == (6, 12.7, 18.63)


@pytest.mark.parametrize("filename,keys,value,error", [
    ("suite_runs_v32.json", ("max_steps",), 25, "v32.max_steps"),
    ("suite_runs_v32.json", ("tasks", 0, "hidden_test_sha256"), "unrelated", "hidden_test_sha256"),
    ("v31_vs_v32_comparison.json", ("rows", 0, "v32_tokens"), 1, "tokens"),
    ("runs.json", ("verified_replay", "verdicts_matched"), 3, "verdicts_matched"),
    ("runs.json", ("rounds", 0, "runs", 0, "completed_normally"), True, "completed_normally"),
    ("suite_runs.json", ("tasks", 0, "runs", 0, "patch_diff"), "", "patch_sha256"),
    ("suite_runs.json", ("tasks", 0, "runs", 0, "estimated_cost_cny"), 0, "estimated_cost_cny"),
    ("suite_runs.json", ("tasks", 1, "task_id"), "boltons-513", "upstream PRs"),
    ("suite_runs.json", ("tasks", 0, "runs", 1, "mode"), "text", "bottle-1449"),
    ("boltons-513.json", ("repository",), "https://github.com/fork/boltons", "boltons-513"),
    ("rw_01_url_header_parser__miniswe__t1.eval.json", ("regression_pass",), True, "regression_pass"),
    ("rw_01_url_header_parser__miniswe__t1.json", ("status",), "failed", "run_status"),
    ("summary.json", ("suites", "realworld_multitrial", "by_mode", "miniswe", "cost_per_solved_task_cny"),
     0.4163, "cost_per_solved_task_cny"),
    ("subagent_token_accounting.json", ("by_suite_mode", "longhorizon::auto", "true_total_tokens"),
     352524, "true_total_tokens"),
    ("router_v30_to_v31_gate.json", ("gate", "baseline", "end_to_end_pass_count"), 5, "end_to_end"),
    ("paired_gates.json", ("longhorizon_text_vs_explore", "status"), "pass", "gate.status"),
])
def test_inconsistent_archives_fail_closed(monkeypatch, capsys, filename, keys, value, error):
    read = claims.read

    def altered(path):
        data = read(path)
        if path.name == filename:
            target = data
            for key in keys[:-1]:
                target = target[key]
            target[keys[-1]] = value
        return data

    monkeypatch.setattr(claims, "read", altered)
    assert claims.main() == 1
    assert error in json.loads(capsys.readouterr().out)["error"]


def test_reused_execution_cannot_be_an_independent_trial(monkeypatch):
    read = claims.read

    def duplicate(path):
        data = read(path)
        if path.name == "rw_01_url_header_parser__miniswe__t2.json":
            first = read(path.with_name(path.name.replace("__t2", "__t1")))
            data["started_at"] = first["started_at"]
        return data

    monkeypatch.setattr(claims, "read", duplicate)
    with pytest.raises(ValueError, match="repeated execution"):
        claims.audit()
