"""Independently bind published V3.4 results to the pre-run protocol and regenerate tables offline."""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.run_holdout_v34 import (DEFAULT_MODES, DEFAULT_MODELS, SUITE_DIR, canonical_digest,
                                     read, score_archive)
from tracecode.eval.harness import audit_and_filter_patch
from tracecode.models import RunTrace

# The publication is a single preregistered experiment. Custom reruns use run_holdout_v34.py score.
FROZEN = "dd9adb15cc17821f82b57693862d0c6fd2c6be67ff94a6aa63bb02e5b785a21b"
NAMES = dict(zip(DEFAULT_MODELS, ("Flash", "Astra")))
LABELS = dict(miniswe="极简", static="静态", dynamic="动态")


def check(ok, label):
    if not ok:
        raise ValueError(label)


def check_trace(row, work):
    trace = RunTrace.model_validate_json(
        (work / "traces" / (row["run_id"].removeprefix("v34-") + ".trace.json")).read_bytes())
    fields = dict(run_id=trace.run_id, model=trace.model, task_id=trace.task_id,
                  effective_mode=trace.mode, status=trace.status.value, stop_reason=trace.stop_reason,
                  patch_diff=trace.patch_diff, escalation_events=trace.escalation_events,
                  steps_count=len(trace.steps), tools=[[t.name for t in s.tool_calls] for s in trace.steps],
                  selected_mode_reason=trace.selected_mode_reason, protocol_sha256=trace.config_fingerprint,
                  llm_ms=trace.total_llm_ms, tool_ms=trace.total_tool_exec_ms, compaction_count=trace.compaction_count)
    check(all(row[k] == v for k, v in fields.items()), f"Trace mismatch {trace.run_id}")
    check(all(getattr(trace.total_usage, k) == v for k, v in row["usage"].items()), "Usage mismatch")
    check(trace.sandbox_backend == "docker_wsl", "Unexpected sandbox")
    if trace.task_id == "distro_319" and row["mode"] == "dynamic" and trace.model == DEFAULT_MODELS[-1]:
        check(scope_trace(trace) == read(SUITE_DIR / "distro_trace.json"), "Distro trace excerpt drift")


def scope_trace(trace):
    """Only export test targets, results and usage, never provider messages or local paths."""
    steps = []
    for step in trace.steps:
        targets = {call.id: call.arguments.get("target") or "all" for call in step.tool_calls if call.name == "run_tests"}
        checks = []
        for result in step.tool_results:
            if result.name == "run_tests":
                status = re.match(r"\[EXIT=(\d+)", result.output)
                checks.append({"target": targets[result.tool_call_id], "exit": int(status[1]) if status else None})
        steps.append({"step": step.step_index, "tokens": step.usage.total_tokens, "tests": checks,
                      "guardrail": step.guardrail_event})
    return {"run_id": trace.run_id, "stop_reason": trace.stop_reason, "steps": steps}


def check_inputs(root: Path):
    protocol = read(root / "protocol.json")
    check(canonical_digest(protocol) == FROZEN, "Frozen protocol changed")
    check(tuple(protocol["modes"]) == DEFAULT_MODES and tuple(protocol["models"]) == DEFAULT_MODELS,
          "Unexpected experiment arms")
    gt = read(root / "ground_truth.json")
    check(canonical_digest(gt) == protocol["ground_truth_sha256"], "Invalid ground truth")
    paths = sorted((root / "manifests").glob("*.json"))
    check([p.stem for p in paths] == [m["task_id"] for m in protocol["tasks"]], "Manifest set mismatch")
    check(len(paths) == len({m["repository"].lower() for m in protocol["tasks"]}) == 15, "Repository overlap")
    manifests = {}
    for path, meta in zip(paths, protocol["tasks"]):
        m = read(path)
        check(canonical_digest(m) == meta["manifest_sha256"], f"Manifest drift {path.name}")
        check(m["hidden_tests"]["source"] in m["fix"]["sha256"], "Unpinned hidden tests")
        manifests[path.stem] = m
    return manifests


