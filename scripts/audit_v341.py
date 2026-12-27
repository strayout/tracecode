"""Regenerate the paired budget and prompt analyses without credentials or Docker."""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.audit_v34 import FROZEN, LABELS, NAMES, check, check_inputs, totals
from scripts.check_claims import task_sign_test
from scripts.run_holdout_v34 import (
    SUITE_DIR, canonical_digest, estimate_cny, read, score_archive, write_json_atomic,
)
from tracecode.eval.harness import audit_and_filter_patch
from tracecode.models import RunTrace

OUT = ROOT / "benchmarks" / "holdout_v341"
BUDGET = "4f9f4c8dc8797ebe57a134d4cfabeb55e9505c7483c86152787abfb71891ca34"
PROMPT = "bc3f875114583934f5c0d53397acc1d5bc9f58e180498d0d1a399420fd48c6e6"
# Publication checksum including the sanitized excerpts. Unlike the protocols,
# it was computed after scoring and only checks subsequent archive drift.
PUBLICATION = "b1b88627f889c97c2e6f09bc081a1f749b222d53ada536c20fb06c03675904df"
TASKS = ("bidict-411", "pathspec-197", "tenacity-741")
TOOLS = ("find_references", "repo_map")


def load_arm(path, digest, manifests):
    archive = read(path / "evidence.json")
    protocol = archive["protocol"]
    check(canonical_digest(protocol) == digest and protocol == read(path / "protocol.json"), "Protocol drift")
    check(score_archive(archive) == archive["summary"] == read(path / "summary.json"), "Stale summary")
    for row in archive["runs"]:
        tid, model, mode = row["task_id"], row["model"], row["mode"]
        check(row["run_id"] == f"v34-{tid}__{model}__{mode}", "Run identity mismatch")
        check(row["steps_count"] <= protocol["max_steps"], "Step limit exceeded")
        _, files, tests = audit_and_filter_patch(
            row["patch_diff"], row["modified_files"], extra_test_paths=manifests[tid]["task"]["visible_tests"])
        check(files == row["modified_files"] and tests == row["touched_test_files"], "Patch audit mismatch")
        check(not passed(row) or row["patch_diff"].strip(), "Missing passing patch")
    return archive


def check_axes(old, high, prompt):
    a, b, c = (arm["protocol"] for arm in (old, high, prompt))
    check(b == {**a, "max_steps": 16, "max_tokens": 96000, "frozen_at": b["frozen_at"]},
          "Budget comparison changed another axis")
    tasks = [m for m in b["tasks"] if m["task_id"] in TASKS]
    ground = high["ground_truth"]
    subset = {**ground, "results": [m for m in ground["results"] if m["task_id"] in TASKS]}
    check(prompt["ground_truth"] == subset and len(tasks) == 3, "Prompt fixtures changed")
    check(c == {**b, "modes": ["dynamic"], "tasks": tasks, "ground_truth_sha256": canonical_digest(subset),
                "frozen_at": c["frozen_at"], "runtime_sha256": c["runtime_sha256"]}, "Prompt controls changed")
    check(b["runtime_sha256"] != c["runtime_sha256"], "Prompt arm needs its own runtime")


def passed(row):
    return row["original_verdict"]["regression_pass"]


def solved(row):
    return passed(row) and row["completed_normally"]


def paired(rows, other, metric):
    def by_task(group):
        votes = Counter()
        for row in group:
            votes[row["task_id"]] += int(metric(row))
        return votes

    before, after = by_task(rows), by_task(other)
    check(before.keys() == after.keys(), "Unpaired tasks")
    return task_sign_test(before, after)


def subset(arm):
    return {r["run_id"]: r for r in arm["runs"] if r["mode"] == "dynamic" and r["task_id"] in TASKS}


def load_trace(row, work):
    name = row["run_id"].removeprefix("v34-")
    trace = RunTrace.model_validate_json((work / "traces" / (name + ".trace.json")).read_bytes())
    check(trace.run_id == row["run_id"] and trace.config_fingerprint == row["protocol_sha256"]
          and trace.patch_diff == row["patch_diff"] and trace.total_usage.total_tokens == row["usage"]["total_tokens"]
          and [[t.name for t in s.tool_calls] for s in trace.steps] == row["tools"], "Mismatched private trace")
    return trace


def extract_calls(row, work):
    """Export only reference calls, with execution results bound to exact step and call IDs."""
    trace = load_trace(row, work)
    records = []
    for step in trace.steps:
        results = {r.tool_call_id: r for r in step.tool_results}
        for call in step.tool_calls:
            if call.name not in TOOLS:
                continue
            res = results.get(call.id)
            ok = bool(res and res.ok and res.name == call.name)
            record = dict(step=step.step_index, name=call.name, ok=ok)
            if call.name == "find_references":
                record["symbol"] = call.arguments.get("symbol")
                record["visible_hits"] = len(re.findall(r"(?m)^.+\.py:\d+ \[", res.output)) if ok else 0
            records.append(record)
    return records


