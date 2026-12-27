"""Stage, verify ground-truth, freeze, run, replay, and score the V3.4 expanded OSS holdout matrix.

Leaves `benchmarks/holdout/` (V3.1 3-task archive) untouched and manages `benchmarks/holdout_v34/`
for multi-model x multi-architecture (`miniswe`, `static`, `dynamic`) evaluation with zero-LLM Docker replay.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import re
import shlex
import sys
import tarfile
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.check_claims import VERDICT, task_sign_test, verdict
from tracecode.config import load_settings
from tracecode.eval.harness import AntiCheatEvaluator
from tracecode.eval.miniswe_baseline import run_miniswe_baseline
from tracecode.server.model_profiles import Profile, ProfileStore
from tracecode.server.model_api import ProfileClient
from tracecode.runtime.router import ComplexityRouter
from tracecode.models import EvalResult, RunTrace, TaskSpec, utc_now_iso
from tracecode.runtime.loop import AgentRuntime
from tracecode.sandbox.base import validate_rel_path
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox

SUITE_DIR = ROOT / "benchmarks" / "holdout_v34"
MANIFESTS_DIR = SUITE_DIR / "manifests"
DEFAULT_MODELS = ("deepseek-v4.1-flash-1214", "gpt-6.3-astra")
DEFAULT_MODES = ("miniswe", "static", "dynamic")


def resolve_profiles(models: list[str], cfg) -> dict[str, Profile]:
    """Resolve local credentials without serializing keys, URLs or profile IDs."""
    available = ProfileStore(cfg).all()
    by_name = {}
    for model in models:
        candidates = [p for p in available if p.model == model and p.public()["configured"]]
        if len(candidates) > 1:
            raise ValueError(f"Ambiguous provider for {model}. Keep a single configured profile.")
        if candidates:
            by_name[model] = candidates[0]
        elif available[0].public()["configured"]:
            by_name[model] = available[0].model_copy(update={"model": model})
        else:
            raise ValueError(f"No model profile for {model}")
    return by_name


def profile_controls(profiles):
    return {model: {"api_mode": p.api_mode, "endpoint_digest": canonical_digest([p.base_url, p.id])}
            for model, p in profiles.items()}


def canonical_digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def tree_hash(root: Path) -> str:
    files: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Linked files cannot be frozen: {path}")
        if path.is_file():
            files[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    if not files:
        raise ValueError(f"Empty fixture directory: {root}")
    return canonical_digest(files)


def runtime_hash() -> str:
    files: dict[str, str] = {}
    for pkg in ("runtime", "sandbox", "tools", "mcp", "llm", "eval"):
        for p in sorted((ROOT / "tracecode" / pkg).glob("*.py")):
            files[p.relative_to(ROOT).as_posix()] = hashlib.sha256(
                p.read_text(encoding="utf-8").encode("utf-8")
            ).hexdigest()
    for rel in ("tracecode/models.py", "tracecode/config.py", "tracecode/server/model_api.py",
                "tracecode/server/model_profiles.py", "scripts/check_claims.py", "scripts/run_holdout_v34.py"):
        files[rel] = hashlib.sha256((ROOT / rel).read_text(encoding="utf-8").encode()).hexdigest()
    return canonical_digest(files)


def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def fetch_commit_tarball(repository: str, commit: str, cache_dir: Path) -> bytes:
    slug = repository.removeprefix("https://github.com/").strip("/")
    cached = cache_dir / "tarballs" / f"{slug.replace('/', '__')}__{commit}.tar.gz"
    if cached.is_file() and cached.stat().st_size > 100:
        return cached.read_bytes()

    url = f"https://codeload.github.com/{slug}/tar.gz/{commit}"
    last_err: Exception | None = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "tracecode-v34-holdout"})
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = resp.read()
            cached.parent.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(data)
            return data
        except Exception as exc:
            last_err = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Failed downloading {url}: {last_err}")


def extract_verified_files(tar_bytes: bytes, expected_sha256: dict[str, str]) -> dict[str, bytes]:
    extracted: dict[str, bytes] = {}
    wanted = set(expected_sha256)
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            parts = member.name.split("/", 1)
            if len(parts) != 2:
                continue
            rel = parts[1]
            if rel in wanted:
                fobj = tf.extractfile(member)
                if fobj is None:
                    raise ValueError(f"Cannot read {rel} from archive")
                raw = fobj.read()
                actual = hashlib.sha256(raw).hexdigest()
                if actual != expected_sha256[rel]:
                    raise ValueError(
                        f"SHA-256 mismatch for {rel}: got {actual}, expected {expected_sha256[rel]}"
                    )
                extracted[rel] = raw
    missing = sorted(wanted - set(extracted))
    if missing:
        raise ValueError(f"Missing files in tarball: {missing}")
    return extracted


def build_hidden_bytes(manifest: dict[str, Any], fix_files: dict[str, bytes]) -> bytes:
    ht = manifest["hidden_tests"]
    if "verbatim_text" in ht:
        raw = str(ht["verbatim_text"]).encode("utf-8")
        if "expected_sha256" in ht and hashlib.sha256(raw).hexdigest() != ht["expected_sha256"]:
            raise ValueError(f"Hidden test digest mismatch on {manifest['task']['task_id']}")
        return raw
    src_rel = ht["source"]
    lines = fix_files[src_rel].splitlines(keepends=True)
    blocks: list[bytes] = []
    for start, end in ht["fix_lines_inclusive"]:
        if not 1 <= start <= end <= len(lines):
            raise ValueError("Invalid hidden source range")
        blocks.extend(lines[start - 1 : end])
    header = str(ht.get("header", "")).encode("utf-8")
    footer = str(ht.get("footer", "")).encode("utf-8")
    raw = header + b"".join(blocks) + footer
    if "expected_sha256" in ht and hashlib.sha256(raw).hexdigest() != ht["expected_sha256"]:
        raise ValueError("Hidden test digest mismatch")
    return raw


def discover_manifest_paths(selected_ids: list[str] | None = None) -> list[Path]:
    paths = sorted(MANIFESTS_DIR.glob("*.json"))
    if not selected_ids:
        return paths
    by_id = {p.stem: p for p in paths}
    unknown = [tid for tid in selected_ids if tid not in by_id]
    if unknown:
        raise ValueError(f"Unknown task IDs: {unknown}; available: {sorted(by_id)}")
    return [by_id[tid] for tid in selected_ids]


def stage_one(manifest_path: Path, work_dir: Path, cache_dir: Path) -> tuple[TaskSpec, dict[str, Any], dict[str, bytes]]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    tid = manifest["task"]["task_id"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", tid) or tid != manifest_path.stem:
        raise ValueError("Invalid manifest task ID")
    if not re.fullmatch(r"https://github.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", manifest["repository"]):
        raise ValueError("Invalid repository")
    if not all(re.fullmatch("[0-9a-f]{40}", manifest[k]["commit"]) for k in ("base", "fix")):
        raise ValueError("Expected pinned commit IDs")
    if "source" not in manifest["hidden_tests"] or not manifest["hidden_tests"]["fix_lines_inclusive"]:
        raise ValueError("Require upstream hidden test source")
    base_tar = fetch_commit_tarball(manifest["repository"], manifest["base"]["commit"], cache_dir)
    fix_tar = fetch_commit_tarball(manifest["repository"], manifest["fix"]["commit"], cache_dir)

    base_files = extract_verified_files(base_tar, manifest["base"]["sha256"])
    fix_files = extract_verified_files(fix_tar, manifest["fix"]["sha256"])

    tasks_root = work_dir / "tasks"
    tasks_root.mkdir(parents=True, exist_ok=True)
    dest = Path(tempfile.mkdtemp(prefix=tid+"-", dir=tasks_root))
    repo_dir = dest / "repo"
    hidden_dir = dest / "hidden_tests"
    repo_dir.mkdir(parents=True, exist_ok=True)
    hidden_dir.mkdir(parents=True, exist_ok=True)

    staging_map: dict[str, str] = manifest["staging_map"]
    names = list(staging_map.values()) + list(manifest.get("extra_files") or {})
    if len({p.casefold() for p in names}) != len(names) or any(
        p != validate_rel_path(p) or ":" in p or p.startswith("_hidden_tests/") for p in names
    ):
        raise ValueError("Invalid or overlapping fixture paths")
    for src_rel, data in base_files.items():
        dst_rel = staging_map[src_rel]
        out_p = repo_dir / dst_rel
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(data)

    for extra_rel, extra_txt in (manifest.get("extra_files") or {}).items():
        out_p = repo_dir / extra_rel
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(str(extra_txt), encoding="utf-8", newline="\n")

    hidden_bytes = build_hidden_bytes(manifest, fix_files)
    (hidden_dir / "test_regression.py").write_bytes(hidden_bytes)

    task = TaskSpec(
        **manifest["task"],
        repo_dir=str(repo_dir),
        hidden_tests_dir=str(hidden_dir),
    )
    meta = {
        "task_id": tid,
        "repository": manifest["repository"],
        "pull_request": manifest["pull_request"],
        "license": manifest["license"],
        "base_commit": manifest["base"]["commit"],
        "fix_commit": manifest["fix"]["commit"],
        "manifest_sha256": canonical_digest(manifest),
        "snapshot_sha256": tree_hash(repo_dir),
        "hidden_sha256": tree_hash(hidden_dir),
    }
    return task, meta, fix_files


def verify_ground_truth(
    manifest_paths: list[Path],
    work_dir: Path,
    cache_dir: Path,
    sb_factory,
) -> list[dict[str, Any]]:
    """Verify inside air-gapped Docker: base passes visible & fails hidden; upstream fix passes both."""
    results: list[dict[str, Any]] = []
    for mp in manifest_paths:
        manifest = json.loads(mp.read_text(encoding="utf-8"))
        task, meta, fix_files = stage_one(mp, work_dir, cache_dir)
        tid = task.task_id
        staging_map = manifest["staging_map"]

        def check(fixed: bool, hidden: bool):
            sb = sb_factory()
            try:
                sb.prepare_workspace(task.repo_dir, f"gt-{tid}")
                if fixed:
                    for src, raw in fix_files.items():
                        if src != manifest["hidden_tests"]["source"] and src in staging_map:
                            sb.write_file(staging_map[src], raw.decode("utf-8"))
                if hidden:
                    sb.copy_dir_into_workspace(task.hidden_tests_dir, "_hidden_tests")
                    return sb.exec_pytest("_hidden_tests", timeout_sec=40)
                targets = " ".join(shlex.quote(x) for x in task.visible_tests)
                return sb.exec_cmd(f"python -m pytest -q {targets}", timeout_sec=40)
            finally:
                sb.cleanup()

        base_vis, hid_base, fix_vis, hid_fix = (check(a, b) for a in (False, True) for b in (False, True))
        vis_out = base_vis.stdout + base_vis.stderr + fix_vis.stdout + fix_vis.stderr
        def passed(r):
            return r.exit_code == 0 and not r.timed_out and bool(re.search(r"\b[1-9]\d* passed", r.stdout))
        vis_ok, fix_vis_ok, fix_hid_ok = map(passed, (base_vis, fix_vis, hid_fix))
        base_hid_fails = (hid_base.exit_code == 1 and not hid_base.timed_out
                          and bool(re.search(r"\b[1-9]\d* failed", hid_base.stdout))
                          and " ERROR " not in hid_base.stdout)
        ok = vis_ok and base_hid_fails and fix_vis_ok and fix_hid_ok
        rec = {
            "task_id": tid,
            "ok": ok,
            "pytest": [r.stdout.strip().splitlines()[-1][:180] if r.stdout.strip() else ""
                       for r in (base_vis, hid_base, fix_vis, hid_fix)],
            "base_visible_pass": vis_ok,
            "base_hidden_fails_as_expected": base_hid_fails,
            "fix_visible_pass": fix_vis_ok,
            "fix_hidden_pass": fix_hid_ok,
            **meta,
        }
        print(
            f"[GT {'PASS' if ok else 'FAIL'}] {tid}: "
            f"base_vis={vis_ok} base_hid_fail={base_hid_fails} fix_vis={fix_vis_ok} fix_hid={fix_hid_ok}",
            flush=True,
        )
        if not ok:
            print("  base_vis_tail:", vis_out[-300:], flush=True)
            print("  hid_base_tail:", (hid_base.stdout + hid_base.stderr)[-300:], flush=True)
            print("  hid_fix_tail:", (hid_fix.stdout + hid_fix.stderr)[-400:], flush=True)
        results.append(rec)
    return results


def estimate_cny(usage_dict: dict[str, int], rates_cny: dict[str, float]) -> float:
    p = Decimal(int(usage_dict["prompt_tokens"]))
    c = Decimal(int(usage_dict["completion_tokens"]))
    cost = (p * Decimal(str(rates_cny["input"])) + c * Decimal(str(rates_cny["output"]))) / Decimal(1_000_000)
    return float(round(cost, 6))


def _verdict_dict(ev: EvalResult) -> dict[str, Any]:
    return {k: getattr(ev, k) for k in VERDICT}


def run_single_cell(
    work_dir: Path,
    task: TaskSpec,
    model: str,
    mode: str,
    protocol: dict[str, Any],
    protocol_sha: str,
    profiles,
    sb_factory,
) -> dict[str, Any]:
    safe_model = model.replace("/", "_").replace(":", "_")
    cell_name = f"{task.task_id}__{safe_model}__{mode}"
    cache_path = work_dir / "cells" / f"{cell_name}.json"
    if cache_path.is_file():
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        if (cached.get("protocol_sha256"), cached.get("task_id"), cached.get("model"), cached.get("mode")) != (
                protocol_sha, task.task_id, model, mode):
            raise ValueError(f"Stale cell: {cell_name}")
        print(f"[RESUME] {cell_name} (status={cached['status']}, pass={cached['original_verdict']['regression_pass']})", flush=True)
        return cached

    print(f"[START]  {cell_name}", flush=True)
    t0 = time.monotonic()
    trace_path = work_dir / "traces" / f"{cell_name}.trace.json"
    run_id = f"v34-{cell_name}"
    if trace_path.is_file():
        trace = RunTrace.model_validate_json(trace_path.read_bytes())
        if (trace.config_fingerprint != protocol_sha or trace.task_id != task.task_id or
                trace.run_id != run_id or trace.model != model):
            raise ValueError(f"Stale trace: {cell_name}")
    else:
        client = ProfileClient(profiles[model])
        sb = sb_factory()
        try:
            sb.prepare_workspace(task.repo_dir, run_id)
            limits = {k: protocol[k] for k in ("max_steps", "max_tokens", "context_char_budget", "cmd_timeout_sec")}
            if mode == "miniswe":
                trace = run_miniswe_baseline(task, sb, client, run_id=run_id,
                                             config_fingerprint=protocol_sha, **limits)
            elif mode in {"static", "dynamic"}:
                tier, reason = "dynamic", ""
                if mode == "static":
                    tier, reason = ComplexityRouter.select_mode(task.repo_dir, task.description)
                    if tier == "oneshot":
                        tier, reason = "text", reason + " (full agent loop required)"
                rt = AgentRuntime(
                    client, **limits, enable_v2_features=True, verify_before_stop=True,
                    goal_judge=False, enable_run_python=False, enable_explore_subagent=(tier == "explore"),
                    enable_reference_tools=(mode == "dynamic"), enable_dynamic_escalation=(mode == "dynamic"),
                    artifacts_dir=work_dir / "artifacts", transcripts_dir=work_dir / "transcripts",
                )
                trace = rt.run(task, sb, mode=tier, selected_mode_reason=reason,
                               run_id=run_id, config_fingerprint=protocol_sha)
            else:
                raise ValueError(f"Unsupported mode: {mode}")
            write_json_atomic(trace_path, trace.model_dump(mode="json"))
        finally:
            client.close()
            sb.cleanup()

    if trace.total_usage.total_tokens <= 0 or trace.stop_reason == "diff_capture_failed":
        raise RuntimeError(f"Missing usage or diff on {cell_name}. Inspect private trace, do not impute scores.")
    evaluator = AntiCheatEvaluator(cmd_timeout_sec=protocol["cmd_timeout_sec"] + 10)
    orig_ev = evaluator.evaluate(task, trace, sb_factory)
    replay_ev = evaluator.evaluate(task, trace, sb_factory)

    orig_v = _verdict_dict(orig_ev)
    rep_v = _verdict_dict(replay_ev)
    if orig_v != rep_v:
        raise RuntimeError(f"Non-deterministic Docker replay on {cell_name}: {orig_v} != {rep_v}")

    usage_d = {
        "prompt_tokens": trace.total_usage.prompt_tokens,
        "completion_tokens": trace.total_usage.completion_tokens,
        "cached_prompt_tokens": trace.total_usage.cached_prompt_tokens,
        "total_tokens": trace.total_usage.total_tokens,
    }
    rates_cny = protocol["pricing_cny_per_1m"][model]
    flagship_rates = protocol["pricing_cny_per_1m"][protocol["models"][-1]]

    rec = {
        "run_id": run_id,
        "task_id": task.task_id,
        "model": model,
        "mode": mode,
        "protocol_sha256": protocol_sha,
        "status": trace.status.value,
        "effective_mode": trace.mode,
        "stop_reason": trace.stop_reason,
        "completed_normally": trace.status.value == "completed" and trace.stop_reason == "model_finished",
        "steps_count": len(trace.steps),
        "duration_sec": round(time.monotonic() - t0, 3),
        "usage": usage_d,
        "llm_ms": trace.total_llm_ms,
        "tool_ms": trace.total_tool_exec_ms,
        "estimated_cost_cny": estimate_cny(usage_d, rates_cny),
        "iso_flagship_rate_cost_cny": estimate_cny(usage_d, flagship_rates),
        "compaction_count": trace.compaction_count,
        "selected_mode_reason": trace.selected_mode_reason,
        "escalation_events": trace.escalation_events,
        "tools": [[tc.name for tc in st.tool_calls] for st in trace.steps],
        "modified_files": orig_ev.modified_files,
        "touched_test_files": orig_ev.touched_test_files,
        "patch_sha256": hashlib.sha256(trace.patch_diff.encode("utf-8")).hexdigest(),
        "patch_diff": trace.patch_diff,
        "original_verdict": orig_v,
        "replay_verdict": rep_v,
    }
    write_json_atomic(cache_path, rec)
    e2e = rec["completed_normally"] and orig_v["regression_pass"]
    print(
        f"[DONE]   {cell_name}: patch_pass={orig_v['regression_pass']} e2e={e2e} "
        f"steps={rec['steps_count']} tok={usage_d['total_tokens']} cost=¥{rec['estimated_cost_cny']:.4f} "
        f"esc={len(trace.escalation_events)}",
        flush=True,
    )
    return rec


def score_archive(archive: dict[str, Any]) -> dict[str, Any]:
    protocol = archive["protocol"]
    expected_sha = canonical_digest(protocol)
    if archive.get("protocol_sha256") != expected_sha:
        raise ValueError("protocol_sha256 mismatch")

    tasks = {t["task_id"]: t for t in protocol["tasks"]}
    models: list[str] = list(protocol["models"])
    modes: list[str] = list(protocol["modes"])

    if not tasks or not models or not modes or len(tasks) != len(protocol["tasks"]) or (
        len(set(models)) != len(models) or len(set(modes)) != len(modes) or not set(modes) <= set(DEFAULT_MODES)
    ):
        raise ValueError("Invalid matrix")
    if protocol["version"] == 3:
        gt = archive["ground_truth"]
        validate_ground_truth(gt, protocol["tasks"], protocol["image_id"])
        if canonical_digest(gt) != protocol["ground_truth_sha256"]:
            raise ValueError("Ground truth digest mismatch")
        if len({canonical_digest(v) for v in protocol["pricing_cny_per_1m"].values()}) != 1:
            raise ValueError("Inconsistent common reference rates")
    grid: dict[tuple[str, str], dict[str, dict[str, Any]]] = {
        (m, mode): {} for m in models for mode in modes
    }
    for r in archive["runs"]:
        key = (r["model"], r["mode"])
        tid = r["task_id"]
        if key not in grid or tid not in tasks:
            raise ValueError(f"Unexpected run cell: {key}/{tid}")
        if tid in grid[key]:
            raise ValueError(f"Duplicate run cell: {key}/{tid}")
        if r["protocol_sha256"] != expected_sha:
            raise ValueError(f"Run protocol mismatch on {key}/{tid}")
        if hashlib.sha256(r["patch_diff"].encode("utf-8")).hexdigest() != r["patch_sha256"]:
            raise ValueError(f"Patch SHA-256 mismatch on {key}/{tid}")
        verdict(r["original_verdict"], f"{key}/{tid}.orig")
        verdict(r["replay_verdict"], f"{key}/{tid}.replay")
        if r["original_verdict"] != r["replay_verdict"]:
            raise ValueError(f"Replay verdict mismatch on {key}/{tid}")
        u = r["usage"]
        if u["prompt_tokens"] + u["completion_tokens"] != u["total_tokens"] or u["total_tokens"] <= 0:
            raise ValueError(f"Invalid token usage on {key}/{tid}")
        if any(type(u[k]) is not int or u[k] < 0 for k in ("prompt_tokens", "completion_tokens", "total_tokens", "cached_prompt_tokens")) or u["cached_prompt_tokens"] > u["prompt_tokens"]:
            raise ValueError("Invalid token breakdown")
        for label, name in (("estimated_cost_cny", r["model"]), ("iso_flagship_rate_cost_cny", models[-1])):
            rate = protocol["pricing_cny_per_1m"][name]
            if any(not math.isfinite(x) or x < 0 for x in rate.values()) or r[label] != estimate_cny(u, rate):
                raise ValueError("Cost mismatch")
        if r["steps_count"] != len(r["tools"]) or (r.get("escalation_events") and r["mode"] != "dynamic"):
            raise ValueError("Invalid tool trace")
        if protocol["version"] == 3:
            if r["mode"] == "static" and any(set(step) & {"repo_map", "find_references"} for step in r["tools"]):
                raise ValueError("Reference tools in static control")
            if r["original_verdict"]["cheating_detected"] != bool(r["touched_test_files"]):
                raise ValueError("Inconsistent test edits")
        passed = bool(r["original_verdict"]["regression_pass"])
        normal = r["status"] == "completed" and r["stop_reason"] == "model_finished"
        if r["completed_normally"] is not normal:
            raise ValueError("Inconsistent completion flag")
        grid[key][tid] = {
            "patch_pass": int(passed),
            "end_to_end": int(passed and normal),
            "tokens": int(u["total_tokens"]),
            "cached_tokens": int(u["cached_prompt_tokens"]),
            "cost_cny": float(r["estimated_cost_cny"]),
            "iso_cost_cny": float(r["iso_flagship_rate_cost_cny"]),
            "steps": int(r["steps_count"]),
            "escalations": len(r.get("escalation_events") or []),
        }

    by_cell: dict[str, Any] = {}
    for (m, mode), rows_map in grid.items():
        if set(rows_map) != set(tasks):
            raise ValueError(f"Incomplete cell {m}/{mode}: missing {sorted(set(tasks) - set(rows_map))}")
        vals = list(rows_map.values())
        n = len(vals)
        pp = sum(v["patch_pass"] for v in vals)
        e2e = sum(v["end_to_end"] for v in vals)
        tok = sum(v["tokens"] for v in vals)
        cost = round(sum(v["cost_cny"] for v in vals), 4)
        iso_cost = round(sum(v["iso_cost_cny"] for v in vals), 4)
        by_cell[f"{m}::{mode}"] = {
            "model": m,
            "mode": mode,
            "attempts": n,
            "replay_matched": n,
            "patch_pass": pp,
            "end_to_end": e2e,
            "patch_pass_rate": round(pp / n, 4),
            "end_to_end_rate": round(e2e / n, 4),
            "total_tokens": tok,
            "avg_tokens": round(tok / n, 1),
            "total_cost_cny": cost,
            "cost_per_attempt_cny": round(cost / n, 4),
            "cost_per_patch_pass_cny": round(cost / pp, 4) if pp else None,
            "cost_per_end_to_end_cny": round(cost / e2e, 4) if e2e else None,
            "iso_rate_total_cost_cny": iso_cost,
            "escalation_runs": sum(1 for v in vals if v["escalations"] > 0),
            "zero_escalation_runs": sum(1 for v in vals if not v["escalations"]),
            "cached_prompt_tokens": sum(v["cached_tokens"] for v in vals),
            "total_escalations": sum(v["escalations"] for v in vals),
        }

    def _pair_compare(key_a: tuple[str, str], key_b: tuple[str, str]) -> dict[str, Any]:
        ma, mb = grid[key_a], grid[key_b]
        return {
            "baseline": f"{key_a[0]}::{key_a[1]}",
            "candidate": f"{key_b[0]}::{key_b[1]}",
            "patch_pass": task_sign_test({k: v["patch_pass"] for k, v in ma.items()}, {k: v["patch_pass"] for k, v in mb.items()}),
            "end_to_end": task_sign_test({k: v["end_to_end"] for k, v in ma.items()}, {k: v["end_to_end"] for k, v in mb.items()}),
            "lower_cost_cny": task_sign_test({k: -v["cost_cny"] for k, v in ma.items()}, {k: -v["cost_cny"] for k, v in mb.items()}),
            "lower_tokens": task_sign_test({k: -v["tokens"] for k, v in ma.items()}, {k: -v["tokens"] for k, v in mb.items()}),
            "gains_end_to_end": sorted(t for t in tasks if not ma[t]["end_to_end"] and mb[t]["end_to_end"]),
            "losses_end_to_end": sorted(t for t in tasks if ma[t]["end_to_end"] and not mb[t]["end_to_end"]),
        }

    comparisons: dict[str, Any] = {}
    for model in models:
        for a, b in (("miniswe", "static"), ("static", "dynamic")):
            if {a, b} <= set(modes):
                comparisons[f"{a}_vs_{b}__{model}"] = _pair_compare((model, a), (model, b))
    if "miniswe" in modes and "dynamic" in modes:
        for m in models:
            comparisons[f"same_model_harness__{m}"] = _pair_compare((m, "miniswe"), (m, "dynamic"))
        if len(models) >= 2:
            light, flag = models[0], models[-1]
            comparisons[f"cross_model__{light}_dynamic_vs_{flag}_miniswe"] = _pair_compare(
                (flag, "miniswe"), (light, "dynamic")
            )

            # Ratio of light to flagship pricing at which cost per normal success breaks even.
            a = by_cell[f"{flag}::miniswe"]
            b = by_cell[f"{light}::dynamic"]
            if a["end_to_end"] and b["end_to_end"] and b["iso_rate_total_cost_cny"]:
                comparisons[f"cross_model__{light}_dynamic_vs_{flag}_miniswe"]["break_even_rate_ratio"] = round(
                    a["iso_rate_total_cost_cny"] * b["end_to_end"] /
                    (b["iso_rate_total_cost_cny"] * a["end_to_end"]), 5)
    return {
        "status": "pass",
        "protocol_sha256": expected_sha,
        "tasks": len(tasks),
        "repositories": len({t["repository"].lower() for t in tasks.values()}),
        "total_runs": len(archive["runs"]),
        "total_replay_matched": len(archive["runs"]),
        "by_cell": by_cell,
        "comparisons": comparisons,
    }


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def verify_controls(protocol, tasks, image_id):
    if protocol["image_id"] != image_id or tasks != protocol["tasks"]:
        raise ValueError("Frozen image or task inputs changed")
    if protocol["runtime_sha256"] != runtime_hash():
        raise ValueError("Evaluator or runtime changed after freeze")


def validate_ground_truth(gt, records, image_id):
    flags = ("ok", "base_visible_pass", "base_hidden_fails_as_expected", "fix_visible_pass", "fix_hidden_pass")
    if gt["image_id"] != image_id or len(gt["results"]) != len(records) or not records:
        raise ValueError("Ground truth does not cover the selected image and tasks")
    for row, meta in zip(gt["results"], records):
        if not all(row.get(k) is True for k in flags) or any(row.get(k) != v for k, v in meta.items()):
            raise ValueError(f"Ground truth not verified for {meta['task_id']}")


def freeze(args, cfg, records, image_id):
    gt = read(args.work / "ground_truth.json")
    validate_ground_truth(gt, records, image_id)
    models = [x.strip() for x in args.models.split(",")]
    modes = [x.strip() for x in args.modes.split(",")]
    if (len(set(models)) != len(models) or len(set(modes)) != len(modes)
            or not set(modes) <= set(DEFAULT_MODES)
            or not all(re.fullmatch(r"[a-zA-Z0-9_.-]+", m) for m in models)
            or min(args.max_steps, args.max_tokens) <= 0):
        raise ValueError("Invalid or duplicate experiment dimensions")
    profiles = resolve_profiles(models, cfg)
    # A common schedule measures token mix without assuming a discount at any relay.
    rates = {"input": cfg.input_cost_per_1m_usd, "output": cfg.output_cost_per_1m_usd}
    common = {k: round(v * cfg.usd_to_cny, 6) for k, v in rates.items()}
    protocol = {
        "version": 3, "suite": "holdout_v34", "frozen_at": utc_now_iso(),
        "image_id": image_id, "runtime_sha256": runtime_hash(), "tasks": records,
        "ground_truth_sha256": canonical_digest(gt),
        "providers": profile_controls(profiles), "models": models, "modes": modes,
        "max_steps": args.max_steps, "max_tokens": args.max_tokens,
        "context_char_budget": 32000, "cmd_timeout_sec": 35,
        "usd_to_cny": cfg.usd_to_cny,
        "pricing_basis": "common_reference_not_billed",
        "pricing_usd_per_1m": {m: rates for m in models},
        "pricing_cny_per_1m": {m: common for m in models},
        "order": "task-sorted, alternating model and mode order",
    }
    path = args.work / "protocol.json"
    if path.exists() or (args.work / "cells").exists() or (args.work / "traces").exists():
        raise ValueError("Already frozen or attempted. Select a new work directory.")
    write_json_atomic(path, protocol)
    print("FROZEN", canonical_digest(protocol), len(records), models, modes, flush=True)


def replay(row, tasks, protocol, factory):
    tid = row["task_id"]
    trace = RunTrace(task_id=tid, run_id="offline-" + tid, mode=row["mode"],
                     modified_files=row["modified_files"], patch_diff=row["patch_diff"])
    ev = AntiCheatEvaluator(cmd_timeout_sec=protocol["cmd_timeout_sec"] + 10).evaluate(tasks[tid], trace, factory)
    if _verdict_dict(ev) != row["original_verdict"] or ev.touched_test_files != row["touched_test_files"]:
        raise ValueError(f"Replay mismatch: {row['run_id']}")
    print("REPLAY MATCH", row["run_id"], flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for action in ("verify-gt", "freeze", "run", "replay", "score"):
        cmd = sub.add_parser(action)
        if action != "score":
            cmd.add_argument("--work", type=Path, required=True)
            cmd.add_argument("--jobs", type=int, default=4)
        if action in ("freeze", "verify-gt"):
            cmd.add_argument("--tasks", default="")
        if action == "freeze":
            cmd.add_argument("--models", default=",".join(DEFAULT_MODELS))
            cmd.add_argument("--modes", default=",".join(DEFAULT_MODES))
            cmd.add_argument("--max-steps", type=int, default=12)
            cmd.add_argument("--max-tokens", type=int, default=48000)
        if action == "run":
            cmd.add_argument("--output", type=Path, default=SUITE_DIR / "evidence.json")
        if action in ("replay", "score"):
            cmd.add_argument("archive", type=Path, nargs="?", default=SUITE_DIR / "evidence.json")
    args = parser.parse_args(argv)
    if args.cmd in ("score", "replay"):
        archive = read(args.archive)
        report = score_archive(archive)
        protocol = archive["protocol"]
        if report != archive["summary"]:
            raise ValueError("Stale summary in archive")
        if args.cmd == "score":
            print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
            return 0
    elif args.cmd == "run":
        protocol = read(args.work / "protocol.json")
    cfg = load_settings()
    cache_dir = Path(tempfile.gettempdir()) / "tc34cache"
    if args.cmd in ("run", "replay"):
        wanted = [r["task_id"] for r in protocol["tasks"]]
    else:
        wanted = [x.strip() for x in args.tasks.split(",") if x.strip()]
    paths = discover_manifest_paths(wanted)
    if not paths or len(set(paths)) != len(paths) or not 1 <= args.jobs <= 16:
        raise ValueError("Empty or duplicate tasks, or invalid concurrency")
    image_id = WSL2DockerSandbox(distro=cfg.wsl_distro, image=cfg.docker_image).image_id()

    def make_sb():
        return WSL2DockerSandbox(distro=cfg.wsl_distro, image=image_id, default_timeout_sec=35)

    if args.cmd == "verify-gt":
        def verify(mp):
            return verify_ground_truth([mp], args.work, cache_dir, make_sb)[0]
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            rows = list(pool.map(verify, paths))
        write_json_atomic(args.work / "ground_truth.json", {"image_id": image_id, "results": rows})
        if not all(r["ok"] for r in rows):
            return 1
        print(f"ALL {len(rows)} TASKS PASSED DOCKER GROUND-TRUTH VERIFICATION.")
        return 0

    staged = [stage_one(mp, args.work, cache_dir) for mp in paths]
    tasks = {t.task_id: t for t, _, _ in staged}
    records = [meta for _, meta, _ in staged]
    if args.cmd == "freeze":
        freeze(args, cfg, records, image_id)
        return 0
    verify_controls(protocol, records, image_id)

    if args.cmd == "replay":
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            list(pool.map(lambda row: replay(row, tasks, protocol, make_sb), archive["runs"]))
        print("ALL REPLAYS MATCH", len(archive["runs"]))
        return 0

    gt = read(args.work / "ground_truth.json")
    validate_ground_truth(gt, records, image_id)
    models, modes = protocol["models"], protocol["modes"]
    profiles = resolve_profiles(models, cfg)
    if (profile_controls(profiles) != protocol["providers"]
            or canonical_digest(gt) != protocol["ground_truth_sha256"]):
        raise ValueError("Provider selection or ground truth changed after freeze")
    sha = canonical_digest(protocol)
    if args.output.exists():
        raise ValueError("Refusing to replace existing evidence")
    jobs = [(t, m, mode) for i, t in enumerate(tasks.values())
            for m in (models if i % 2 == 0 else models[::-1])
            for mode in (modes if i % 2 == 0 else modes[::-1])]
    rows = []
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(run_single_cell, args.work, t, m, mode, protocol, sha, profiles, make_sb)
                   for t, m, mode in jobs]
        for future in as_completed(futures):
            rows.append(future.result())
    verify_controls(protocol, records, image_id)
    rows.sort(key=lambda r: (r["task_id"], r["model"], r["mode"]))
    archive = {"protocol_sha256": sha, "protocol": protocol, "runs": rows, "ground_truth": gt}
    report = score_archive(archive)
    archive["summary"] = report
    write_json_atomic(args.output, archive)
    write_json_atomic(args.output.with_name("summary.json"), report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
