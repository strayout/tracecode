"""Reconstruct parse #223 from pinned MIT-licensed sources."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from scripts.verify_upstream_suite import fetch_pinned_raw
from tracecode.models import TaskSpec

ROOT = Path(__file__).resolve().parent
CASE = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
REPOSITORY = CASE["repository"]
PULL_REQUEST = CASE["pull_request"]


def source(version: str, path: str) -> bytes:
    ref = CASE[version]
    return fetch_pinned_raw(REPOSITORY, ref["commit"], path, ref["sha256"][path],
                            Path(tempfile.gettempdir()) / "tracecode_holdout")


def stage(dest: Path) -> TaskSpec:
    repo, hidden = dest / "repo", dest / "hidden_tests"
    if dest.exists() and any(dest.iterdir()):
        raise FileExistsError(dest)
    for name in CASE["base"]["sha256"]:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(source("base", name))
    old = (repo / "tests/test_bugs.py").read_bytes()
    new = source("fix", "tests/test_bugs.py")
    if not new.startswith(old) or not new[len(old):].strip().startswith(b"def test_microsecond_precision"):
        raise ValueError("Unexpected regression test diff")
    hidden.mkdir()
    (hidden / "test_precision.py").write_bytes(b"import parse\n" + new[len(old):])
    (dest / "task.json").write_text(json.dumps(CASE["task"], indent=2), encoding="utf-8")
    return TaskSpec(**CASE["task"], repo_dir=str(repo), hidden_tests_dir=str(hidden))