def audit(archive, root=SUITE_DIR, work=None):
    manifests = check_inputs(root)
    check(archive["protocol_sha256"] == FROZEN, "Archive does not match publication")
    summary = score_archive(archive)
    scope = read(root / "scope_check.json")
    check(scope["protocol_sha256"] == FROZEN and scope["post_hoc"] is True
          and scope["image_id"] == archive["protocol"]["image_id"], "Invalid diagnostic context")
    check([x["task_id"] for x in scope["untouched_base"]] == list(manifests), "Incomplete scope diagnostic")
    excerpt = read(root / "distro_trace.json")
    source = next(r for r in archive["runs"] if r["run_id"] == excerpt["run_id"])
    check(source["stop_reason"] == excerpt["stop_reason"] and source["steps_count"] == len(excerpt["steps"])
          and source["usage"]["total_tokens"] == sum(s["tokens"] for s in excerpt["steps"]),
          "Inconsistent scope example")
    check(summary == archive["summary"] == read(root / "summary.json"), "Stale summary")
    for r in archive["runs"]:
        mode, model, tid = r["mode"], r["model"], r["task_id"]
        check(r["run_id"] == f"v34-{tid}__{model}__{mode}", "Incorrect run ID")
        check(r["effective_mode"] in ({"text", "ast", "explore"} if mode == "static" else {mode}),
              "Incorrect runtime mode")
        check(r["steps_count"] <= archive["protocol"]["max_steps"], "Step budget exceeded")
        _, files, tests = audit_and_filter_patch(r["patch_diff"], r["modified_files"],
                                                extra_test_paths=manifests[tid]["task"]["visible_tests"])
        check(files == r["modified_files"] and tests == r["touched_test_files"], "Patch audit mismatch")
        check(not r["original_verdict"]["regression_pass"] or bool(r["patch_diff"].strip()),
              "Empty patch reported as passing")
        previous = 0
        for event in r["escalation_events"]:
            check(previous < event["step_index"] <= r["steps_count"], "Invalid escalation step")
            check(event["from_tier"] in ("text", "ast") and event["to_tier"] in ("ast", "explore")
                  and event["from_tier"] != event["to_tier"] and event["unlocked_tools"]
                  and event["trigger"], "Invalid escalation transition")
            previous = event["step_index"]
        if work:
            check_trace(r, work)
    return summary


def totals(rows, rates):
    """Reprice all attempts. Missing cached-input rate means no discount."""
    price = [rates[k] for k in ("input", "output")]
    cached = rates.get("cached_input", price[0])
    if not all(type(x) in (int, float) and math.isfinite(x) and x >= 0 for x in [*price, cached]):
        raise ValueError("Rates must be non-negative finite numbers")
    amount, solved = 0.0, 0
    for r in rows:
        u = r["usage"]
        amount += ((u["prompt_tokens"] - u["cached_prompt_tokens"]) * price[0]
                   + u["cached_prompt_tokens"] * cached + u["completion_tokens"] * price[1]) / 1e6
        solved += int(r["completed_normally"] and r["original_verdict"]["regression_pass"])
    return {"attempts": len(rows), "cost_cny": round(amount, 6),
            "per_attempt": round(amount / len(rows), 6), "per_success": round(amount / solved, 6) if solved else None}


def groups(archive):
    for model in DEFAULT_MODELS:
        for mode in DEFAULT_MODES:
            yield model, mode, [r for r in archive["runs"] if (r["model"], r["mode"]) == (model, mode)]


def cell(row):
    if row["original_verdict"]["regression_pass"]:
        return "成功" if row["completed_normally"] else "仅补丁"
    if row["original_verdict"]["cheating_detected"]:
        return "触及测试"
    if not row["patch_diff"].strip():
        return "无补丁"
    return "隐藏失败" if row["original_verdict"]["visible_pass"] else "可见失败"


