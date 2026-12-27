"""Single-factor Grace Turn trials. Only the 'run' action calls a model."""
from __future__ import annotations

import argparse
import hashlib
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.audit_v341 import BUDGET, OUT, load_trace, passed, solved
from scripts.run_holdout_v34 import (
    AntiCheatEvaluator, ComplexityRouter, ProfileClient, WSL2DockerSandbox, _verdict_dict,
    canonical_digest, discover_manifest_paths, load_settings, profile_controls, read,
    resolve_profiles, runtime_hash, stage_one, utc_now_iso, write_json_atomic,
)
from tracecode.llm.base import BaseLLMClient, LLMResponse
from tracecode.models import RunTrace, TokenUsage
from tracecode.runtime.budget import ended_with_tests
from tracecode.runtime.loop import AgentRuntime

MODEL = "deepseek-v4.1-flash-1214"
LIMITS = ("max_steps", "max_tokens", "context_char_budget", "cmd_timeout_sec")
COHORTS = ("fresh", "prefix")


def require(cond, msg):
    if not cond:
        raise ValueError(msg)


def selected():
    archive = read(OUT / "budget/evidence.json")
    p = archive["protocol"]
    require(canonical_digest(p) == BUDGET, "Unexpected parent protocol")
    stops = read(OUT / "late_stops.json")
    rows = [r for r in archive["runs"] if stops.get(r["run_id"], {}).get("previous_test_passed")]
    require(len(rows) == len({r["task_id"] for r in rows}) == 4, "Expected four distinct source tasks")
    for r in rows:
        require(passed(r) and not solved(r) and r["stop_reason"] == "token_budget_exceeded"
                and r["model"] == MODEL and r["mode"] in {"static", "dynamic"}, "Invalid selection")
    return p, rows


def prefix_for(row, source):
    trace = load_trace(row, source)
    steps = trace.steps[:-1]
    require(ended_with_tests(steps[-1]) and trace.steps[-1].guardrail_event == "token_budget_exceeded"
            and all(s.tool_calls for s in steps), "Not a verified tool prefix")
    require(sum(s.usage.total_tokens for s in trace.steps) == trace.total_usage.total_tokens,
            "Cannot attribute auxiliary model tokens")
    return steps


def prefix_info(steps):
    usage = TokenUsage()
    for step in steps:
        usage = usage.add(step.usage)
    return dict(steps=len(steps), usage=usage.model_dump(),
                decisions_sha256=canonical_digest([[c.model_dump() for c in s.tool_calls] for s in steps]))


class TrialClient(BaseLLMClient):
    """Reuse decisions and their historical charges only. Never replay tool results."""
    model_name = MODEL

    def __init__(self, live, steps):
        self.live = live
        self.steps = steps
        self.reused = 0
        self.calls = []

    def record(self, response, kind):
        self.calls.append(dict(kind=kind, finish=response.raw_finish_reason, usage=response.usage.model_dump(),
                               tool_count=len(response.tool_calls), text_chars=len(response.text.strip())))
        return response

    def generate(self, messages, tools, *, on_text_delta=None):
        if self.reused < len(self.steps):
            step = self.steps[self.reused]
            self.reused += 1
            return LLMResponse(text=step.thought, usage=step.usage, tool_calls=step.tool_calls)
        return self.record(self.live.generate(messages, tools, on_text_delta=on_text_delta), "agent")

    def finish_text(self, messages, *, limit):
        require(self.reused == len(self.steps), "Grace before prefix end")
        return self.record(self.live.finish_text(messages, limit=limit), "finish")

    def summarize(self, system_prompt, user_content):
        require(self.reused == len(self.steps), "Unexpected summary during prefix replay")
        text, usage = self.live.summarize(system_prompt, user_content)
        self.record(LLMResponse(text=text, usage=usage), "summary")
        return text, usage


def plan(source):
    p, rows = selected()
    specs = []
    for i, row in enumerate(rows):
        info = prefix_info(prefix_for(row, source))
        specs.append(dict(task_id=row["task_id"], mode=row["mode"], original=row["run_id"],
                          patch_sha256=row["patch_sha256"], prefix=info,
                          order=[False, True] if i % 2 == 0 else [True, False]))
    return dict(parent=BUDGET, runtime=runtime_hash(), runner=hashlib.sha256(
        Path(__file__).read_text(encoding="utf-8").encode()).hexdigest(),
        model=MODEL, provider=p["providers"][MODEL], image_id=p["image_id"], tasks=specs,
        limits={k: p[k] for k in LIMITS}, cny_per_million=p["pricing_cny_per_1m"][MODEL],
        factor="enable_grace_turn", cohorts=list(COHORTS), trials_per_arm=1,
        primary="completed normally AND independent regression_pass", frozen_at=utc_now_iso())


def name(cohort, spec, on):
    return f"grace-{cohort}-{spec['task_id']}-{'on' if on else 'off'}"


def evaluate(task, trace, factory):
    ev = AntiCheatEvaluator(cmd_timeout_sec=45).evaluate(task, trace, factory)
    return dict(verdict=_verdict_dict(ev), files=ev.modified_files, tests=ev.touched_test_files)