def extract_stops(arm, work):
    records = {}
    for row in arm["runs"]:
        if not passed(row) or solved(row):
            continue
        trace = load_trace(row, work)
        prev, last = trace.steps[-2:]
        result = prev.tool_results[-1]
        records[row["run_id"]] = {
            "previous_tool": result.name,
            "previous_test_passed": bool(result.ok and result.name == "run_tests"
                                         and result.output.startswith("[EXIT=0 |")),
            "last_call_tokens": last.usage.total_tokens,
            "last_guard": last.guardrail_event,
        }
    return records


def validate_calls(rows, records):
    check(records.keys() == rows.keys(), "Incomplete trace excerpts")
    for key, row in rows.items():
        expected = [(i, name) for i, step in enumerate(row["tools"], 1) for name in step if name in TOOLS]
        check([(c["step"], c["name"]) for c in records[key]] == expected, "Trace excerpt mismatch")
        for c in records[key]:
            check(type(c["ok"]) is bool, "Invalid tool result")
            if c["name"] == "find_references":
                check(re.fullmatch(r"[\w.]+", c["symbol"]) and type(c["visible_hits"]) is int
                      and c["visible_hits"] >= 0 and (c["ok"] or not c["visible_hits"]), "Invalid reference result")


def metrics(rows, rates):
    cost = totals(rows, rates)
    unit = cost["per_success"]
    return [sum(map(passed, rows)), sum(map(solved, rows)),
            sum(r["stop_reason"] == "token_budget_exceeded" for r in rows),
            f'{sum(r["usage"]["total_tokens"] for r in rows):,}', f'{cost["cost_cny"]:.2f}',
            "—" if unit is None else f"{unit:.2f}"]


