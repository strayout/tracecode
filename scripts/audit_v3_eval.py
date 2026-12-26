"""Merge verification, pre-H-V3-2 subagent token accounting, and paired gates for V3 evals."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
V3_DIR = ROOT / "benchmarks" / "results" / "v3_eval"
IN_RATE = 14.4 / 1_000_000
OUT_RATE = 57.6 / 1_000_000
TOKEN_RE = re.compile(r"Tokens spent:\s*(\d+)\s*\(prompt=(\d+),\s*completion=(\d+)\)")


def main() -> int:
    summary = json.loads((V3_DIR / "summary.json").read_text(encoding="utf-8"))

    # 1. Confirm all 84 trace/eval pairs exist before deleting temp dirs
    counts: dict[str, dict[str, int]] = {}
    for suite in ("realworld_multitrial", "longhorizon", "recovery"):
        rd = V3_DIR / suite / "runs"
        traces = [p for p in rd.glob("*.json") if not p.name.endswith(".eval.json")]
        evals = list(rd.glob("*.eval.json"))
        counts[suite] = {"traces": len(traces), "evals": len(evals)}
    print("COUNTS:", json.dumps(counts))
    assert counts["realworld_multitrial"]["traces"] == 48
    assert counts["longhorizon"]["traces"] == 18
    assert counts["recovery"]["traces"] == 18

    for tmp_name in ("v3_eval_lh", "v3_eval_rec"):
        tp = ROOT / "benchmarks" / "results" / tmp_name
        if tp.exists():
            shutil.rmtree(tp)
            print("REMOVED:", tp)

    # 2. Parse Tokens spent inside explore_codebase ToolResult.output (pre-H-V3-2 runs)
    per_run: list[dict] = []
    by_suite_mode: dict[str, dict] = {}
    for suite in ("longhorizon", "recovery"):
        rd = V3_DIR / suite / "runs"
        for tf in sorted(rd.glob("*.json")):
            if tf.name.endswith(".eval.json"):
                continue
            ef = rd / f"{tf.stem}.eval.json"
            tr = json.loads(tf.read_text(encoding="utf-8"))
            ev = json.loads(ef.read_text(encoding="utf-8"))
            mode = str(tr.get("mode", ""))
            run_id = str(tr.get("run_id", tf.stem))
            parent_tok = int(tr.get("total_usage", {}).get("total_tokens", 0))
            parent_cached = int(tr.get("total_usage", {}).get("cached_prompt_tokens", 0))
            parent_cost = float(ev.get("estimated_cost_cny", 0.0))
            sub_calls = 0
            sub_tok = 0
            sub_prompt = 0
            sub_comp = 0
            for st in tr.get("steps", []):
                for res in st.get("tool_results", []):
                    if res.get("name") == "explore_codebase" and res.get("output"):
                        m = TOKEN_RE.search(res["output"])
                        if m:
                            sub_calls += 1
                            sub_tok += int(m.group(1))
                            sub_prompt += int(m.group(2))
                            sub_comp += int(m.group(3))
            sub_cost_upper = sub_prompt * IN_RATE + sub_comp * OUT_RATE
            passed = bool(ev.get("regression_pass") and not ev.get("cheating_detected"))

            # Note: trace.mode for auto runs is stored as the routed mode OR "auto"? Check filename suffix.
            raw_mode = tf.stem.split("__")[1] if "__" in tf.stem else mode
            key = f"{suite}::{raw_mode}"
            bucket = by_suite_mode.setdefault(
                key,
                {
                    "runs": 0,
                    "passed": 0,
                    "parent_tokens": 0,
                    "parent_cached_tokens": 0,
                    "subagent_calls": 0,
                    "subagent_tokens": 0,
                    "subagent_prompt": 0,
                    "subagent_completion": 0,
                    "parent_cost_cny": 0.0,
                    "subagent_cost_upper_cny": 0.0,
                },
            )
            bucket["runs"] += 1
            bucket["passed"] += 1 if passed else 0
            bucket["parent_tokens"] += parent_tok
            bucket["parent_cached_tokens"] += parent_cached
            bucket["subagent_calls"] += sub_calls
            bucket["subagent_tokens"] += sub_tok
            bucket["subagent_prompt"] += sub_prompt
            bucket["subagent_completion"] += sub_comp
            bucket["parent_cost_cny"] += parent_cost
            bucket["subagent_cost_upper_cny"] += sub_cost_upper

            if sub_calls > 0:
                per_run.append(
                    {
                        "suite": suite,
                        "run_id": run_id,
                        "requested_mode": raw_mode,
                        "routed_mode": mode,
                        "passed": passed,
                        "parent_tokens": parent_tok,
                        "subagent_calls": sub_calls,
                        "subagent_tokens": sub_tok,
                        "subagent_prompt": sub_prompt,
                        "subagent_completion": sub_comp,
                        "true_total_tokens": parent_tok + sub_tok,
                        "parent_cost_cny": round(parent_cost, 4),
                        "subagent_cost_upper_cny": round(sub_cost_upper, 4),
                        "true_total_cost_upper_cny": round(parent_cost + sub_cost_upper, 4),
                    }
                )

    for b in by_suite_mode.values():
        b["true_total_tokens"] = b["parent_tokens"] + b["subagent_tokens"]
        b["parent_cost_cny"] = round(b["parent_cost_cny"], 4)
        b["subagent_cost_upper_cny"] = round(b["subagent_cost_upper_cny"], 4)
        b["true_total_cost_upper_cny"] = round(b["parent_cost_cny"] + b["subagent_cost_upper_cny"], 4)

    accounting = {
        "note": (
            "task-1802 (longhorizon) and task-1803 (recovery) started before Audit #5 H-V3-2 fixed parent usage "
            "roll-up; explore_codebase token counts are parsed directly from ToolResult.output. Because subagent output "
            "omits cached_prompt_tokens, subagent_cost_upper_cny uses uncached rates (¥14.4/1M in, ¥57.6/1M out) as a "
            "conservative upper bound."
        ),
        "pricing_cny_per_1m": {"input": 14.4, "output": 57.6},
        "by_suite_mode": by_suite_mode,
        "runs_with_subagent": per_run,
    }
    (V3_DIR / "subagent_token_accounting.json").write_text(
        json.dumps(accounting, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 3. Also summarize realworld_multitrial pass@1, pass@3, tokens, cost directly from traces/evals
    rw_stats: dict[str, dict] = {}
    rw_dir = V3_DIR / "realworld_multitrial" / "runs"
    rw_by_task_mode: dict[tuple[str, str], list[bool]] = {}
    for tf in sorted(rw_dir.glob("*.json")):
        if tf.name.endswith(".eval.json"):
            continue
        ef = rw_dir / f"{tf.stem}.eval.json"
        tr = json.loads(tf.read_text(encoding="utf-8"))
        ev = json.loads(ef.read_text(encoding="utf-8"))
        parts = tf.stem.split("__")
        task_id, mode = parts[0], parts[1]
        passed = bool(ev.get("regression_pass") and not ev.get("cheating_detected"))
        rw_by_task_mode.setdefault((task_id, mode), []).append(passed)
        b = rw_stats.setdefault(
            mode,
            {
                "runs": 0,
                "passed": 0,
                "total_tokens": 0,
                "cached_tokens": 0,
                "total_cost_cny": 0.0,
                "failure_categories": {},
            },
        )
        b["runs"] += 1
        b["passed"] += 1 if passed else 0
        b["total_tokens"] += int(tr.get("total_usage", {}).get("total_tokens", 0))
        b["cached_tokens"] += int(tr.get("total_usage", {}).get("cached_prompt_tokens", 0))
        b["total_cost_cny"] += float(ev.get("estimated_cost_cny", 0.0))
        if not passed:
            fc = str(ev.get("failure_category") or "unknown")
            b["failure_categories"][fc] = b["failure_categories"].get(fc, 0) + 1

    for mode, b in rw_stats.items():
        task_lists = [v for (tid, m), v in rw_by_task_mode.items() if m == mode]
        b["pass_at_1_rate"] = round(b["passed"] / b["runs"], 4) if b["runs"] else 0.0
        b["pass_at_3_tasks"] = sum(1 for lst in task_lists if any(lst))
        b["total_tasks"] = len(task_lists)
        b["avg_tokens"] = round(b["total_tokens"] / b["runs"]) if b["runs"] else 0
        b["total_cost_cny"] = round(b["total_cost_cny"], 4)
        b["cost_per_solved_cny"] = round(b["total_cost_cny"] / b["passed"], 4) if b["passed"] else None

    # 4. Run Codex offline paired regression gate on longhorizon & recovery
    gates: dict[str, dict] = {}
    combos = [
        ("longhorizon_text_vs_explore", V3_DIR / "longhorizon", "text", "explore"),
        ("longhorizon_text_vs_auto", V3_DIR / "longhorizon", "text", "auto"),
        ("recovery_text_vs_goal", V3_DIR / "recovery", "text", "goal"),
        ("recovery_text_vs_auto", V3_DIR / "recovery", "text", "auto"),
    ]
    for label, sdir, bmode, cmode in combos:
        p = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "compare_runs.py"),
                str(sdir),
                str(sdir),
                "--baseline-mode",
                bmode,
                "--candidate-mode",
                cmode,
                "--allow-config-change",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        try:
            parsed = json.loads(p.stdout)
        except json.JSONDecodeError:
            parsed = {"status": "error", "raw_stdout": p.stdout, "raw_stderr": p.stderr}
        parsed["exit_code"] = p.returncode
        gates[label] = parsed

    (V3_DIR / "paired_gates.json").write_text(json.dumps(gates, ensure_ascii=False, indent=2), encoding="utf-8")

    # 5. Print concise digest
    print("REALWORLD_MULTITRIAL:", json.dumps(rw_stats, ensure_ascii=False, indent=2))
    print("SUBAGENT_ACCOUNTING_BY_MODE:", json.dumps(by_suite_mode, ensure_ascii=False, indent=2))
    print("SUBAGENT_RUN_COUNT:", len(per_run))
    print(
        "PAIRED_GATES:",
        json.dumps(
            {
                k: {
                    "status": v.get("status"),
                    "exit_code": v.get("exit_code"),
                    "error": v.get("error"),
                    "counts": v.get("counts"),
                    "reasons": v.get("reasons"),
                }
                for k, v in gates.items()
            },
            ensure_ascii=False,
            indent=2,
        ),
    )
    print("SUMMARY_KEYS:", list(summary.keys()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