def run_one(work, protocol, cohort, spec, on, task, factory, profile, prefix):
    rid = name(cohort, spec, on)
    private = work / "private" / (rid + ".json")
    digest = canonical_digest(protocol)
    if not private.exists():
        tier, reason = "dynamic", ""
        dynamic = spec["mode"] == "dynamic"
        if not dynamic:
            tier, reason = ComplexityRouter.select_mode(task.repo_dir, task.description)
            if tier == "oneshot":
                tier = "text"
        client = TrialClient(ProfileClient(profile), prefix)
        sandbox = factory()
        forecasts = []
        try:
            sandbox.prepare_workspace(task.repo_dir, rid)
            rt = AgentRuntime(
                client, **protocol["limits"], verify_before_stop=True, enable_run_python=False,
                enable_explore_subagent=tier == "explore", enable_dynamic_escalation=dynamic,
                enable_reference_tools=dynamic, enable_grace_turn=on,
                artifacts_dir=work / "artifacts", transcripts_dir=work / "transcripts")
            trace = rt.run(task, sandbox, mode=tier, selected_mode_reason=reason, run_id=rid,
                           config_fingerprint=digest, event_callback=lambda e: forecasts.append(e)
                           if e["type"] == "budget_forecast" else None)
            write_json_atomic(private, dict(trace=trace.model_dump(mode="json"), calls=client.calls,
                                            reused=client.reused, forecasts=forecasts))
        finally:
            client.live.close()
            sandbox.cleanup()
    record = read(private)
    trace = RunTrace.model_validate(record["trace"])
    require(trace.run_id == rid and trace.config_fingerprint == digest and trace.model == MODEL, "Stale trace")
    require(trace.stop_reason not in ("runtime_error", "diff_capture_failed"), f"Inspect private error: {rid}")
    if prefix:
        n = len(prefix)
        require(record["reused"] == n and prefix_info(trace.steps[:n]) == spec["prefix"]
                and ended_with_tests(trace.steps[n - 1]), f"Prefix diverged: {rid}")
        require(not any(c["kind"] == "summary" for c in record["calls"][:1]), "Unexpected prefix costs")
    verdict = evaluate(task, trace, factory)
    require(verdict == evaluate(task, trace, factory), f"Unstable verdict: {rid}")
    grace = [s for s in trace.steps if s.guardrail_event == "grace_turn"]
    row = dict(id=rid, protocol=digest, cohort=cohort, task=task.task_id, mode=spec["mode"], enabled=on,
               model=trace.model, status=trace.status.value, reason=trace.stop_reason,
               steps=len(trace.steps), usage=trace.total_usage.model_dump(), calls=record["calls"],
               reused=record["reused"], grace_steps=[s.step_index for s in grace],
               forecasts=[{k: e[k] for k in ("step_index", "remaining_tokens", "predicted_tokens", "blocked", "grace")}
                          for e in record["forecasts"]],
               patch=trace.patch_diff, patch_sha256=hashlib.sha256(trace.patch_diff.encode()).hexdigest(),
               **verdict)
    write_json_atomic(work / "cells" / (rid + ".json"), row)
    print(rid, row["reason"], "patch", verdict["verdict"]["regression_pass"], "grace", row["grace_steps"],
          "tokens", trace.total_usage.total_tokens, flush=True)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("freeze", "run", "replay"))
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--source", type=Path, help="Private parent work directory with traces")
    parser.add_argument("--archive", type=Path, help="Evidence for replay")
    parser.add_argument("--jobs", type=int, default=4, choices=range(1, 9))
    args = parser.parse_args()
    work = args.work
    path = work / "protocol.json"
    if args.action == "freeze":
        require(args.source and not work.exists(), "Choose a new work directory and provide parent traces")
        protocol = plan(args.source)
        write_json_atomic(path, protocol)
        print("Frozen", canonical_digest(protocol))
        return
    replay = args.action == "replay"
    archive = read(args.archive) if replay else None
    protocol = archive["protocol"] if replay else read(path)
    require(protocol["runtime"] == runtime_hash(), "Runtime drift")
    if not replay:
        check = plan(args.source)
        check["frozen_at"] = protocol["frozen_at"]
        require(check == protocol and not (work / "evidence.json").exists(), "Frozen inputs changed or complete")
    cfg = load_settings()
    image = WSL2DockerSandbox(distro=cfg.wsl_distro, image=cfg.docker_image).image_id()
    require(image == protocol["image_id"], "Image changed")

    def factory():
        return WSL2DockerSandbox(distro=cfg.wsl_distro, image=image, default_timeout_sec=35)

    parent, rows = selected()
    wanted = [x["task_id"] for x in rows]
    staged = [stage_one(mp, work, Path(tempfile.gettempdir()) / "tc34cache") for mp in discover_manifest_paths(wanted)]
    require([m for _, m, _ in staged] == [m for m in parent["tasks"] if m["task_id"] in wanted], "Fixture drift")
    tasks = {task.task_id: task for task, _, _ in staged}
    if replay:
        for row in archive["runs"]:
            trace = RunTrace(run_id=row["id"], task_id=row["task"], mode=row["mode"],
                             patch_diff=row["patch"], modified_files=row["files"])
            require(evaluate(tasks[row["task"]], trace, factory) == {k: row[k] for k in ("files", "tests", "verdict")},
                    f"Replay mismatch: {row['id']}")
        print("Replayed", len(archive["runs"]))
        return
    profiles = resolve_profiles([MODEL], cfg)
    require(profile_controls(profiles)[MODEL] == protocol["provider"], "Provider drift")
    prefixes = {r["task_id"]: prefix_for(r, args.source) for r in rows}

    def pair(spec):
        tid = spec["task_id"]
        return [run_one(work, protocol, cohort, spec, on, tasks[tid], factory, profiles[MODEL],
                        prefixes[tid] if cohort == "prefix" else []) for cohort in ("prefix", "fresh")
                for on in spec["order"]]

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = [row for group in pool.map(pair, protocol["tasks"]) for row in group]
    write_json_atomic(work / "evidence.json", dict(protocol=protocol, runs=results))


if __name__ == "__main__":
    main()
