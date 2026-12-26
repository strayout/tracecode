"""Replay boltons #513 using reviewed, SHA-256-pinned files and stdlib unittest.

python scripts/verify_upstream.py [--tasks-dir NEW_DIRECTORY]

Only the upstream ioutils module and its tests are needed. This runs the pinned
code locally, never candidate patches. Use the Docker benchmark for agent runs.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

MANIFEST = Path(__file__).resolve().parents[1] / "benchmarks/upstream/boltons-513.json"
SOURCE = "boltons/ioutils.py"


def fetch(repository: str, revision: dict, path: str) -> bytes:
    slug = repository.removeprefix("https://github.com/")
    url = f"https://api.github.com/repos/{slug}/contents/{path}?ref={revision['commit']}"
    with urllib.request.urlopen(url, timeout=20) as response:
        content = base64.b64decode(json.load(response)["content"])
    if hashlib.sha256(content).hexdigest() != revision["sha256"][path]:
        raise ValueError(f"SHA-256 mismatch for {url}")
    return content


def regression_suite(base: bytes, fixed: bytes, ranges: list[list[int]]) -> bytes:
    """The six new methods are self-contained. Keep their bodies byte-for-byte."""
    lines = fixed.splitlines(keepends=True)
    additions = [lines[start - 1:end] for start, end in ranges]
    for start, end in reversed(ranges):
        del lines[start - 1:end]
    if b"".join(lines) != base:
        raise ValueError("Regression ranges do not match the complete upstream test diff")
    header = b"import io\nimport os\nimport unittest\nfrom boltons import ioutils\n\nclass TestRegression(unittest.TestCase):\n"
    return header + b"".join(line for block in additions for line in block)


def run_suite(repo: Path, suite: Path, count: int, failures: list[str]) -> None:
    # Isolate imports from site packages and PYTHONPATH, including installed boltons.
    entry = "import sys,unittest; sys.path.insert(0,'.'); unittest.main(module=None)"
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", entry,
         "discover", "-s", str(suite)],
        cwd=repo, capture_output=True, encoding="utf-8", timeout=30,
    )
    output = proc.stderr + proc.stdout
    # unittest reports subtests separately. Count distinct failing methods.
    failed = set(re.findall(r"^(?:FAIL|ERROR): (\S+)", output, re.MULTILINE))
    if (
        proc.returncode != int(bool(failures))
        or not re.search(rf"^Ran {count} tests? in ", output, re.MULTILINE)
        or failed != set(failures)
        or re.search(r"\b(?:skipped|unexpected successes|expected failures)=", output)
    ):
        raise RuntimeError(f"Unexpected {repo.name}/{suite.name} result\n{output}")
    print(f"{repo.name}/{suite.name}: {count - len(failed)}/{count} passed"
          + (f" ({len(failed)} expected failures)" if failed else ""))


def verify(case: dict, work: Path, tasks_dir: Path | None = None) -> None:
    task = work / case["task"]["task_id"]
    repo = task / "repo"
    hidden = task / "hidden_tests"
    hidden.mkdir(parents=True)
    for path in ("LICENSE", "boltons/__init__.py", SOURCE, "tests/test_ioutils.py"):
        dest = repo / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(fetch(case["repository"], case["base"], path))

    tests = case["hidden_tests"]
    fixed_tests = fetch(case["repository"], case["fix"], tests["source"])
    regressions = regression_suite(
        (repo / tests["source"]).read_bytes(), fixed_tests, tests["fix_lines_inclusive"]
    )
    (hidden / "test_regression.py").write_bytes(regressions)
    fixed = shutil.copytree(repo, work / "fix")
    (fixed / SOURCE).write_bytes(fetch(case["repository"], case["fix"], SOURCE))

    expected = tests["expected_failures_on_base"]
    for root in (repo, fixed):
        run_suite(root, root / "tests", case["visible_test_count"], [])
        run_suite(root, hidden, len(expected), expected if root == repo else [])

    if tasks_dir is not None:
        (task / "task.json").write_text(json.dumps(case["task"], indent=2) + "\n", encoding="utf-8")
        tasks_dir.mkdir(parents=True, exist_ok=False)
        shutil.copytree(task, tasks_dir / task.name)
        print(f"Exported {task.name} to {tasks_dir}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks-dir", type=Path, help="Export a verified suite to a new directory")
    args = parser.parse_args()
    if args.tasks_dir and args.tasks_dir.exists():
        parser.error("--tasks-dir must point to a new directory")
    try:
        case = json.loads(MANIFEST.read_text(encoding="utf-8"))
        print(f"{case['pull_request']}  {case['base']['commit']} -> {case['fix']['commit']}")
        with tempfile.TemporaryDirectory(prefix="tracecode-upstream-") as tmp:
            verify(case, Path(tmp), args.tasks_dir)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
