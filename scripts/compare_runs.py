"""Compare two TraceCode benchmark suites offline. JSON goes to stdout."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import fields
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tracecode.eval.paired import Limits, compare_runs


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(
        description="Pair one run per task. Exit 0 pass, 1 gate failed, 2 invalid input.",
        epilog="Budgets apply to the candidate, including failed tasks. Zero solves always fails.",
    )
    parser.add_argument("baseline", help="Suite directory containing runs/ or runs/ itself")
    parser.add_argument("candidate", help="Suite directory containing runs/ or runs/ itself")
    parser.add_argument("--baseline-mode", default="text")
    parser.add_argument("--candidate-mode", default="text")
    parser.add_argument(
        "--require-completed", action="store_true",
        help="Count only completed runs with passing patches for all gates. Default counts passing patches.",
    )
    parser.add_argument(
        "--allow-config-change", action="store_true",
        help="Accept changed fingerprints after verifying tests, budgets and evaluator parity",
    )
    parser.add_argument("--min-pairs", type=int, default=1)
    parser.add_argument("--max-regressions", type=int, default=0)
    parser.add_argument("--min-pass-rate", type=float, default=0.0)
    parser.add_argument("--max-total-tokens", type=int)
    parser.add_argument("--max-total-cost-cny", type=float)
    parser.add_argument("--max-cost-per-solve-cny", type=float)
    try:
        args = vars(parser.parse_args(argv))
        limits = Limits(**{f.name: args.pop(f.name) for f in fields(Limits)})
        report = compare_runs(**args, limits=limits)
        print(json.dumps(report, indent=2, allow_nan=False))
    except (ValueError, OverflowError) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}))
        return 2
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
