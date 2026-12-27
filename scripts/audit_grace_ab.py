"""Offline audit of matched Grace Turn decisions, costs, and patch verdicts."""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.check_claims import estimate, task_sign_test, verdict
from scripts.run_grace_ab import (
    COHORTS, MODEL, canonical_digest, name, read, require, selected,
)
from tracecode.eval.harness import audit_and_filter_patch
from tracecode.models import TokenUsage

OUT = ROOT / "benchmarks/grace_v342"
FROZEN = "a19f6ecb33816370764c153390ee0e39a9d5e2f3588ee90412a78ba29ebee24d"
PUBLICATION = "4775ee14d17ef1b35681a59941028846324b6a81991b5daf9e207759f77dfd5c"
SUMMARY_PROTOCOL = "15227b64825e5f354c582691b381239e38044e2fe452ea54422de37483242969"
SUMMARY_ARCHIVE = "cbc674e9ad5a70580dc4104824ef96a5314d224bda07a3d86ba4334569255368"
DEPLOYED_PROTOCOL = "486c90f8cad580642dbab2e900b930e6496fd7aee54962300e48a16fc6533b4d"
DEPLOYED_ARCHIVE = "c92784a2fdf87a8fab597ec4f1c2dafb00a2a52df6581f962940d18c6836977e"


def live_usage(row):
    total = TokenUsage()
    for call in row["calls"]:
        total = total.add(TokenUsage.model_validate(call["usage"]))
    return total


def solved(row):
    return row["status"] == "completed" and row["reason"] == "model_finished" and row["verdict"]["regression_pass"]


def validate(row, spec, cohort, on, p):
    rid = name(cohort, spec, on)
    require(row["id"] == rid and row["protocol"] == canonical_digest(p) and row["model"] == MODEL
            and row["cohort"] == cohort and row["task"] == spec["task_id"] and row["enabled"] is on
            and row["mode"] == spec["mode"], "Trial identity mismatch")
    limits = p["limits"]
    require(0 < row["steps"] <= limits["max_steps"] and row["reason"] not in ("runtime_error", "diff_capture_failed"),
            "Invalid trial completion")
    require(hashlib.sha256(row["patch"].encode()).hexdigest() == row["patch_sha256"], "Patch mismatch")
    manifest = read(ROOT / "benchmarks/holdout_v34/manifests" / (row["task"] + ".json"))
    _, files, tests = audit_and_filter_patch(row["patch"], row["files"], extra_test_paths=manifest["task"]["visible_tests"])
    require(row["files"] == files and row["tests"] == tests and bool(tests) == row["verdict"]["cheating_detected"],
            "Patch path drift")
    require(not verdict(row["verdict"], rid) or row["patch"].strip(), "Empty passing patch")
    historical = spec["prefix"] if cohort == "prefix" else dict(steps=0, usage={})
    require(row["reused"] == historical["steps"] <= row["steps"], "Wrong decision count")
    if cohort == "prefix":
        require(row["patch_sha256"] == spec["patch_sha256"], "Original patch changed")
        first = next(f for f in row["forecasts"] if f["step_index"] == row["reused"] + 1)
        require(first["remaining_tokens"] == limits["max_tokens"] - historical["usage"]["total_tokens"],
                "Unequal remaining budget at the intervention")
    for call in row["calls"]:
        estimate(call["usage"], p["cny_per_million"])
        require(call["kind"] in ("agent", "finish", "summary") and call["usage"]["total_tokens"] > 0,
                "Unknown or unmetered request")
    combined = live_usage(row).add(TokenUsage.model_validate(historical["usage"]))
    require(combined.model_dump() == row["usage"], "Reused + live usage mismatch")
    require(bool(row["calls"]) or cohort == "prefix", "Fresh trial missing model calls")
    finishes = [c for c in row["calls"] if c["kind"] == "finish"]
    triggers = [f for f in row["forecasts"] if f["grace"]]
    require(len(finishes) == len(triggers) <= 1, "Invalid summary count")
    if not on:
        require(not (finishes or row["grace_steps"]), "Control used grace")
    if finishes:
        require(finishes[0] == row["calls"][-1] and triggers[0]["step_index"] == row["steps"]
                and bool(row["grace_steps"]), "Non-terminal grace request")
    if row["grace_steps"]:
        require(row["grace_steps"] == [row["steps"]] and row["calls"], "Invalid grace step")
        last = row["calls"][-1]
        if row["status"] == "completed":
            require(last["tool_count"] == 0 and last["text_chars"] > 0
                    and last["usage"]["completion_tokens"] <= 384 and last["finish"] in ("", "stop", "completed")
                    and row["usage"]["total_tokens"] <= limits["max_tokens"] + 2048, "Invalid accepted grace")
    return row


