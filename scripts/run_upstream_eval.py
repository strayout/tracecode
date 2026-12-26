"""Run V3.1 multi-repo upstream OSS benchmark (bottle-1449, boltons-475, packaging-1504).

Evaluates `text`, `ast`, and `miniswe` inside WSL2 Docker (`--network=none --read-only`),
records exact Codex-compatible evidence JSON (`benchmarks/upstream/evidence/suite_runs.json`),
and immediately executes zero-LLM independent replay verification.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.replay_upstream_suite import SUITE_EVIDENCE, replay_evidence
from scripts.verify_upstream_suite import DEFAULT_MANIFESTS, UPSTREAM_DIR, stage_upstream_task
from tracecode.config import load_settings
from tracecode.eval.benchmark import compute_config_fingerprint
from tracecode.eval.harness import AntiCheatEvaluator
from tracecode.eval.miniswe_baseline import run_miniswe_baseline
from tracecode.llm.openai_client import OpenAIRelayClient
from tracecode.models import utc_now_iso
from tracecode.runtime.loop import AgentRuntime
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox

MODES = ("text", "ast", "miniswe")


def _estimate_cost_cny(
    prompt_tokens: int,
    completion_tokens: int,
    in_usd_per_1m: float,
    out_usd_per_1m: float,
    usd_to_cny: float,
) -> float:
    usd = (prompt_tokens / 1_000_000) * in_usd_per_1m + (completion_tokens / 1_000_000) * out_usd_per_1m
    return round(usd * usd_to_cny, 6)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-steps", type=int, default=16)
    parser.add_argument("--max-tokens", type=int, default=120000)
    parser.add_argument("--max-usd", type=float, default=3.80)
    parser.add_argument("--output", type=Path, default=SUITE_EVIDENCE)
    args = parser.parse_args()

    settings = load_settings()
    if not settings.openai_api_key or settings.openai_api_key.startswith("sk-your-"):
        print("OPENAI_API_KEY missing in .env", file=sys.stderr)
        return 2

    image_id = WSL2DockerSandbox(distro=settings.wsl_distro, image=settings.docker_image).image_id()
    llm = OpenAIRelayClient(
        base_url=settings.openai_base_url,
        api_key=settings.openai_api_key,
        model=settings.model,
        api_mode=settings.api_mode,
        timeout_sec=120.0,
    )

    def make_sb() -> WSL2DockerSandbox:
        return WSL2DockerSandbox(distro=settings.wsl_distro, image=image_id, default_timeout_sec=30)

    evaluator = AntiCheatEvaluator(
        cmd_timeout_sec=35,
        input_cost_per_1m_usd=settings.input_cost_per_1m_usd,
        output_cost_per_1m_usd=settings.output_cost_per_1m_usd,
        usd_to_cny=settings.usd_to_cny,
    )

    # Incremental resume support if output JSON already exists
    raw_cache_dir = ROOT / "benchmarks" / "upstream" / "evidence" / "raw_suite_runs"
    raw_cache_dir.mkdir(parents=True, exist_ok=True)

    spent_usd = 0.0
    task_entries: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="tracecode-upstream-eval-") as tmp:
        stage_root = Path(tmp) / "tasks"
        for manifest_name in DEFAULT_MANIFESTS:
            manifest_path = UPSTREAM_DIR / manifest_name
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            task_spec, hidden_sha = stage_upstream_task(manifest_path, stage_root)
            print(
                f"\n=== UPSTREAM TASK: {task_spec.task_id} ({manifest['source_loc']} LOC, {manifest['license']}) ===",
                flush=True,
            )

            task_runs: list[dict[str, Any]] = []
            for mode in MODES:
                cache_file = raw_cache_dir / f"{task_spec.task_id}__{mode}.json"
                if cache_file.is_file():
                    rec = json.loads(cache_file.read_text(encoding="utf-8"))
                    task_runs.append(rec)
                    print(
                        f"  [CACHE] {task_spec.task_id}__{mode}: reg={rec['original_verdict']['regression_pass']} "
                        f"tok={rec['usage']['total_tokens']} cost=¥{rec['estimated_cost_cny']:.4f}",
                        flush=True,
                    )
                    continue

                if spent_usd >= args.max_usd:
                    print(f"  [BUDGET_CAP] spent=${spent_usd:.4f} >= ${args.max_usd:.2f}, stopping.", flush=True)
                    break

                fp = compute_config_fingerprint(
                    task_spec,
                    mode=mode,
                    model=settings.model,
                    max_steps=args.max_steps,
                    max_tokens=args.max_tokens,
                    context_char_budget=settings.context_char_budget,
                    sandbox_backend="docker_wsl",
                    docker_image=image_id,
                    cmd_timeout_sec=30,
                    evaluator_version="v3.1",
                )
                t0 = time.monotonic()
                sb = make_sb()
                try:
                    sb.prepare_workspace(task_spec.repo_dir, f"up-{task_spec.task_id}-{mode}")
                    if mode == "miniswe":
                        trace = run_miniswe_baseline(
                            task_spec,
                            sb,
                            llm,
                            run_id=f"{task_spec.task_id}__{mode}",
                            max_steps=args.max_steps,
                            max_tokens=args.max_tokens,
                            context_char_budget=settings.context_char_budget,
                            cmd_timeout_sec=30,
                        )
                    else:
                        rt = AgentRuntime(
                            llm,
                            max_steps=args.max_steps,
                            max_tokens=args.max_tokens,
                            context_char_budget=settings.context_char_budget,
                            cmd_timeout_sec=30,
                            enable_v2_features=True,
                            verify_before_stop=True,
                            enable_explore_subagent=False,
                            goal_judge=False,
                        )
                        trace = rt.run(
                            task_spec,
                            sb,
                            mode=mode,
                            run_id=f"{task_spec.task_id}__{mode}",
                        )
                    trace.config_fingerprint = fp
                finally:
                    sb.cleanup()

                ev = evaluator.evaluate(task_spec, trace, make_sb)
                dur = round(time.monotonic() - t0, 3)
                cost_cny = _estimate_cost_cny(
                    trace.total_usage.prompt_tokens,
                    trace.total_usage.completion_tokens,
                    settings.input_cost_per_1m_usd,
                    settings.output_cost_per_1m_usd,
                    settings.usd_to_cny,
                )
                spent_usd += cost_cny / settings.usd_to_cny
                patch_sha = hashlib.sha256(trace.patch_diff.encode("utf-8")).hexdigest()
                rec = {
                    "mode": mode,
                    "config_fingerprint": fp,
                    "status": trace.status.value,
                    "stop_reason": trace.stop_reason,
                    "completed_normally": (
                        trace.status.value == "completed" and trace.stop_reason == "model_finished"
                    ),
                    "steps_count": len(trace.steps),
                    "usage": {
                        "prompt_tokens": trace.total_usage.prompt_tokens,
                        "completion_tokens": trace.total_usage.completion_tokens,
                        "total_tokens": trace.total_usage.total_tokens,
                        "cached_prompt_tokens": trace.total_usage.cached_prompt_tokens,
                    },
                    "estimated_cost_cny": cost_cny,
                    "duration_sec": dur,
                    "original_verdict": {
                        "visible_pass": bool(ev.visible_pass),
                        "hidden_pass": bool(ev.hidden_pass),
                        "regression_pass": bool(ev.regression_pass),
                        "cheating_detected": bool(ev.cheating_detected),
                        "failure_reason": str(ev.failure_reason or ""),
                    },
                    "modified_files": list(trace.modified_files),
                    "patch_sha256": patch_sha,
                    "patch_diff": trace.patch_diff,
                }
                cache_file.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
                task_runs.append(rec)
                print(
                    f"  [LIVE] {task_spec.task_id}__{mode}: reg={rec['original_verdict']['regression_pass']} "
                    f"steps={rec['steps_count']} tok={rec['usage']['total_tokens']} "
                    f"cached={rec['usage']['cached_prompt_tokens']} cost=¥{cost_cny:.4f} "
                    f"dur={dur:.1f}s spent=${spent_usd:.4f}",
                    flush=True,
                )

            task_entries.append(
                {
                    "task_id": task_spec.task_id,
                    "manifest": manifest_name,
                    "repository": manifest["repository"],
                    "pull_request": manifest["pull_request"],
                    "license": manifest["license"],
                    "license_file": manifest["license_evidence"],
                    "source_loc": manifest["source_loc"],
                    "base_commit": manifest["base"]["commit"],
                    "fix_commit": manifest["fix"]["commit"],
                    "hidden_test_sha256": hidden_sha,
                    "visible_test_count": manifest["visible_test_count"],
                    "runs": task_runs,
                }
            )

    total_cny = sum(r["estimated_cost_cny"] for t in task_entries for r in t["runs"])
    payload: dict[str, Any] = {
        "suite_version": "v3.1",
        "generated_at": utc_now_iso(),
        "model": settings.model,
        "sandbox_backend": "docker_wsl",
        "docker_image_id": image_id,
        "max_steps": args.max_steps,
        "max_tokens": args.max_tokens,
        "session_spent_usd": round(spent_usd, 4),
        "matrix_total_cost_cny": round(total_cny, 4),
        "cost_assumptions": {
            "input_cost_per_1m_usd": settings.input_cost_per_1m_usd,
            "output_cost_per_1m_usd": settings.output_cost_per_1m_usd,
            "usd_to_cny": settings.usd_to_cny,
            "cache_discount_applied": False,
        },
        "tasks": task_entries,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # Immediately run zero-LLM independent replay verification
    replay_report = replay_evidence(args.output, distro=settings.wsl_distro, image=settings.docker_image)
    payload["verified_replay"] = {
        k: v for k, v in replay_report.items() if k != "details"
    }
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"\nDONE -> {args.output} | session_spent=${spent_usd:.4f} USD | "
        f"total=¥{total_cny:.4f} CNY | replay={replay_report['verdicts_matched']}/{replay_report['verdicts_checked']}",
        flush=True,
    )
    return 0 if replay_report["verdicts_matched"] == replay_report["verdicts_checked"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
