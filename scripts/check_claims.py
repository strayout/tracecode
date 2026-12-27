"""Read-only consistency check of the published upstream and V3 evidence.

No downloads, Docker, model calls or artifact writes. A successful check means
the archived records agree, not that the tests were re-executed or that a
measured difference generalizes beyond these tasks.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime
from pathlib import Path


BENCHMARKS = Path(__file__).resolve().parents[1] / "benchmarks"
PR_IDS = {"boltons-513", "boltons-475", "bottle-1449", "packaging-1504"}
MATRIX = {
    "realworld_multitrial": ("realworld", 8, 3, ("miniswe", "text")),
    "longhorizon": ("longhorizon", 6, 1, ("text", "explore", "auto")),
    "recovery": ("recovery", 6, 1, ("text", "goal", "auto")),
}
VERDICT = ["visible_pass", "hidden_pass", "regression_pass", "cheating_detected", "failure_reason"]
SUB_USAGE = re.compile(r"Tokens spent:\s*(\d+)\s*\(prompt=(\d+),\s*completion=(\d+)\)")


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def check(actual, expected, label: str) -> None:
    if type(actual) is not type(expected) or actual != expected:
        raise ValueError(f"{label}: expected {expected!r}, got {actual!r}")


def fields(data, label, **expected):
    for key, value in expected.items():
        check(data[key], value, f"{label}.{key}")


def verdict(record, label):
    for key in VERDICT[:-1]:
        check(type(record[key]) is bool, True, f"{label}.{key}")
    passed = record["visible_pass"] and record["hidden_pass"] and not record["cheating_detected"]
    check(record["regression_pass"], passed, f"{label}.regression_pass")
    return passed


def estimate(usage, rates):
    prompt, completion = usage["prompt_tokens"], usage["completion_tokens"]
    for value in (prompt, completion, usage["cached_prompt_tokens"]):
        check(type(value) is int and value >= 0, True, "token count")
    check(usage["cached_prompt_tokens"] <= prompt, True, "prompt cache")
    check(usage["total_tokens"], prompt + completion, "total_tokens")
    return round((prompt * rates["input"] + completion * rates["output"]) / 1e6, 6)


def upstream(root):
    one, suite = (read(root / "evidence" / name) for name in ("runs.json", "suite_runs.json"))
    entries = [one, *suite["tasks"]]
    check({x["task_id"] for x in entries}, PR_IDS, "upstream PRs")
    check(len(entries), len(PR_IDS), "upstream entries")
    check([r["round"] for r in one["rounds"]], [1, 2], "boltons-513 rounds")
    repos, patches, totals, by_pr = set(), set(), Counter(), {}
    for archive, count in ((one, 4), (suite, 9)):
        fields(archive, "upstream", model="gpt-6.3-astra", sandbox_backend="docker_wsl")
        fields(archive["verified_replay"], "verified_replay", evaluation="separate_worktrees",
               model_calls=0, verdicts_checked=count, verdicts_matched=count, compared_fields=VERDICT)
        check(archive["verified_replay"]["docker_image_id"], suite["docker_image_id"], "replay image")
    for entry in entries:
        task = entry["task_id"]
        manifest = read(root / f"{task}.json")
        check(manifest["task"]["task_id"], task, "manifest ID")
        repo = manifest["repository"].rstrip("/")
        repos.add(repo)
        check(manifest["pull_request"], f"{repo}/pull/{task.rsplit('-', 1)[1]}", task)
        check(repo.rsplit("/", 1)[-1], task.rsplit("-", 1)[0], f"{task}.repository")
        fields(entry, task, base_commit=manifest["base"]["commit"], fix_commit=manifest["fix"]["commit"])
        if entry is not one:
            fields(entry, task, manifest=f"{task}.json", repository=repo,
                   pull_request=manifest["pull_request"], source_loc=manifest["source_loc"])
        prices = (one if entry is one else suite)["cost_assumptions"]
        check(prices["cache_discount_applied"], False, "archive pricing")
        rates = {k: prices[f"{k}_cost_per_1m_usd"] * prices["usd_to_cny"] for k in ("input", "output")}
        groups = one["rounds"] if entry is one else [entry]
        modes = ["ast", "text"] if entry is one else ["ast", "miniswe", "text"]
        by_pr[task] = []
        for group in groups:
            check(sorted(r["mode"] for r in group["runs"]), modes, task)
            for r in group["runs"]:
                label = f"{task}.{r['mode']}"
                digest = hashlib.sha256(r["patch_diff"].encode()).hexdigest()
                check(r["patch_sha256"], digest, f"{label}.patch_sha256")
                if r["patch_diff"]:
                    patches.add(digest)
                passed = verdict(r["original_verdict"], label)
                normal = r["status"] == "completed" and r["stop_reason"] == "model_finished"
                fields(r, label, completed_normally=normal, estimated_cost_cny=estimate(r["usage"], rates))
                totals.update(runs=1, empty_patches=int(not r["patch_diff"]),
                              patch_pass=int(passed), end_to_end=int(normal and passed))
                by_pr[task].append(dict(round=group.get("round", 1), mode=r["mode"], patch_pass=passed,
                                        stop_reason=r["stop_reason"], end_to_end=normal and passed))
    check(len(repos), 3, "repositories")
    total = sum(r["estimated_cost_cny"] for x in suite["tasks"] for r in x["runs"])
    check(suite["matrix_total_cost_cny"], round(total, 4), "suite cost")
    return {**totals, "repositories": sorted(repos), "prs": len(entries), "distinct_nonempty_patches": len(patches),
            "archived_verdicts_matched": sum(x["verified_replay"]["verdicts_matched"] for x in (one, suite)),
            "by_pr": by_pr}


def subagent_usage(trace, rates):
    tokens, cost = 0, 0.0
    for step in trace["steps"]:
        for tool in step["tool_results"]:
            if tool["name"] != "explore_codebase":
                continue
            if not tool["ok"] and str(tool["error"]).startswith("Tool call not executed:"):
                continue
            match = SUB_USAGE.search(tool["output"])
            if not match:
                raise ValueError(f"{trace['run_id']}: missing subagent usage")
            n, prompt, completion = map(int, match.groups())
            check(n, prompt + completion, trace["run_id"])
            tokens += n
            cost += (prompt * rates["input"] + completion * rates["output"]) / 1e6
    return tokens, cost


def verify_trial(trace, ev, row, name, task, mode, suite, trial, summary, seen, rates):
    for record in (trace, ev, row):
        fields(record, name, task_id=task, mode=mode, run_id=name)
    fields(trace, name, model=summary["model"], sandbox_backend=summary["sandbox_backend"])
    check(bool(trace["config_fingerprint"]), True, f"{name}.config_fingerprint")
    identity = (task, datetime.fromisoformat(trace["started_at"]))
    check(identity in seen, False, f"{name} repeated execution")
    seen.add(identity)
    usage = trace["total_usage"]
    fields(ev, name, total_tokens=usage["total_tokens"], config_fingerprint=trace["config_fingerprint"],
           estimated_cost_cny=estimate(usage, rates), cached_prompt_tokens=usage["cached_prompt_tokens"])
    passed = verdict(ev, name)
    check(trace["status"] in ("completed", "failed", "aborted"), True, f"{name}.status")
    check(row["cached"] in ("True", "False"), True, f"{name}.cached")
    fields(row, name, suite=suite, trial=str(trial), run_status=trace["status"],
           stop_reason=trace["stop_reason"], estimated_cost_cny=str(ev["estimated_cost_cny"]),
           total_tokens=str(ev["total_tokens"]), regression_pass=str(passed))
    return passed


def matrix(root, specs, rates, seen):
    summary = read(root / "summary.json")
    fields(summary, root.name, model="gpt-6.3-astra", sandbox_backend="docker_wsl")
    with (root / "results.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    index = {r["run_id"]: r for r in rows}
    check(len(index), len(rows), "unique CSV run IDs")
    report, scores = {}, {}
    for suite, (folder, size, trials, modes) in specs.items():
        tasks = sorted(read(p)["task_id"] for p in (BENCHMARKS / f"tasks_{folder}").glob("*/task.json"))
        check(len(set(tasks)), size, suite)
        directory = root / suite / "runs"
        expected_files = set()
        for mode in modes:
            label = f"{suite}::{mode}"
            by_task, by_trial, status = Counter(), Counter(), Counter()
            cost = sub_cost = 0.0
            cached = tokens = sub_tokens = strict = 0
            for task in tasks:
                fingerprints = set()
                for trial in range(1, trials + 1):
                    name = f"{task}__{mode}" + (f"__t{trial}" if trials > 1 else "")
                    expected_files.update((name + ".json", name + ".eval.json"))
                    trace, ev = read(directory / (name + ".json")), read(directory / (name + ".eval.json"))
                    row = index.pop(name)
                    passed = verify_trial(trace, ev, row, name, task, mode, suite, trial, summary, seen, rates)
                    fingerprints.add(trace["config_fingerprint"])
                    cached += row["cached"] == "True"
                    by_task[task] += passed
                    by_trial[trial] += passed
                    status[trace["stop_reason"]] += 1
                    strict += passed and trace["status"] == "completed"
                    cost += ev["estimated_cost_cny"]
                    tokens += ev["total_tokens"]
                    # Only V3.0 predates the subagent usage roll-up.
                    if root.name == "v3_eval":
                        extra_tokens, extra_cost = subagent_usage(trace, rates)
                        sub_tokens += extra_tokens
                        sub_cost += extra_cost
                check(len(fingerprints), 1, f"{task}.{mode}.trial configurations")
            runs, solved, unique = size * trials, sum(by_task.values()), sum(n > 0 for n in by_task.values())
            if trials > 1:
                check(cached, 0, f"{label} cached trials")
            metrics = dict(actual_runs=runs, trials=trials, expected_tasks=size, cache_hits=cached,
                           live_runs=runs - cached, regression_pass_count=solved, unique_tasks_solved=unique,
                           trial_pass_rates=[round(by_trial[i] / size, 4) for i in range(1, trials + 1)],
                           pass_at_k=round(unique / size, 4), pass_at_1_mean=round(solved / runs, 4),
                           total_tokens=tokens, avg_tokens=round(tokens / runs, 1), total_cost_cny=round(cost, 4),
                           cost_per_solved_task_cny=round(cost / solved, 4) if solved else None)
            fields(summary["suites"][suite]["by_mode"][mode], label, **metrics)
            if trials == 3:
                check(summary["suites"][suite]["by_mode"][mode]["pass_at_3"], metrics["pass_at_k"], label)
            report[label] = dict(**metrics, end_to_end=strict, stop_reasons=dict(status),
                                 cost_per_attempt_cny=round(cost / runs, 4), subagent_tokens=sub_tokens,
                                 recorded_cny=round(cost, 6), adjusted_cny=round(cost + sub_cost, 8),
                                 corrected_tokens=tokens + sub_tokens, cost_upper_cny=round(cost + sub_cost, 4))
            scores[label] = by_task
        check({p.name for p in directory.glob("*.json")}, expected_files, suite)
    check(len(index), 0, "unexpected CSV records")
    cached = sum(r["cached"] == "True" for r in rows)
    fields(summary, root.name, expected_total_runs=len(rows), actual_total_runs=len(rows),
           cache_hits_total=cached, live_runs_total=len(rows) - cached,
           matrix_total_cost_cny=round(sum(float(r["estimated_cost_cny"]) for r in rows), 4))
    return report, scores


def task_sign_test(before, after):
    """Each task votes once, using its success count across all three attempts."""
    wins = sum(after[t] > n for t, n in before.items())
    losses = sum(after[t] < n for t, n in before.items())
    n = wins + losses
    tail = sum(math.comb(n, i) for i in range(min(wins, losses) + 1))
    return dict(wins=wins, losses=losses, ties=len(before) - n, two_sided_p=min(1.0, 2 * tail / (1 << n)))


def gate(data, baseline, candidate, before, after):
    losses = sorted(t for t in before if before[t] > after[t])
    gains = sorted(t for t in before if before[t] < after[t])
    fields(data, "gate", regressions=losses, gains=gains, pair_count=len(before), require_completed=False,
           status="fail" if losses else "pass", exit_code=int(bool(losses)),
           mcnemar_exact_two_sided_p=float(task_sign_test(before, after)["two_sided_p"]))
    for side, stats in (("baseline", baseline), ("candidate", candidate)):
        fields(data[side], side, regression_pass_count=stats["regression_pass_count"],
               end_to_end_pass_count=stats["end_to_end"], total_tokens=stats["total_tokens"],
               total_cost_cny=stats["recorded_cny"])


def tooling_comparison(root):
    """Compare identical task/mode pairs only. A valid report may show a regression."""
    old = read(root / "suite_runs.json")
    new = read(root / "suite_runs_v32.json")
    report = read(root / "v31_vs_v32_comparison.json")
    for key in ("model", "docker_image_id", "max_steps", "max_tokens", "cost_assumptions"):
        check(new[key], old[key], f"v32.{key}")
    prior = {t["task_id"]: t for t in old["tasks"]}
    check(sorted(t["task_id"] for t in new["tasks"]), sorted(prior), "v32 tasks")
    rows = {(r["task_id"], r["mode"]): r for r in report["rows"]}
    pairs = len(prior) * 2
    check(len(report["rows"]), pairs, "comparison rows")
    fields(new["verified_replay"], "v32 replay", model_calls=0, verdicts_checked=pairs,
           verdicts_matched=pairs, docker_image_id=old["docker_image_id"], compared_fields=VERDICT)
    prices = old["cost_assumptions"]
    rates = {k: prices[f"{k}_cost_per_1m_usd"] * prices["usd_to_cny"] for k in ("input", "output")}
    totals = {version: Counter() for version in ("v31", "v32")}
    regressions = []
    for task in new["tasks"]:
        tid = task["task_id"]
        base = prior[tid]
        for key in ("manifest", "base_commit", "fix_commit", "hidden_test_sha256", "repository", "pull_request"):
            check(task[key], base[key], f"v32.{tid}.{key}")
        check(sorted(r["mode"] for r in task["runs"]), ["ast", "text"], tid)
        for r in task["runs"]:
            mode = r["mode"]
            before = next(a for a in base["runs"] if a["mode"] == mode)
            row = rows[tid, mode]
            outcomes = []
            for version, run in (("v31", before), ("v32", r)):
                label = f"{version}.{tid}.{mode}"
                normal = run["status"] == "completed" and run["stop_reason"] == "model_finished"
                cost = estimate(run["usage"], rates)
                passed = verdict(run["original_verdict"], label)
                tokens = run["usage"]["total_tokens"]
                fields(run, label, completed_normally=normal, estimated_cost_cny=cost,
                       patch_sha256=hashlib.sha256(run["patch_diff"].encode()).hexdigest())
                check(row[version + "_pass"], passed, label + ".pass")
                check(row[version + "_tokens"], tokens, label + ".tokens")
                check(row[version + "_cost_cny"], round(cost, 4), label + ".cost")
                totals[version].update(tokens=tokens, cny=cost, passed=int(passed), solved=int(normal and passed))
                outcomes.append(normal and passed)
            if outcomes == [True, False]:
                regressions.append(f"{tid}/{mode}")
    a, b = totals.values()
    delta = round(100 * (b["tokens"] / a["tokens"] - 1), 2)
    fields(report, "comparison", total_pairs=pairs, replay_checked=pairs, replay_matched=pairs,
           v31_passed=a["passed"], v32_passed=b["passed"], v31_total_tokens=a["tokens"],
           v32_total_tokens=b["tokens"], total_token_delta_pct=delta,
           v31_total_cost_cny=round(a["cny"], 4), v32_total_cost_cny=round(b["cny"], 4))
    check(new["matrix_total_cost_cny"], round(b["cny"], 4), "v32 matrix cost")
    return dict(pairs=pairs, **totals, regressions=regressions, token_delta_pct=delta,
                cost_delta_pct=round(100 * (b["cny"] / a["cny"] - 1), 2))


def audit():
    archived = upstream(BENCHMARKS / "upstream")
    root = BENCHMARKS / "results" / "v3_eval"
    accounting = read(root / "subagent_token_accounting.json")
    rates, seen = accounting["pricing_cny_per_1m"], set()
    old, scores = matrix(root, MATRIX, rates, seen)
    new, new_scores = matrix(root / "longhorizon_v31_auto", {"longhorizon": ("longhorizon", 6, 1, ("auto",))},
                             rates, seen)
    check(set(accounting["by_suite_mode"]), {k for k in old if not k.startswith("realworld")}, "accounting")
    for label, record in accounting["by_suite_mode"].items():
        stats = old[label]
        fields(record, label, parent_tokens=stats["total_tokens"], subagent_tokens=stats["subagent_tokens"],
               true_total_tokens=stats["corrected_tokens"], true_total_cost_upper_cny=stats["cost_upper_cny"])
    gates = read(root / "paired_gates.json")
    for suite in ("longhorizon", "recovery"):
        for mode in MATRIX[suite][3][1:]:
            left, right = f"{suite}::text", f"{suite}::{mode}"
            gate(gates[f"{suite}_text_vs_{mode}"], old[left], old[right], scores[left], scores[right])
    router = read(root / "router_v30_to_v31_gate.json")
    a, b = old["longhorizon::auto"], new["longhorizon::auto"]
    gate(router["gate"], a, b, scores["longhorizon::auto"], new_scores["longhorizon::auto"])
    fields(router["v30_auto"], "v30_auto", true_tokens=a["corrected_tokens"], cost_upper_cny=a["cost_upper_cny"])
    fields(router["v31_auto"], "v31_auto", total_tokens=b["total_tokens"], cost_cny=b["total_cost_cny"])
    fields(router["deltas"], "router", token_delta=b["total_tokens"] - a["corrected_tokens"],
           token_delta_pct=round(100 * (b["total_tokens"] / a["corrected_tokens"] - 1), 2),
           cost_delta_pct=round(100 * (b["adjusted_cny"] / a["adjusted_cny"] - 1), 2))
    left, right = "realworld_multitrial::miniswe", "realworld_multitrial::text"
    test = task_sign_test(scores[left], scores[right])
    ratio = old[right]["recorded_cny"] / old[left]["recorded_cny"]
    test["cost_per_attempt_delta_pct"] = round(100 * (ratio - 1), 2)
    ratio *= old[left]["regression_pass_count"] / old[right]["regression_pass_count"]
    test["cost_per_solved_delta_pct"] = round(100 * (ratio - 1), 2)
    comparison = tooling_comparison(BENCHMARKS / "upstream" / "evidence")
    return dict(upstream=archived, tooling_comparison=comparison, v30=old, v31=new, multitrial_text_vs_miniswe=test,
                router_vs_adjusted_upper_estimate=router["deltas"])


def main() -> int:
    try:
        print(json.dumps({"status": "pass", **audit()}, indent=2, allow_nan=False))
    except (KeyError, TypeError, ValueError, OSError, ArithmeticError) as exc:
        print(json.dumps({"status": "fail", "error": str(exc)}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
