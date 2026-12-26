"""Replay the four archived patches in separate WSL2 Docker test workspaces.

Use --tasks-dir with a previous verify_upstream.py export for offline replay.
Otherwise fetch and verify the pinned upstream task. No model or API key needed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import verify_upstream
from tracecode.eval.harness import AntiCheatEvaluator
from tracecode.models import RunTrace, TaskSpec
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox

EVIDENCE = verify_upstream.MANIFEST.parent / "evidence" / "runs.json"
VERDICT = ("visible_pass", "hidden_pass", "regression_pass", "cheating_detected", "failure_reason")


def check_hash(data: bytes, digest: str, label: str) -> None:
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"SHA-256 mismatch for {label}")


def snapshot(case: dict, evidence: dict, tasks_dir: Path, dest: Path) -> TaskSpec:
    """Only stage the known files. Never execute code from a supplied task on the host."""
    task = case["task"]
    src = tasks_dir / task["task_id"]
    if json.loads((src / "task.json").read_text(encoding="utf-8")) != task:
        raise ValueError("Task description differs from the upstream manifest")
    files = {f"repo/{path}": sha for path, sha in case["base"]["sha256"].items()}
    files["hidden_tests/test_regression.py"] = evidence["hidden_test_sha256"]
    for path, digest in files.items():
        content = (src / path).read_bytes()
        check_hash(content, digest, path)
        target = dest / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return TaskSpec(**task, repo_dir=str(dest / "repo"), hidden_tests_dir=str(dest / "hidden_tests"))


def check_evidence(case: dict, evidence: dict) -> None:
    if (evidence["task_id"] != case["task"]["task_id"]
            or evidence["base_commit"] != case["base"]["commit"]
            or evidence["fix_commit"] != case["fix"]["commit"]):
        raise ValueError("Evidence is for a different upstream task")
    if [r["round"] for r in evidence["rounds"]] != [1, 2]:
        raise ValueError("Expected two rounds")
    for group in evidence["rounds"]:
        if sorted(r["mode"] for r in group["runs"]) != ["ast", "text"]:
            raise ValueError("Each round requires text and ast")
        for run in group["runs"]:
            check_hash(run["patch_diff"].encode(), run["patch_sha256"], run["mode"])
            finished = run["status"] == "completed" and run["stop_reason"] == "model_finished"
            if run["completed_normally"] is not finished:
                raise ValueError("Inconsistent completion status")


def replay(task: TaskSpec, evidence: dict, distro: str, image: str) -> bool:
    image_id = WSL2DockerSandbox(distro=distro, image=image).image_id()
    print(f"Docker image {image_id}")

    def sandbox() -> WSL2DockerSandbox:
        return WSL2DockerSandbox(distro=distro, image=image_id)

    evaluator = AntiCheatEvaluator()
    matched = 0
    for group in evidence["rounds"]:
        for run in group["runs"]:
            label = f"round-{group['round']}-{run['mode']}"
            trace = RunTrace(
                run_id=label, task_id=task.task_id, mode=run["mode"],
                patch_diff=run["patch_diff"], modified_files=run["modified_files"],
            )
            result = evaluator.evaluate(task, trace, sandbox)
            actual = {key: getattr(result, key) for key in VERDICT}
            same = actual == run["original_verdict"]
            matched += int(same)
            print(f"{label}: {'MATCH' if same else 'MISMATCH'} "
                  f"completed_normally={run['completed_normally']} "
                  f"stop={run['stop_reason']} {json.dumps(actual)}")
    print(f"{matched}/4 verdicts reproduced")
    return matched == 4


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks-dir", type=Path, help="Existing verify_upstream.py export root")
    parser.add_argument("--distro", default="Ubuntu-E")
    parser.add_argument("--image", default="tracecode-sandbox:py311")
    args = parser.parse_args()
    try:
        case = json.loads(verify_upstream.MANIFEST.read_text(encoding="utf-8"))
        evidence = json.loads(EVIDENCE.read_text(encoding="utf-8"))
        check_evidence(case, evidence)
        with tempfile.TemporaryDirectory(prefix="tracecode-replay-") as tmp:
            root = Path(tmp)
            tasks_dir = args.tasks_dir
            if tasks_dir is None:
                tasks_dir = root / "export"
                verify_upstream.verify(case, root / "reference", tasks_dir)
            task = snapshot(case, evidence, tasks_dir, root / "snapshot")
            return 0 if replay(task, evidence, args.distro, args.image) else 1
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        print(f"Replay failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
