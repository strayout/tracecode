"""Score one frozen text/ast holdout archive without executing its patches.

Exit 2 for invalid evidence. With --gate, exit 1 for any end-to-end
regression from text to ast. No files are written.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from decimal import Decimal
from pathlib import Path

if __package__:
    from .check_claims import VERDICT, task_sign_test, verdict
else:
    from check_claims import VERDICT, task_sign_test, verdict


MODES = ("text", "ast")
SHA = r"[0-9a-f]{64}"


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _number(value, name, *, integer=False, minimum=0):
    valid = type(value) is int or (not integer and type(value) is float)
    _require(valid and math.isfinite(value) and value >= minimum, f"invalid {name}")
    return value


def _protocol(data):
    protocol = data["protocol"]
    encoded = json.dumps(protocol, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    digest = hashlib.sha256(encoded.encode()).hexdigest()
    _require(data["protocol_sha256"] == digest, "protocol_sha256 mismatch")
    _require(type(protocol["version"]) is int and protocol["version"] == 1, "expected protocol v1")
    _require(protocol["modes"] == list(MODES), "expected text and ast in that order")
    model = protocol["model"]
    _require(isinstance(model, str) and model.strip() and
             not model.strip().lower().startswith(("mock", "demo-", "scripted", "unknown")), "invalid model")
    _require(re.fullmatch("sha256:" + SHA, protocol["image_id"]), "invalid image_id")
    for key in ("max_steps", "max_tokens", "context_char_budget"):
        _number(protocol[key], key, integer=True, minimum=1)
    for kind in ("input", "output"):
        _number(protocol["pricing_cny_per_1m"][kind], kind + " rate")
    tasks, prs = {}, set()
    _require(isinstance(protocol["tasks"], list) and protocol["tasks"], "empty task set")
    for entry in protocol["tasks"]:
        tid, repo, pr = entry["task_id"], entry["repository"], entry["pull_request"]
        _require(isinstance(tid, str) and tid.strip() and tid not in tasks, "invalid or duplicate task_id")
        _require(re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+", repo), f"{tid}: invalid repository")
        _require(re.fullmatch(re.escape(repo) + r"/pull/[1-9]\d*", pr), f"{tid}: mismatched pull_request")
        _require(pr.lower() not in prs, f"{tid}: duplicate pull_request")
        prs.add(pr.lower())
        for key in ("snapshot_sha256", "hidden_sha256"):
            _require(re.fullmatch(SHA, entry[key]), f"{tid}: invalid {key}")
        tasks[tid] = entry
    return protocol, tasks


def _validate(run, protocol, task, digest):
    name = f"{run['task_id']}/{run['mode']}"
    _require(run["protocol_sha256"] == digest, f"{name}: protocol_sha256 mismatch")
    # Extensions may repeat controls, but may never override them for one mode.
    for key in ("model", "image_id", "max_steps", "max_tokens", "context_char_budget", "pricing_cny_per_1m"):
        _require(key not in run or run[key] == protocol[key], f"{name}: mismatched {key}")
    for key in ("repository", "pull_request", "snapshot_sha256", "hidden_sha256"):
        _require(key not in run or run[key] == task[key], f"{name}: mismatched {key}")
    _require(not any(run.get(k) for k in ("cached", "from_cache", "is_cached", "mock", "is_mock")),
             f"{name}: cached or simulated run")
    status, reason = run["status"], run["stop_reason"]
    _require(status in ("completed", "failed", "aborted"), f"{name}: unfinished status")
    _require(isinstance(reason, str) and reason.strip() and reason != "env_fail", f"{name}: invalid stop_reason")
    completed = status == "completed"
    _require(completed == (reason == "model_finished"), f"{name}: contradictory stop_reason")
    steps = _number(run["steps_count"], "steps_count", integer=True)
    _require(steps <= protocol["max_steps"], f"{name}: steps exceed protocol")
    _number(run["duration_sec"], "duration_sec")
    _require(hashlib.sha256(run["patch_diff"].encode()).hexdigest() == run["patch_sha256"],
             f"{name}: patch_sha256 mismatch")
    original, replay = run["original_verdict"], run["replay_verdict"]
    for record in (original, replay):
        verdict(record, name)
        _require(isinstance(record["failure_reason"], str), f"{name}: invalid failure_reason")
    for key in VERDICT:
        _require(original[key] == replay[key], f"{name}: replay mismatch in {key}")

    usage, rates = run["usage"], protocol["pricing_cny_per_1m"]
    prompt, completion, tokens, cached = (
        _number(usage[k], f"{name}.{k}", integer=True)
        for k in ("prompt_tokens", "completion_tokens", "total_tokens", "cached_prompt_tokens")
    )
    _require(prompt + completion == tokens and cached <= prompt and tokens > 0, f"{name}: inconsistent usage")
    # A final model call may overshoot the budget. Keep its cost and patch verdict.
    _require(not completed or tokens < protocol["max_tokens"], f"{name}: completed despite token limit")
    cost = (prompt * Decimal(str(rates["input"])) + completion * Decimal(str(rates["output"]))) / 1_000_000
    passed = original["regression_pass"]
    _require(not passed or run["patch_diff"].strip(), f"{name}: passing patch is empty")
    if "tools" in run:
        _require(isinstance(run["tools"], list) and len(run["tools"]) == steps
                 and all(isinstance(step, list) and all(isinstance(t, str) and t.strip() for t in step)
                         for step in run["tools"]), f"{name}: invalid tool sequence")
    return dict(patch_pass=passed, end_to_end=passed and completed, tokens=tokens, cost_cny=cost)


def _summary(rows):
    total = sum(r["cost_cny"] for r in rows)
    attempts = len(rows)
    passed = sum(r["patch_pass"] for r in rows)
    solved = sum(r["end_to_end"] for r in rows)
    return dict(attempts=attempts, replay_matched=attempts, patch_pass=passed, end_to_end=solved,
                total_tokens=sum(r["tokens"] for r in rows), total_cost_cny=float(total),
                cost_per_attempt_cny=float(total / attempts),
                cost_per_patch_pass_cny=float(total / passed) if passed else None,
                cost_per_end_to_end_cny=float(total / solved) if solved else None)


def score(data: dict) -> dict:
    """Validate the entire manifest and compare ast against text, once per task."""
    try:
        protocol, tasks = _protocol(data)
        _require(isinstance(data["runs"], list), "expected runs array")
        rows = {mode: {} for mode in MODES}
        run_ids = set()
        for run in data["runs"]:
            task, mode = run["task_id"], run["mode"]
            _require(task in tasks and mode in rows, f"unexpected task/mode: {task}/{mode}")
            _require(task not in rows[mode], f"duplicate run: {task}/{mode}")
            if "run_id" in run:
                rid = run["run_id"]
                _require(isinstance(rid, str) and rid.strip() and rid not in run_ids, "invalid or duplicate run_id")
                run_ids.add(rid)
            rows[mode][task] = _validate(run, protocol, tasks[task], data["protocol_sha256"])
        _require(not run_ids or len(run_ids) == len(data["runs"]), "missing run_id")
        for mode in MODES:
            missing = sorted(tasks.keys() - rows[mode].keys())
            _require(not missing, f"missing {mode}: {missing}")
        paired = {}
        for key in ("patch_pass", "end_to_end", "tokens", "cost_cny"):
            # Higher success counts win. Lower costs and token counts win.
            direction = 1 if key in ("patch_pass", "end_to_end") else -1
            paired[key] = task_sign_test(*(
                {tid: row[key] * direction for tid, row in rows[m].items()} for m in MODES
            ))
        losses = sorted(t for t in tasks if rows["text"][t]["end_to_end"] and not rows["ast"][t]["end_to_end"])
        repos = {t["repository"].lower() for t in tasks.values()}
        return dict(status="fail" if losses else "pass", protocol_sha256=data["protocol_sha256"],
                    model=protocol["model"], tasks=len(tasks), repositories=len(repos),
                    by_mode={mode: _summary(list(rows[mode].values())) for mode in MODES},
                    paired=paired, regressions=losses)
    except (KeyError, TypeError, AttributeError, ArithmeticError) as exc:
        raise ValueError(f"invalid or missing evidence: {exc}") from exc


def markdown(report):
    def price(value):
        return "—" if value is None else f"{value:.6f}"

    lines = [
        "# 留出集配对评测",
        "",
        f"模型 {report['model']}，{report['repositories']} 个仓库，{report['tasks']} 对任务。"
        f"端到端门禁 {report['status'].upper()}。",
        "",
        "| 模式 | 复验一致 | 补丁通过 | 端到端成功 | Token | 总费用 | 每次尝试 | 每次补丁通过 | 每次端到端成功 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for mode, row in report["by_mode"].items():
        counts = [f"{row[k]}/{row['attempts']}" for k in ("replay_matched", "patch_pass", "end_to_end")]
        costs = [price(row[k]) for k in ("total_cost_cny", "cost_per_attempt_cny", "cost_per_patch_pass_cny",
                                         "cost_per_end_to_end_cny")]
        lines.append("| " + " | ".join([mode, *counts, str(row["total_tokens"]), *costs]) + " |")
    lines += ["", "费用单位为人民币，按协议单价估算，含失败尝试。分母为零时显示 —。",
              "", "| ast 相对 text | 胜 | 负 | 平 | 双侧精确 p 值 |", "|---|---:|---:|---:|---:|"]
    for key, label in (("patch_pass", "补丁通过"), ("end_to_end", "端到端成功"), ("tokens", "Token 更少"),
                       ("cost_cny", "费用更低")):
        row = report["paired"][key]
        lines.append(f"| {label} | {row['wins']} | {row['losses']} | {row['ties']} | {row['two_sided_p']:.6g} |")
    lines += ["", "每题计一次，符号检验排除平局。复验只对照归档判定，不重跑测试。",
              "", "端到端退化任务为 " + ("、".join(report["regressions"]) or "无") + "。",
              "", f"协议 SHA-256 `{report['protocol_sha256']}`"]
    return "\n".join(lines)


def _unique(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--format", choices=["json", "markdown"], default="json")
    parser.add_argument("--gate", action="store_true", help="Exit 1 for any text to ast end-to-end regression")
    args = parser.parse_args(argv)
    try:
        data = json.loads(args.archive.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)
        report = score(data)
        print(markdown(report) if args.format == "markdown" else json.dumps(report, indent=2, allow_nan=False))
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}))
        return 2
    return int(args.gate and report["status"] == "fail")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