def report(old, high, prompt, calls, interruptions, stops):
    rates = high["protocol"]["pricing_cny_per_1m"]
    common = next(iter(rates.values()))
    lines = [
        "# V3.4.1 对照结果", "",
        "## 同一冻结运行时的预算对照", "",
        "箭头左侧为 48,000 Token / 12 步，右侧为 96,000 Token / 16 步。每组 15 题。金额按统一参考价折算，未扣缓存。", "",
        "| 组合 | 补丁通过 | 端到端 | Token 耗尽 | 总 Token | 参考费用 ¥ | 每次端到端成功 ¥ |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for model, mode in [(m, k) for m in NAMES for k in LABELS] + [(None, None)]:
        name = f"{NAMES[model]} · {LABELS[mode]}" if model else "合计"
        left, right = [metrics([r for r in arm["runs"] if not model or (r["model"], r["mode"]) == (model, mode)],
                               common) for arm in (old, high)]
        lines.append("| " + " | ".join([name] + [f"{a} → {b}" for a, b in zip(left, right)]) + " |")
    lines += ["", "配对单位为仓库。每题分别汇总六个组合的成功数，比较两档预算。双侧精确符号检验排除平局。", ""]
    for label, metric in (("补丁", passed), ("端到端", solved)):
        p = paired(old["runs"], high["runs"], metric)
        lines.append(f"- {label}在 {p['wins']} 题上增加，{p['losses']} 题减少，{p['ties']} 题持平，p = {p['two_sided_p']:.4g}。")
    lines += ["", "每题有六种模型与策略组合。检验为探索性统计，未校正多重比较。", "",
              "| 仓库任务 | 补丁通过 | 端到端 |", "|---|---:|---:|"]
    for task in high["protocol"]["tasks"]:
        tid = task["task_id"]
        pair = [[r for r in a["runs"] if r["task_id"] == tid] for a in (old, high)]
        counts = [" → ".join(str(sum(map(metric, rs))) for rs in pair) for metric in (passed, solved)]
        lines.append(f"| {tid} | {counts[0]} | {counts[1]} |")
    incomplete = {r["run_id"]: r for r in high["runs"] if passed(r) and not solved(r)}
    check(incomplete.keys() == stops.keys(), "Incomplete stop evidence")
    lines += ["", "## 补丁已通过但未正常结束的 96k 样本", "",
              "下表均为 Flash 的预算停止。最后请求列记录模型提出的调用，不能据此认定工具已执行。", "",
              "| 任务 | 策略 | 前一步末项 | 最后请求 | 末轮用量 | 超额 |", "|---|---|---|---|---:|---:|"]
    for key, row in incomplete.items():
        tail = stops[key]
        check(row["stop_reason"] == tail["last_guard"] == "token_budget_exceeded" and NAMES[row["model"]] == "Flash"
              and row["tools"][-2][-1] == tail["previous_tool"], "Stop evidence mismatch")
        prev = tail["previous_tool"] + (" 通过" if tail["previous_test_passed"] else "")
        last = ", ".join(row["tools"][-1]) or "无工具"
        over = row["usage"]["total_tokens"] - high["protocol"]["max_tokens"]
        lines.append(f'| {row["task_id"]} | {LABELS[row["mode"]]} | {prev} | {last} | {tail["last_call_tokens"]:,} | {over:,} |')
    count = sum(t["previous_test_passed"] for t in stops.values())
    lines += ["", f"其中 {count} 条在前一步末尾已有通过的 run_tests。它们是验证收尾机制的候选，尚未测量启用后的成功率。"]
    lines += ["", "## 动态组的提示词对照", "",
              "两侧都是 96,000 Token / 16 步。工具列只计实际成功执行的次数，引用命中按可见结果行计数。", "",
              "| 模型 | 任务 | 模块图 | 引用查找 | 引用命中 | 补丁通过 | 端到端 | Token |",
              "|---|---|---:|---:|---:|---:|---:|---:|"]
    arms = [subset(high), subset(prompt)]
    for key in sorted(arms[0]):
        row = arms[0][key]
        values = []
        for arm, arm_name in zip(arms, ("budget", "prompt")):
            ref = calls[arm_name][key]
            values.append([sum(c["ok"] and c["name"] == name for c in ref) for name in reversed(TOOLS)] +
                          [sum(c.get("visible_hits", 0) for c in ref), int(passed(arm[key])), int(solved(arm[key])),
                           f'{arm[key]["usage"]["total_tokens"]:,}'])
        lines.append(f'| {NAMES[row["model"]]} | {row["task_id"]} | ' +
                     " | ".join(f"{a} → {b}" for a, b in zip(*values)) + " |")
    keys = {r["run_id"] for r in high["runs"]}
    check(all(r["run_id"] in keys and r["reason"] == "provider_rate_limit" for r in interruptions),
          "Unexpected retry")
    for r in interruptions:
        u = r["usage"]
        check(u["total_tokens"] == u["prompt_tokens"] + u["completion_tokens"]
              and all(type(n) is int and n >= 0 for n in u.values()), "Invalid retry usage")
    extra = sum(estimate_cny(r["usage"], common) for r in interruptions)
    used = sum(r["usage"]["total_tokens"] for r in interruptions)
    retried = {r["run_id"] for r in interruptions}
    first = sum(solved(r) for r in high["runs"] if r["run_id"] not in retried)
    paid = high["runs"] + prompt["runs"]
    total = used + sum(r["usage"]["total_tokens"] for r in paid)
    cost = extra + totals(paid, common)["cost_cny"]
    lines += ["", "## 本轮用量", "",
              f"- 如果按首轮服务中断即端到端失败计算，96k 组为 {first}/90。主表使用降并发后的补跑记录。",
              f"- 提示词组新增 6 次，共 {metrics(prompt['runs'], common)[3]} Token，参考费用 ¥{metrics(prompt['runs'], common)[4]}。",
              f"- 表格外另有 {len(interruptions)} 次服务限流中断，已返回 {used:,} Token，参考费用 ¥{extra:.2f}。",
              f"- 以上两组连同中断合计 {total:,} Token，参考费用 ¥{cost:.2f}。未返回的用量无法推算。", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extract", nargs=2, type=Path, metavar=("BUDGET_WORK", "PROMPT_WORK"))
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    manifests = check_inputs(SUITE_DIR)
    old = load_arm(SUITE_DIR, FROZEN, manifests)
    high = load_arm(OUT / "budget", BUDGET, manifests)
    prompt = load_arm(OUT / "prompt", PROMPT, manifests)
    check_axes(old, high, prompt)
    path = OUT / "references.json"
    stop_path = OUT / "late_stops.json"
    rows = {"budget": subset(high), "prompt": subset(prompt)}
    if args.extract:
        check(args.write, "Extraction needs --write")
        calls = {name: {key: extract_calls(row, work) for key, row in arm.items()}
                 for (name, arm), work in zip(rows.items(), args.extract)}
        write_json_atomic(path, calls)
        write_json_atomic(stop_path, extract_stops(high, args.extract[0]))
    calls = read(path)
    check(calls.keys() == rows.keys(), "Unknown arm")
    for name, arm in rows.items():
        validate_calls(arm, calls[name])
    interruptions, stops = read(OUT / "interruptions.json"), read(stop_path)
    check(canonical_digest([high, prompt, calls, interruptions, stops]) == PUBLICATION, "Publication drift")
    text = report(old, high, prompt, calls, interruptions, stops)
    dest = OUT / "report.md"
    if args.write:
        dest.write_text(text, encoding="utf-8")
    check(dest.read_text(encoding="utf-8") == text, "Stale V3.4.1 report")
    print("V3.4.1 paired audit passed (90 + 90 budget cells, 6 prompt pairs)")


if __name__ == "__main__":
    main()
