"""Materialize the MIT-licensed numeric_range regression in a fresh task directory."""

from __future__ import annotations

import hashlib
import json
import urllib.request
from functools import cache
from pathlib import Path

from scripts.verify_upstream import fetch
from tracecode.models import TaskSpec

ROOT = Path(__file__).resolve().parent
CASE = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
REPOSITORY = CASE["repository"]
PULL_REQUEST = CASE["pull_request"]


@cache
def source(version: str, path: str) -> bytes:
    revision = CASE[version]
    try:
        return fetch(REPOSITORY, revision, path)
    except OSError:
        # Public GitHub API quotas can be shared by multiple runners.
        slug = REPOSITORY.removeprefix("https://github.com/")
        url = f"https://raw.githubusercontent.com/{slug}/{revision['commit']}/{path}"
        with urllib.request.urlopen(url, timeout=20) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != revision["sha256"][path]:
            raise ValueError(f"SHA-256 mismatch for {url}")
        return data


def stage(dest: Path) -> TaskSpec:
    dest = dest.resolve()
    if dest.exists() and any(dest.iterdir()):
        raise FileExistsError(f"Expected a new or empty task directory: {dest}")
    task = CASE["task"]
    spec = CASE["tests"]
    old = source("base", spec["source"]).splitlines(keepends=True)
    new = source("fix", spec["source"]).splitlines(keepends=True)
    first, last = spec["added_lines_inclusive"]
    if new[:first - 1] + new[last:] != old:
        raise ValueError("Unexpected upstream test diff")

    # Keep the original class and the two new test bodies verbatim.
    imports = (
        b"from collections.abc import Hashable, Iterable, Iterator, Sequence\n"
        b"from datetime import datetime, timedelta\n"
        b"from decimal import Decimal\nfrom fractions import Fraction\n"
        b"from pickle import dumps, loads\nfrom unittest import TestCase\n"
        b"import more_itertools as mi\n\n\n"
    )
    start, stop = spec["base_lines_inclusive"]
    visible = imports + b"".join(old[start - 1:stop])
    hidden = imports + b"class RegressionTests(TestCase):\n" + b"".join(new[first - 1:last])
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8").encode()
    if hashlib.sha256(license_text).hexdigest() != CASE["base"]["sha256"]["LICENSE"]:
        raise ValueError("Upstream license mismatch")
    files = {"repo/LICENSE": license_text, f"repo/{spec['source']}": visible,
             "hidden_tests/test_regression.py": hidden}
    for path in ("more_itertools/__init__.py", "more_itertools/more.py", "more_itertools/recipes.py"):
        files[f"repo/{path}"] = source("base", path)
    for name, data in files.items():
        out = dest / name
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("xb") as stream:
            stream.write(data)
    (dest / "task.json").write_text(json.dumps(task, indent=2) + "\n", encoding="utf-8")
    return TaskSpec(**task, repo_dir=str(dest / "repo"), hidden_tests_dir=str(dest / "hidden_tests"))
