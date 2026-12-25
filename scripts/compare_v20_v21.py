"""Compute honest V2.0 -> V2.1 delta comparing v2_eval_v20_backup/ against v2_eval/."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
V20_DIR = ROOT / "benchmarks" / "results" / "v2_eval_v20_backup"
V21_DIR = ROOT / "benchmarks" / "results" / "v2_eval"
OUT_PATH = V21_DIR / "v20_vs_v21_delta.json"


def _load_runs(base: Path, suite: str, mode: str) -> dict[str, dict[str, Any]]:
    runs_dir = base / suite / "runs"
    out: dict[str, dict[str, Any]] = {}
    if not runs_dir.is_dir():
        return out
    for p in sorted(runs_dir.glob(f"*__{mode}.json")):
        if p.name.endswith(".eval.json"):
            continue
        ep = p.with_suffix(".eval.json")
        if not ep.is_file():
            continue
        tr = json.loads(p.read_text(encoding="utf-8"))
        ev = json.loads(ep.read_text(encoding="utf-8"))
        out[tr["task_id"]] = {"trace": tr, "eval": ev}
    return out


def _agg(runs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    n = len(runs)
    passed = sum(1 for v in runs.values() if v["eval"].get("regression_pass"))
    tot_tok = sum(v["eval"].get("total_tokens", 0) for v in runs.values())
    tot_steps = sum(v["eval"].get("steps_count", 0) for v in runs.values())
    tot_comp = sum(v["trace"].get("compaction_count", 0) for v in runs.values())
    tot_l1 = sum(
        1
        for v in runs.values()
        for s in v["trace"].get("steps", [])
        for c in s.get("compactions", [])
        if c.get("level") == "L1_offload"
    )
    tot_ra = sum(
        1
        for v in runs.values()
        for s in v["trace"].get("steps", [])
        for tc in s.get("tool_calls", [])
        if tc.get("name") == "read_artifact"
    )
    tot_par = sum(
        s.get("parallel_saved_ms", 0)
        for v in runs.values()
        for s in v["trace"].get("steps", [])
    )
    tot_cost = round(sum(v["eval"].get("estimated_cost_cny", 0.0) for v in runs.values()), 4)
    return {
        "tasks_total": n,
        "pass_count": passed,
        "pass_rate": round(passed / n, 4) if n else 0.0,
        "total_tokens": tot_tok,
        "avg_tokens": round(tot_tok / n, 1) if n else 0.0,
        "total_steps": tot_steps,
        "avg_steps": round(tot_steps / n, 2) if n else 0.0,
        "compaction_count": tot_comp,
        "l1_offload_count": tot_l1,
        "read_artifact_calls": tot_ra,
        "parallel_saved_ms": tot_par,
        "total_cost_cny": tot_cost,
    }


def main() -> int:
    result: dict[str, Any] = {"suites": {}}
    for suite in ("v2_stress", "realworld"):
        r20 = _load_runs(V20_DIR, suite, "text")
        r21 = _load_runs(V21_DIR, suite, "text")
        a20 = _agg(r20)
        a21 = _agg(r21)
        per_task = []
        for tid in sorted(set(r20) | set(r21)):
            t20 = r20.get(tid)
            t21 = r21.get(tid)
            per_task.append(
                {
                    "task_id": tid,
                    "v20_pass": t20["eval"]["regression_pass"] if t20 else None,
                    "v21_pass": t21["eval"]["regression_pass"] if t21 else None,
                    "v20_tokens": t20["eval"]["total_tokens"] if t20 else None,
                    "v21_tokens": t21["eval"]["total_tokens"] if t21 else None,
                    "token_delta": (t21["eval"]["total_tokens"] - t20["eval"]["total_tokens"]) if (t20 and t21) else None,
                    "v20_steps": t20["eval"]["steps_count"] if t20 else None,
                    "v21_steps": t21["eval"]["steps_count"] if t21 else None,
                    "v20_compactions": t20["trace"].get("compaction_count", 0) if t20 else None,
                    "v21_compactions": t21["trace"].get("compaction_count", 0) if t21 else None,
                    "v20_failure": t20["eval"].get("failure_category") if t20 else None,
                    "v21_failure": t21["eval"].get("failure_category") if t21 else None,
                }
            )
        delta_tok_pct = (
            round((a21["total_tokens"] - a20["total_tokens"]) / a20["total_tokens"] * 100, 2)
            if a20["total_tokens"]
            else 0.0
        )
        result["suites"][suite] = {
            "v20_text": a20,
            "v21_text": a21,
            "delta": {
                "pass_count": a21["pass_count"] - a20["pass_count"],
                "total_tokens": a21["total_tokens"] - a20["total_tokens"],
                "total_tokens_pct": delta_tok_pct,
                "compaction_count": a21["compaction_count"] - a20["compaction_count"],
                "l1_offload_count": a21["l1_offload_count"] - a20["l1_offload_count"],
                "read_artifact_calls": a21["read_artifact_calls"] - a20["read_artifact_calls"],
                "total_cost_cny": round(a21["total_cost_cny"] - a20["total_cost_cny"], 4),
            },
            "per_task": per_task,
        }
        print(
            f"[{suite}] V2.0 -> V2.1: pass {a20['pass_count']}/{a20['tasks_total']} -> {a21['pass_count']}/{a21['tasks_total']} | "
            f"tok {a20['total_tokens']} -> {a21['total_tokens']} ({delta_tok_pct:+.1f}%) | "
            f"L1 {a20['l1_offload_count']} -> {a21['l1_offload_count']} | "
            f"read_artifact {a20['read_artifact_calls']} -> {a21['read_artifact_calls']} | "
            f"cost ¥{a20['total_cost_cny']:.4f} -> ¥{a21['total_cost_cny']:.4f}"
        )
    OUT_PATH.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"SAVED -> {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
