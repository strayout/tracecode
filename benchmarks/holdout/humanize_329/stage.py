"""Stage the parent of humanize PR 329 with only the new parameter rows held out."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
from functools import lru_cache
from pathlib import Path
from urllib.request import urlopen

from tracecode.models import TaskSpec

_MANIFEST = json.loads(Path(__file__).with_name("manifest.json").read_text(encoding="utf-8"))
REPOSITORY = _MANIFEST["repository"]
PULL_REQUEST = _MANIFEST["pull_request"]


@lru_cache(maxsize=2)
def _archive(commit: str) -> bytes:
    with urlopen(f"https://codeload.github.com/python-humanize/humanize/tar.gz/{commit}", timeout=30) as response:
        return response.read()


def _read(revision: str, path: str) -> bytes:
    source = _MANIFEST[revision]
    commit = source["commit"]
    digest = source["sha256"][path]
    with tarfile.open(fileobj=io.BytesIO(_archive(commit)), mode="r:gz") as archive:
        member = archive.getmember(f"humanize-{commit}/{path}")
        if not member.isfile():
            raise ValueError(f"Expected a regular file for {path}")
        data = archive.extractfile(member).read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Unexpected content for {commit}/{path}")
    return data


def stage(dest: Path) -> TaskSpec:
    repo = (dest / "repo").resolve()
    hidden = (dest / "hidden_tests").resolve()
    files = {path: _read("base", path) for path in _MANIFEST["base"]["sha256"]}
    tests = _MANIFEST["tests"]
    original = files[tests["source"]].splitlines(keepends=True)
    updated = _read("fix", tests["source"]).splitlines(keepends=True)
    first, last = tests["visible_lines_inclusive"]
    added, end = tests["added_lines_inclusive"]
    if updated[:added - 1] + updated[end:] != original or added != last + 1:
        raise ValueError("The regression cases are not a pure insertion into the visible test.")

    repo.mkdir(parents=True)
    hidden.mkdir(parents=True)
    for path, data in files.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    # Normally created by the upstream package build. Neither fixture needs a package installation.
    (repo / "src/humanize/_version.py").write_bytes(b'__version__ = "0+holdout"\n')
    (repo / "pytest.ini").write_bytes(b"[pytest]\npythonpath = src\n")
    (hidden / "test_size_rollover.py").write_bytes(b"".join(updated[:first - 1] + updated[last:]))
    return TaskSpec(**_MANIFEST["task"], repo_dir=str(repo), hidden_tests_dir=str(hidden))
