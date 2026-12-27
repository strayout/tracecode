"""Stage, freeze, run and independently replay the upstream holdout.

Only 'run' calls a model. Working files belong outside the published archive.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import runpy
import sys
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.check_claims import VERDICT
from scripts.run_upstream_eval import write_record
from scripts.score_holdout import _unique, score
from tracecode.config import load_settings
from tracecode.eval.harness import AntiCheatEvaluator
from tracecode.llm.openai_client import OpenAIRelayClient
from tracecode.models import RunTrace, TaskSpec, utc_now_iso
from tracecode.runtime.loop import AgentRuntime
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox

CASES = ROOT / "benchmarks" / "holdout"
IDS = ("humanize_329", "more-itertools-1276", "parse-223")
MODES = ("text", "ast")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)


def digest(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def tree_hash(root: Path) -> str:
    files = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError("Linked files cannot be frozen")
        if path.is_file():
            files[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    if not files:
        raise ValueError(f"Empty test fixture: {root.name}")
    return digest(files)


def runtime_hash():
    files = {}
    for name in ("runtime", "sandbox", "tools", "llm", "eval"):
        for p in (ROOT / "tracecode" / name).glob("*.py"):
            files[p.relative_to(ROOT).as_posix()] = hashlib.sha256(p.read_text(encoding="utf-8").encode()).hexdigest()
    return digest(files)


def stage(work):
    for tid in IDS:
        dest = work / "tasks" / tid
        spec = runpy.run_path(str(CASES / tid / "stage.py"))["stage"](dest)
        if spec.task_id != tid:
            raise ValueError(f"Wrong task staged for {tid}")
        print("STAGED", tid, flush=True)


def load_tasks(work):
    tasks, records = {}, []
    for tid in IDS:
        dest = work / "tasks" / tid
        source = read(CASES / tid / "manifest.json")
        repo, hidden = dest / "repo", dest / "hidden_tests"
        task = TaskSpec(**source["task"], repo_dir=str(repo), hidden_tests_dir=str(hidden))
        if task.task_id != tid or task.allow_test_edits_in_sandbox or repo.is_symlink() or hidden.is_symlink():
            raise ValueError(f"Invalid task {tid}")
        tasks[tid] = task
        records.append(dict(task_id=tid, repository=source["repository"], pull_request=source["pull_request"],
                            base_commit=source["base"]["commit"], fix_commit=source["fix"]["commit"],
                            manifest_sha256=digest(source), snapshot_sha256=tree_hash(repo), hidden_sha256=tree_hash(hidden)))
    return tasks, records


def freeze(records, cfg, image_id):
    return dict(version=1, frozen_at=utc_now_iso(), model=cfg.model, image_id=image_id,
                api_mode=cfg.api_mode, runtime_sha256=runtime_hash(), modes=list(MODES), tasks=records,
                max_steps=12, max_tokens=65000, context_char_budget=32000, cmd_timeout_sec=45,
                pricing_cny_per_1m=dict(input=cfg.input_cost_per_1m_usd * cfg.usd_to_cny,
                                       output=cfg.output_cost_per_1m_usd * cfg.usd_to_cny))


def checked_trace(trace, protocol, tid, mode):
    if (trace.task_id != tid or trace.mode != mode or trace.model != protocol["model"]
            or trace.config_fingerprint != digest(protocol) or trace.sandbox_backend != "docker_wsl"):
        raise ValueError(f"Trace does not match frozen controls: {tid}/{mode}")
    if (not trace.finished_at or trace.status.value not in {"completed", "failed", "aborted"}
            or trace.stop_reason in ("runtime_error", "diff_capture_failed") or trace.error):
        raise RuntimeError(f"Inspect failed trace for {tid}/{mode} before publishing")
    return trace


def run_case(work, task, mode, protocol, cfg, factory):
    name = f"{task.task_id}__{mode}"
    path = work / "traces" / (name + ".json")
    if path.exists():
        return checked_trace(RunTrace.model_validate(read(path)), protocol, task.task_id, mode)
    if runtime_hash() != protocol["runtime_sha256"]:
        raise ValueError("Runtime changed after freeze")
    print("START", name, flush=True)
    client = OpenAIRelayClient(api_key=cfg.openai_api_key, base_url=cfg.openai_base_url, model=cfg.model,
                               api_mode=cfg.api_mode, timeout_sec=120)
    runtime = AgentRuntime(client, max_steps=protocol["max_steps"], max_tokens=protocol["max_tokens"],
                           context_char_budget=protocol["context_char_budget"], enable_v2_features=True,
                           verify_before_stop=True, goal_judge=False, enable_explore_subagent=False,
                           cmd_timeout_sec=protocol["cmd_timeout_sec"], artifacts_dir=work / "artifacts",
                           transcripts_dir=work / "transcripts")
    box = factory()
    try:
        box.prepare_workspace(task.repo_dir, name)
        trace = runtime.run(task, box, mode=mode, run_id=name, config_fingerprint=digest(protocol))
        write_record(path, trace.model_dump(mode="json"))
        print("RECORDED", name, trace.stop_reason, trace.total_usage.total_tokens, flush=True)
        return checked_trace(trace, protocol, task.task_id, mode)
    finally:
        box.cleanup()


def evaluate(task, trace, factory, timeout):
    result = AntiCheatEvaluator(cmd_timeout_sec=timeout).evaluate(task, trace, factory)
    if "_timeout" in result.failure_reason or "patch_apply_failed" in result.failure_reason:
        raise RuntimeError(f"Inconclusive evaluation: {trace.run_id}")
    return {k: getattr(result, k) for k in VERDICT}


def paired_run(work, tasks, protocol, cfg, factory, jobs):
    (work / "traces").mkdir(exist_ok=True)
    # Alternate the first mode. Each attempt has its own provider client and workspace.
    order = [(tid, mode) for i, tid in enumerate(IDS) for mode in (MODES if i % 2 == 0 else MODES[::-1])]

    def attempt(key):
        tid, mode = key
        tr = run_case(work, tasks[tid], mode, protocol, cfg, factory)
        result = evaluate(tasks[tid], tr, factory, protocol["cmd_timeout_sec"])
        print("SCORED", tr.run_id, result["regression_pass"], flush=True)
        return dict(task_id=tid, mode=mode, protocol_sha256=digest(protocol), run_id=tr.run_id,
                    model=tr.model, status=tr.status.value, stop_reason=tr.stop_reason,
                    steps_count=len(tr.steps), usage=tr.total_usage.model_dump(),
                    duration_sec=round((datetime.fromisoformat(tr.finished_at) - datetime.fromisoformat(tr.started_at)).total_seconds(), 3),
                    modified_files=tr.modified_files, patch_sha256=hashlib.sha256(tr.patch_diff.encode()).hexdigest(),
                    patch_diff=tr.patch_diff, original_verdict=result,
                    tools=[[call.name for call in step.tool_calls] for step in tr.steps])

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        return list(pool.map(attempt, order))



def replay(tasks, archive, factory, jobs, *, candidate=False):
    # A fresh candidate has never been replayed. Published evidence must already
    # contain both verdicts, even if this replay could reconstruct a missing one.
    if not candidate:
        score(archive)
    protocol = archive["protocol"]
    if archive["protocol_sha256"] != digest(protocol):
        raise ValueError("Protocol digest mismatch")
    if tuple(protocol["modes"]) != MODES or tuple(t["task_id"] for t in protocol["tasks"]) != IDS:
        raise ValueError("Unexpected protocol matrix")
    keys = [(r["task_id"], r["mode"]) for r in archive["runs"]]
    if sorted(keys) != sorted((tid, mode) for tid in IDS for mode in MODES):
        raise ValueError("Incomplete holdout matrix")
    for row in archive["runs"]:
        if (row["protocol_sha256"] != digest(protocol)
                or hashlib.sha256(row["patch_diff"].encode()).hexdigest() != row["patch_sha256"]):
            raise ValueError("Run digest mismatch")

    def rerun(row):
        tid = row["task_id"]
        trace = RunTrace(task_id=tid, run_id=f"replay-{tid}-{row['mode']}", mode=row["mode"],
                         modified_files=row["modified_files"], patch_diff=row["patch_diff"])
        actual = evaluate(tasks[tid], trace, factory, protocol["cmd_timeout_sec"])
        if actual != row["original_verdict"] or actual != row.get("replay_verdict", actual):
            raise ValueError(f"Verdict mismatch: {tid}/{row['mode']}")
        print("REPLAY MATCH", tid, row["mode"], flush=True)
        return {**row, "replay_verdict": actual}

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        checked = {**archive, "runs": list(pool.map(rerun, archive["runs"]))}
    score(checked)
    return checked


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["stage", "freeze", "run", "replay"])
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--archive", type=Path,
                        help="Default: the published evidence for replay, WORK/evidence.json for a new run")
    parser.add_argument("--jobs", type=int, choices=(1, 2, 3), default=2)
    args = parser.parse_args()
    work = args.work.resolve()
    if args.action == "stage":
        stage(work)
        return
    cfg = load_settings()
    tasks, records = load_tasks(work)
    lock = work / "protocol.json"
    if args.action == "freeze":
        if lock.exists() or (work / "traces").exists():
            raise ValueError("Use a fresh work directory for a new experiment")
        image_id = WSL2DockerSandbox(distro=cfg.wsl_distro, image=cfg.docker_image).image_id()
        protocol = freeze(records, cfg, image_id)
        write_record(lock, protocol)
        print("FROZEN", digest(protocol), protocol["model"], image_id, flush=True)
        return

    live = args.action == "run"
    if args.archive is None:
        args.archive = (work if live else CASES) / "evidence.json"
    archive = None if live else read(args.archive)
    protocol = read(lock) if live else archive["protocol"]
    if records != protocol["tasks"]:
        raise ValueError("Visible, hidden or manifest inputs changed")
    if live and (cfg.model != protocol["model"] or cfg.api_mode != protocol["api_mode"]
                 or runtime_hash() != protocol["runtime_sha256"]):
        raise ValueError("Runtime or provider settings changed after freeze")

    def factory():
        return WSL2DockerSandbox(distro=cfg.wsl_distro, image=protocol["image_id"],
                                 default_timeout_sec=protocol["cmd_timeout_sec"])

    if factory().image_id() != protocol["image_id"]:
        raise ValueError("Pinned image unavailable")
    if live:
        if args.archive.exists():
            raise FileExistsError("Choose a new --archive instead of overwriting published evidence")
        runs = paired_run(work, tasks, protocol, cfg, factory, args.jobs)
        archive = dict(protocol=protocol, protocol_sha256=digest(protocol), runs=runs)
        write_record(work / "candidate.json", archive)
    if load_tasks(work)[1] != records:
        raise ValueError("Task inputs changed during the experiment")
    verified = replay(tasks, archive, factory, args.jobs, candidate=live)
    if load_tasks(work)[1] != records:
        raise ValueError("Task inputs changed during replay")
    if live:
        args.archive.parent.mkdir(exist_ok=True, parents=True)
        write_record(args.archive, verified)
    print(json.dumps(score(verified), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