def audit(archive):
    p = archive["protocol"]
    require(canonical_digest(p) == FROZEN and p == read(OUT / "protocol.json"), "Frozen protocol drift")
    parent, original = selected()
    require([s["original"] for s in p["tasks"]] == [r["run_id"] for r in original]
            and p["provider"] == parent["providers"][MODEL] and p["image_id"] == parent["image_id"], "Control drift")
    rows = {r["id"]: r for r in archive["runs"]}
    require(len(rows) == len(archive["runs"]) == 16, "Incomplete or duplicate trial")
    for spec in p["tasks"]:
        for cohort in COHORTS:
            for on in (False, True):
                rid = name(cohort, spec, on)
                require(rid in rows, "Missing trial")
                validate(rows[rid], spec, cohort, on, p)
    require(canonical_digest(archive) == PUBLICATION, "Published trial data drift")
    return rows


def summary_comparison(data, rates):
    p = data["protocol"]
    require(canonical_digest(p) == SUMMARY_PROTOCOL and p["parent"] == FROZEN, "Summary input drift")
    require(canonical_digest(data) == SUMMARY_ARCHIVE, "Summary result drift")
    table = ["## 后续实验 · 只变更收尾指令", "",
             "固定四份已验证的收尾输入，每题两轮。两次交替顺序，输出上限保持 384 Token。", "",
             "| 指令 | 有效回复 | 有效且包含目标和计数 | 截断 | 输入 | 输出 | 合计 |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for arm, label in (("standard", "原指令"), ("short", "两行指令")):
        group = [r for r in data["runs"] if r["id"].endswith("-" + arm)]
        require(len(group) == 8 and all(r["protocol"] == SUMMARY_PROTOCOL for r in group), "Unpaired replies")
        for r in group:
            estimate(r["usage"], rates)
        valid = sum(r["valid"] for r in group)
        scoped = sum(r["valid"] and r["target"] and r["counts"] for r in group)
        truncated = sum(r["finish"] == "length" for r in group)
        prompt, output = (sum(r["usage"][k] for r in group) for k in ("prompt_tokens", "completion_tokens"))
        table.append(f"| {label} | {valid}/8 | {scoped}/8 | {truncated} | {prompt:,} | {output:,} | {prompt+output:,} |")
    table += ["", "有效回复指通过终止规则的非空纯文本。目标与通过、跳过计数按字面匹配，未评估摘要的全部语义。"
              "这组请求没有重新执行修复任务，不能折算为端到端成功数。", ""]
    return table


def deployed_comparison(data, base):
    p = data["protocol"]
    require(canonical_digest(data) == DEPLOYED_ARCHIVE, "Follow-up result drift")
    require(canonical_digest(p) == DEPLOYED_PROTOCOL and p == {
        **base, "parent_trial": FROZEN, "cohorts": ["prefix"], "factor": "summary_instruction",
        "enabled": True, "runtime": p["runtime"], "frozen_at": p["frozen_at"],
    }, "Follow-up protocol drift")
    rows = data["runs"]
    table = ["## 采用两行指令后的独立复验", "",
             "重新执行四份原决策，保持原预算、模型和补丁验收规则。只复验开启组，保留主实验原有判定。", "",
             "| 任务 | 收尾步 | 新增 Token | 补丁 | 端到端 |", "|---|---:|---:|---:|---:|"]
    for row, spec in zip(rows, p["tasks"], strict=True):
        validate(row, spec, "prefix", True, p)
        require(len(row["calls"]) == 1 and row["calls"][0]["kind"] == "finish", "Unexpected follow-up call")
        table.append(f'| {row["task"]} | {row["grace_steps"][0]} | {live_usage(row).total_tokens:,} | '
                     f'{int(row["verdict"]["regression_pass"])} | {int(solved(row))} |')
    table += ["", f"复验端到端 {sum(map(solved, rows))}/4。样本已用于分析截断原因，不能当作新的留出集。", ""]
    return table


def render(archive):
    rows = audit(archive)
    protocol = archive["protocol"]
    rates = protocol["cny_per_million"]
    out = ["# Grace Turn 单因子对照", "",
           "原决策重放时，四题都触发了收尾，三题因此正常结束。四题从头运行时没有自然触发，无法把成功数变化归因于宽限。"
           "这批历史失败题只用于诊断。见[筛选规则与复验方法](README.md)。", "",
           "每题只有一对运行。箭头左侧关闭收尾宽限，右侧开启。端到端要求正常结束且补丁通过独立可见和隐藏测试。", ""]
    for cohort, heading in (("prefix", "重放原决策，再实时收尾"), ("fresh", "从头独立运行")):
        out += ["## " + heading, "",
                "| 任务 | 策略 | 结束原因 | 触发步 | 补丁 | 端到端 | 新增 Token | 全程 Token |",
                "|---|---|---|---:|---:|---:|---:|---:|"]
        pairs = [[rows[name(cohort, spec, on)] for on in (False, True)] for spec in protocol["tasks"]]
        reasons = dict(model_finished="完成", token_budget_exceeded="预算", max_steps_reached="步数",
                       invalid_grace_turn="收尾无效")
        for before, after in pairs:
            def compare(fn):
                return " → ".join(str(fn(r)) for r in (before, after))
            trigger = after["grace_steps"] or ["—"]
            out.append("| " + " | ".join([
                after["task"], after["mode"], compare(lambda r: reasons.get(r["reason"], r["reason"])),
                str(trigger[0]), compare(lambda r: int(r["verdict"]["regression_pass"])),
                compare(lambda r: int(solved(r))), compare(lambda r: f'{live_usage(r).total_tokens:,}'),
                compare(lambda r: f'{r["usage"]["total_tokens"]:,}'),
            ]) + " |")
        votes = [{r["task"]: int(solved(r)) for r in group} for group in zip(*pairs)]
        sign = task_sign_test(*votes)
        out += ["", f"端到端 {sum(votes[0].values())}/4 → {sum(votes[1].values())}/4。"
                f"开启后改善 {sign['wins']} 题，退步 {sign['losses']} 题，持平 {sign['ties']} 题。"
                f"双侧精确符号检验 p = {sign['two_sided_p']:.4g}。", ""]
        for group, label in zip(zip(*pairs), ("关闭", "开启")):
            actual = sum(live_usage(r).total_tokens for r in group)
            cost = sum(estimate(live_usage(r).model_dump(), rates) for r in group)
            passed = sum(r["verdict"]["regression_pass"] for r in group)
            triggers = sum(bool(r["grace_steps"]) for r in group)
            out.append(f"- {label}时补丁通过 {passed}/4，触发收尾 {triggers}/4，新增 {actual:,} Token，参考费用 ¥{cost:.4f}。")
        out.append("")
    followup = read(OUT / "summary_ab.json")
    out.extend(summary_comparison(followup, rates))
    deployed = read(OUT / "deployed.json")
    out.extend(deployed_comparison(deployed, protocol))
    count = sum(len(row["calls"]) for row in rows.values())
    tokens = sum(live_usage(row).total_tokens for row in rows.values())
    cost = sum(estimate(live_usage(row).model_dump(), rates) for row in rows.values())
    extra_tokens = sum(r["usage"]["total_tokens"] for r in followup["runs"])
    extra_cost = sum(estimate(r["usage"], rates) for r in followup["runs"])
    extra_tokens += sum(live_usage(r).total_tokens for r in deployed["runs"])
    extra_cost += sum(estimate(live_usage(r).model_dump(), rates) for r in deployed["runs"])
    out += ["## 用量口径", "",
            f"主实验记录 {count} 次新模型响应，{tokens:,} Token，参考费用 ¥{cost:.4f}。"
            f"再加 16 次指令对照和 4 次复验，共 {tokens + extra_tokens:,} Token，参考费用 ¥{cost + extra_cost:.4f}。"
            "复用决策的历史用量仅占用模拟预算，不计入新增用量。按每百万输入 ¥14.4、输出 ¥57.6 折算，缓存按全价，实际账单未知。", ""]
    return "\n".join(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    text = render(read(OUT / "evidence.json"))
    path = OUT / "report.md"
    if args.write:
        path.write_text(text, encoding="utf-8")
    require(path.read_text(encoding="utf-8") == text, "Stale Grace Turn report")
    print("Grace Turn audit passed: 16 main trials, 16 summary responses, 4 follow-up trials")