def markdown(archive):
    summary = archive["summary"]
    p = archive["protocol"]
    rates = p["pricing_cny_per_1m"][DEFAULT_MODELS[0]]
    rows = archive["runs"]
    lines = [
        "# V3.4 逐题重放报告", "",
        f"冻结时间 {p['frozen_at']}。{summary['repositories']} 个仓库各取一个修复 PR，"
        f"{summary['total_runs']} 次尝试，独立重放判定一致 {summary['total_replay_matched']} 次。",
        "", "## 成功率与开销", "",
        "每组各跑 15 题。补丁通过要求可见与隐藏测试均通过且未触及受保护的测试。"
        "端到端成功还要求模型主动正常结束。所有失败尝试均计入分子中的总费用。", "",
        f"统一参考价为每百万输入 Token ¥{rates['input']:.2f}、输出 ¥{rates['output']:.2f}，缓存按输入全价。"
        "以下金额用于比较用量结构，不代表服务商账单。", "",
        "| 模型 | 策略 | 补丁通过 | 端到端 | 成功率 | 总 Token | 每题 ¥ | 每次成功 ¥ | 发生升级的任务 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for model, mode, group in groups(archive):
        s = summary["by_cell"][model + "::" + mode]
        cost = s["cost_per_end_to_end_cny"]
        lines.append(f"| {NAMES[model]} | {LABELS[mode]} | {s['patch_pass']} | {s['end_to_end']} | "
                     f"{s['end_to_end_rate']:.1%} | {s['total_tokens']:,} | {s['cost_per_attempt_cny']:.4f} | "
                     f"{cost if cost is not None else '—'} | {s['escalation_runs']} |")
    lines += ["", "## 配对检验", "",
              "每个 PR 一票，比较端到端成功。胜负按候选相对基线计算，双侧精确符号检验排除平局。"
              "各比较共享题目，未做多重检验校正。", "",
              "| 基线 | 候选 | 胜 | 负 | 平 | 双侧 p |", "|---|---|---:|---:|---:|---:|"]
    def label(key):
        model, mode = key.split("::")
        return NAMES[model] + " " + LABELS[mode]
    for item in summary["comparisons"].values():
        ev = item["end_to_end"]
        lines.append(f"| {label(item['baseline'])} | {label(item['candidate'])} | {ev['wins']} | "
                     f"{ev['losses']} | {ev['ties']} | {ev['two_sided_p']:.4f} |")
    cross = next(c for k, c in summary["comparisons"].items() if k.startswith("cross_model__"))
    if "break_even_rate_ratio" in cross:
        lines += ["", "若输入价和输出价同比例变化且忽略缓存折扣，Flash 动态策略的两项单价需低于 "
                  f"Astra 的 **{cross['break_even_rate_ratio']:.2%}**，每次端到端成功的费用才更低。"
                  "这项估算不假设两者成功率相等。"]
    lines += ["", "## 逐题结果", "", "“仅补丁”表示补丁通过但任务未正常结束。点击 PR 可查看上游变更。", "",
              "| PR | " + " | ".join(NAMES[m] + " " + LABELS[k] for m, k, _ in groups(archive)) + " |",
              "|---|" + "---|" * len(summary["by_cell"])]
    for task in p["tasks"]:
        tid = task["task_id"]
        values = [cell(next(r for r in group if r["task_id"] == tid)) for _, _, group in groups(archive)]
        lines.append(f"| [{tid}]({task['pull_request']}) | " + " | ".join(values) + " |")
    lines += ["", "## 运行时观察", "",
              "| 模型和策略 | 正常结束 | 超出 Token | 步数耗尽 | 其他停止 | 无补丁 |",
              "|---|---:|---:|---:|---:|---:|"]
    for model, mode, group in groups(archive):
        reasons = Counter(r["stop_reason"] for r in group)
        counts = [reasons.pop(k, 0) for k in ("model_finished", "token_budget_exceeded", "max_steps_reached")]
        counts += [sum(reasons.values()), sum(not r["patch_diff"].strip() for r in group)]
        lines.append(f"| {NAMES[model]} {LABELS[mode]} | " + " | ".join(map(str, counts)) + " |")
    lines += ["", "每步在收到模型回复后检查 Token 用量，最后一轮可能越过阈值。"
              "升级只改变可用工具，工具是否被调用单独统计。", ""]
    for name in ("repo_map", "find_references", "explore_codebase"):
        count = sum(step.count(name) for r in rows if r["mode"] == "dynamic" for step in r["tools"])
        lines.append(f"- 动态组父模型请求 `{name}` 共 {count} 次。")
    for r in rows:
        for e in r["escalation_events"]:
            lines.append(f"- {r['task_id']} · {NAMES[r['model']]} 第 {e['step_index']} 步 "
                         f"{e['from_tier']} → {e['to_tier']}，触发条件 `{e['trigger']}`，结果为{cell(r)}。")
    lines += ["", f"全部尝试共 {sum(r['usage']['total_tokens'] for r in rows):,} Token。"
              "模型标识与对照设计见[复现实验说明](README.md)。", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, help="Additionally compare the private local traces")
    parser.add_argument("--rates", type=Path, help="Reprice with per-model CNY rates without changing the archive")
    parser.add_argument("--write-report", action="store_true")
    args = parser.parse_args()
    archive = read(SUITE_DIR / "evidence.json")
    summary = audit(archive, work=args.work)
    report = markdown(archive)
    destination = SUITE_DIR / "report.md"
    if args.write_report:
        destination.write_text(report, encoding="utf-8", newline="\n")
    check(destination.read_text(encoding="utf-8") == report, "Report changed. Run with --write-report.")
    print(f"V3.4 audit passed: {summary['total_runs']} cells, protocol {FROZEN}")
    if args.rates:
        rates = read(args.rates)
        print(json.dumps({m + "::" + mode: totals(rows, rates[m]) for m, mode, rows in groups(archive)}, indent=2))


if __name__ == "__main__":
    main()
