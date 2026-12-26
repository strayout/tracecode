"""Zero-LLM independent WSL2 Docker replayer for the V3.1 multi-repo upstream OSS suite."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.verify_upstream_suite import UPSTREAM_DIR, stage_upstream_task
from tracecode.eval.harness import AntiCheatEvaluator
from tracecode.models import RunTrace
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox

SUITE_EVIDENCE = UPSTREAM_DIR / "evidence" / "suite_runs.json"
VERDICT_FIELDS = ("visible_pass", "hidden_pass", "regression_pass", "cheating_detected", "failure_reason")


def replay_evidence(
    evidence_path: Path = SUITE_EVIDENCE,
    *,
    distro: str = "Ubuntu-E",
    image: str = "tracecode-sandbox:py311",
) -> dict[str, Any]:
    data = json.loads(evidence_path.read_text(encoding="utf-8"))
    image_id = WSL2DockerSandbox(distro=distro, image=image).image_id()

    def make_sb() -> WSL2DockerSandbox:
        return WSL2DockerSandbox(distro=distro, image=image_id, default_timeout_sec=30)

    evaluator = AntiCheatEvaluator(cmd_timeout_sec=35)
    matched = 0
    checked = 0
    details: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="tracecode-upstream-replay-") as tmp:
        stage_root = Path(tmp) / "tasks"
        for task_entry in data["tasks"]:
            manifest_path = UPSTREAM_DIR / task_entry["manifest"]
            task_spec, hidden_sha = stage_upstream_task(manifest_path, stage_root)
            if hidden_sha != task_entry["hidden_test_sha256"]:
                raise ValueError(f"Hidden test SHA-256 mismatch for {task_entry['task_id']}")

            for run in task_entry["runs"]:
                patch_diff = str(run["patch_diff"])
                actual_patch_sha = hashlib.sha256(patch_diff.encode("utf-8")).hexdigest()
                if actual_patch_sha != run["patch_sha256"]:
                    raise ValueError(f"Patch SHA-256 mismatch for {task_entry['task_id']} {run['mode']}")

                label = f"replay-{task_entry['task_id']}-{run['mode']}"
                trace = RunTrace(
                    run_id=label,
                    task_id=task_spec.task_id,
                    mode=run["mode"],
                    patch_diff=patch_diff,
                    modified_files=list(run["modified_files"]),
                )
                ev = evaluator.evaluate(task_spec, trace, make_sb)
                actual_verdict = {k: getattr(ev, k) for k in VERDICT_FIELDS}
                same = actual_verdict == run["original_verdict"]
                checked += 1
                matched += int(same)
                details.append(
                    {
                        "task_id": task_spec.task_id,
                        "mode": run["mode"],
                        "matched": same,
                        "actual": actual_verdict,
                        "expected": run["original_verdict"],
                    }
                )
                print(
                    f"{task_entry['task_id']}__{run['mode']}: {'MATCH' if same else 'MISMATCH'} "
                    f"reg={actual_verdict['regression_pass']} reason={actual_verdict['failure_reason']!r}",
                    flush=True,
                )

    report = {
        "evaluation": "separate_worktrees",
        "docker_image_id": image_id,
        "model_calls": 0,
        "verdicts_matched": matched,
        "verdicts_checked": checked,
        "compared_fields": list(VERDICT_FIELDS),
        "details": details,
    }
    print(f"UPSTREAM_SUITE_REPLAY {matched}/{checked} verdicts reproduced (0 LLM calls)", flush=True)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, default=SUITE_EVIDENCE)
    parser.add_argument("--distro", default="Ubuntu-E")
    parser.add_argument("--image", default="tracecode-sandbox:py311")
    args = parser.parse_args()
    report = replay_evidence(args.evidence, distro=args.distro, image=args.image)
    return 0 if report["verdicts_matched"] == report["verdicts_checked"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
