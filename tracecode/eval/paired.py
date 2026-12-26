"""Offline regression gate for one benchmark suite, with one pair per task.

Reads the primary trace/eval artifacts, never the (possibly stale) summaries.
The cost numerator includes unsuccessful attempts. CNY values are the saved
estimates, with no repricing or assumption about prompt-cache discounts.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from statistics import median
from typing import Any


@dataclass(frozen=True)
class Limits:
    min_pairs: int = 1
    max_regressions: int = 0
    min_pass_rate: float = 0.0
    max_total_tokens: int | None = None
    max_total_cost_cny: float | None = None
    max_cost_per_solve_cny: float | None = None

    def __post_init__(self) -> None:
        for name, value in asdict(self).items():
            if value is None and name in ("max_total_tokens", "max_total_cost_cny", "max_cost_per_solve_cny"):
                continue
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError(f"Invalid {name}: {value}")
            if name in ("min_pairs", "max_regressions", "max_total_tokens") and type(value) is not int:
                raise ValueError(f"{name} must be an integer")
        if self.min_pairs < 1 or self.min_pass_rate > 1:
            raise ValueError("Require min_pairs >= 1 and 0 <= min_pass_rate <= 1")


@dataclass(frozen=True)
class _Run:
    run_id: str
    started_at: datetime
    suffix: str
    model: str
    sandbox_backend: str
    config_fingerprint: str
    status: str
    stop_reason: str
    regression_pass: bool
    tokens: int
    cost: Decimal

    @property
    def end_to_end_pass(self) -> bool:
        return self.status == "completed" and self.regression_pass


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
    except (ValueError, OSError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return data


def _validate(trace: dict, ev: dict, run_id: str) -> _Run:
    for key in ("task_id", "mode", "run_id", "config_fingerprint"):
        if not isinstance(ev.get(key), str) or not ev[key].strip() or ev[key] != trace.get(key):
            raise ValueError(f"missing or inconsistent {key}")
    for key in ("model", "sandbox_backend", "started_at"):
        if not isinstance(trace.get(key), str) or trace[key].strip() in ("", "unknown"):
            raise ValueError(f"missing {key}")
    # Prompt caching is legitimate. A reused benchmark result is not a new run.
    if trace["model"].strip().lower().startswith(("mock", "demo-", "scripted")):
        raise ValueError("mock or demo model cannot be scored")
    for record in (trace, ev):
        if any(record.get(k) for k in ("mock", "is_mock", "is_demo", "cached", "is_cached", "from_cache")):
            raise ValueError("mock or cached result cannot be scored")
        if str(record.get("run_source", "")).lower() in ("mock", "cache", "cached", "replay", "demo"):
            raise ValueError("mock or cached run_source cannot be scored")
    if ev["run_id"] != run_id:
        raise ValueError("run_id does not match filename")
    prefix = f"{ev['task_id']}__{ev['mode']}"
    if not run_id.startswith((prefix + "__", prefix + "-")) and run_id != prefix:
        raise ValueError("run_id does not match task_id and mode")
    started = datetime.fromisoformat(trace["started_at"])
    if started.tzinfo is None:
        raise ValueError("started_at requires a time zone")
    if ev.get("failure_category") == "env_fail" or trace.get("stop_reason") == "env_fail":
        raise ValueError("env_fail cannot be scored")
    if trace.get("status") not in ("completed", "failed", "aborted"):
        raise ValueError("missing or unfinished run status")
    if not isinstance(trace.get("stop_reason", ""), str):
        raise ValueError("invalid stop_reason")
    for key in ("regression_pass", "visible_pass", "hidden_pass", "cheating_detected"):
        if type(ev.get(key)) is not bool:
            raise ValueError(f"missing or invalid {key}")
    passed = ev["visible_pass"] and ev["hidden_pass"] and not ev["cheating_detected"]
    if ev["regression_pass"] != passed:
        raise ValueError("inconsistent regression_pass")
    tokens = ev.get("total_tokens")
    usage = trace.get("total_usage")
    if (
        type(tokens) is not int or tokens < 0 or not isinstance(usage, dict)
        or type(usage.get("total_tokens")) is not int or usage["total_tokens"] != tokens
    ):
        raise ValueError("missing or inconsistent total_tokens")
    cost = ev.get("estimated_cost_cny")
    if type(cost) not in (int, Decimal) or not math.isfinite(cost) or cost < 0:
        raise ValueError("missing or invalid estimated_cost_cny")
    return _Run(
        run_id, started, run_id.removeprefix(prefix), trace["model"], trace["sandbox_backend"],
        ev["config_fingerprint"], trace["status"], trace.get("stop_reason", ""), passed, tokens, Decimal(cost),
    )


def _load(directory: Path, mode: str) -> dict[str, _Run]:
    runs = directory / "runs" if (directory / "runs").is_dir() else directory
    if not runs.is_dir():
        raise ValueError(f"No runs directory: {runs}")
    result = {}
    # Inspect both file types so an orphan trace or evaluation cannot disappear.
    stems = {p.stem.removesuffix(".eval") for p in runs.glob("*.json")}
    for stem in sorted(stems):
        trace = _read(runs / f"{stem}.json")
        ev = _read(runs / f"{stem}.eval.json")
        if trace.get("mode") and trace["mode"] == ev.get("mode") and ev["mode"] != mode:
            continue
        try:
            run = _validate(trace, ev, stem)
        except ValueError as exc:
            raise ValueError(f"{runs / stem}: {exc}") from exc
        task = ev["task_id"]
        if task in result:
            raise ValueError(f"{runs}: duplicate task {task} for {mode}; supply one trial per task")
        result[task] = run
    if not result:
        raise ValueError(f"{runs}: no records for mode {mode}")
    return result


def _summary(runs: dict[str, _Run], require_completed: bool) -> dict:
    regression = sum(r.regression_pass for r in runs.values())
    end_to_end = sum(r.end_to_end_pass for r in runs.values())
    passed = end_to_end if require_completed else regression
    cost = sum(r.cost for r in runs.values())
    tokens = sum(r.tokens for r in runs.values())
    return {
        "regression_pass_count": regression,
        "end_to_end_pass_count": end_to_end,
        "run_statuses": dict(Counter(r.status for r in runs.values())),
        "stop_reasons": dict(Counter(r.stop_reason for r in runs.values())),
        "passed": passed,
        "pass_rate": passed / len(runs),
        "total_tokens": tokens,
        "tokens_per_solve": tokens / passed if passed else None,
        "total_cost_cny": float(cost),
        "cost_per_solve_cny": float(cost / passed) if passed else None,
    }


def _exact_p(wins: int, losses: int) -> float:
    """Two-sided exact sign test on discordant tasks (McNemar for pass/fail)."""
    n = wins + losses
    tail = sum(math.comb(n, i) for i in range(min(wins, losses) + 1))
    return min(1.0, 2 * tail / (1 << n))


def _paired_deltas(values: list) -> dict:
    """Count directions per task, excluding ties from the exact test."""
    lower = sum(v < 0 for v in values)
    higher = sum(v > 0 for v in values)
    return {
        "lower": lower, "higher": higher, "tied": len(values) - lower - higher,
        "median_delta": float(median(values)),
        "sign_test_exact_two_sided_p": _exact_p(lower, higher),
    }


def compare_runs(
    baseline: Path | str,
    candidate: Path | str,
    *,
    baseline_mode: str = "text",
    candidate_mode: str = "text",
    allow_config_change: bool = False,
    require_completed: bool = False,
    limits: Limits = Limits(),
) -> dict[str, Any]:
    """Return a JSON-ready report. Raise ValueError on incomplete or incomparable data."""
    before = _load(Path(baseline), baseline_mode)
    after = _load(Path(candidate), candidate_mode)
    if before.keys() != after.keys():
        raise ValueError(
            f"Missing in baseline: {sorted(after.keys() - before.keys())}; "
            f"missing in candidate: {sorted(before.keys() - after.keys())}"
        )
    pairs = []
    for task in sorted(before):
        a, b = before[task], after[task]
        if (a.model, a.sandbox_backend) != (b.model, b.sandbox_backend):
            raise ValueError(f"{task}: model or sandbox_backend changed")
        if a.suffix != b.suffix:
            raise ValueError(f"{task}: different trial suffixes")
        # The runner reuses task__mode as run_id across independent executions.
        if a.started_at == b.started_at:
            raise ValueError(f"{task}: same started_at, possible cached or copied run")
        if a.config_fingerprint != b.config_fingerprint and not allow_config_change:
            raise ValueError(f"{task}: config_fingerprint changed; verify controls before --allow-config-change")
        pairs.append({
            "task_id": task,
            "model": a.model,
            "sandbox_backend": a.sandbox_backend,
            "baseline_run_id": a.run_id,
            "candidate_run_id": b.run_id,
            "baseline_started_at": a.started_at.isoformat(),
            "candidate_started_at": b.started_at.isoformat(),
            "baseline_fingerprint": a.config_fingerprint,
            "candidate_fingerprint": b.config_fingerprint,
            "baseline_status": a.status,
            "candidate_status": b.status,
            "baseline_stop_reason": a.stop_reason,
            "candidate_stop_reason": b.stop_reason,
            "baseline_regression_pass": a.regression_pass,
            "candidate_regression_pass": b.regression_pass,
            "baseline_end_to_end_pass": a.end_to_end_pass,
            "candidate_end_to_end_pass": b.end_to_end_pass,
            "baseline_pass": a.end_to_end_pass if require_completed else a.regression_pass,
            "candidate_pass": b.end_to_end_pass if require_completed else b.regression_pass,
            "token_delta": b.tokens - a.tokens,
            "cost_delta_cny": float(b.cost - a.cost),
        })

    gains = [p["task_id"] for p in pairs if p["candidate_pass"] and not p["baseline_pass"]]
    losses = [p["task_id"] for p in pairs if p["baseline_pass"] and not p["candidate_pass"]]
    a_summary, b_summary = _summary(before, require_completed), _summary(after, require_completed)
    total = sum(r.cost for r in after.values())
    violations = []
    if len(pairs) < limits.min_pairs:
        violations.append("min_pairs")
    if len(losses) > limits.max_regressions:
        violations.append("max_regressions")
    if not b_summary["passed"]:
        violations.append("no_candidate_solves")
    if b_summary["pass_rate"] < limits.min_pass_rate:
        violations.append("min_pass_rate")
    if limits.max_total_tokens is not None and b_summary["total_tokens"] > limits.max_total_tokens:
        violations.append("max_total_tokens")
    if limits.max_total_cost_cny is not None and total > Decimal(str(limits.max_total_cost_cny)):
        violations.append("max_total_cost_cny")
    if limits.max_cost_per_solve_cny is not None and (
        not b_summary["passed"] or total > Decimal(str(limits.max_cost_per_solve_cny)) * b_summary["passed"]
    ):
        violations.append("max_cost_per_solve_cny")
    return {
        "status": "fail" if violations else "pass",
        "require_completed": require_completed,
        "limits": asdict(limits),
        "violations": violations,
        "pair_count": len(pairs),
        "baseline": {"mode": baseline_mode, **a_summary},
        "candidate": {"mode": candidate_mode, **b_summary},
        "gains": gains,
        "regressions": losses,
        "pass_rate_delta": (len(gains) - len(losses)) / len(pairs),
        "mcnemar_exact_two_sided_p": _exact_p(len(gains), len(losses)),
        "paired_tokens": _paired_deltas([p["token_delta"] for p in pairs]),
        "paired_cost_cny": _paired_deltas([after[t].cost - before[t].cost for t in before]),
        "allow_config_change": allow_config_change,
        "limitations": (
            "Saved CNY estimates only. Legacy artifacts cannot verify hidden tests, pricing or evaluator parity. "
            "Unmarked cache reuse or simulated calls cannot be ruled out from saved artifacts alone. "
            "Paired tests assume independent tasks. The gate checks observed limits, not statistical significance."
        ),
        "pairs": pairs,
    }
