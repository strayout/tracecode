"""Generalized SHA-256-pinned verifier and task builder for V3.1 upstream OSS benchmarks.

Preserves Codex's original `scripts/verify_upstream.py` and `benchmarks/upstream/boltons-513.json`
untouched while supporting multi-repo suites using raw.githubusercontent.com with backoff and caching.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tracecode.models import TaskSpec

UPSTREAM_DIR = ROOT / "benchmarks" / "upstream"
DEFAULT_MANIFESTS = ("bottle-1449.json", "boltons-475.json", "packaging-1504.json")


def fetch_pinned_raw(
    repository: str,
    commit: str,
    rel_path: str,
    expected_sha256: str,
    cache_dir: Path,
) -> bytes:
    slug = repository.removeprefix("https://github.com/").strip("/")
    cached = cache_dir / slug.replace("/", "__") / commit[:12] / rel_path
    if cached.is_file():
        data = cached.read_bytes()
        if hashlib.sha256(data).hexdigest() == expected_sha256:
            return data

    url = f"https://raw.githubusercontent.com/{slug}/{commit}/{rel_path}"
    last_err: Exception | None = None
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "tracecode-v31"})
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = resp.read()
            actual = hashlib.sha256(data).hexdigest()
            if actual != expected_sha256:
                raise ValueError(f"SHA-256 mismatch for {url}: got {actual}, expected {expected_sha256}")
            cached.parent.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(data)
            return data
        except Exception as exc:
            last_err = exc
            if attempt == 4:
                break
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Failed fetching {url}: {last_err}")


def build_hidden_test_bytes(manifest: dict[str, Any], fixed_test_bytes: bytes) -> bytes:
    ht = manifest["hidden_tests"]
    lines = fixed_test_bytes.splitlines(keepends=True)
    blocks: list[bytes] = []
    for start, end in ht["fix_lines_inclusive"]:
        blocks.extend(lines[start - 1 : end])
    header = str(ht["header"]).encode("utf-8")
    return header + b"".join(blocks)


def stage_upstream_task(
    manifest_path: Path,
    dest_root: Path,
    *,
    cache_dir: Path | None = None,
) -> tuple[TaskSpec, str]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    cdir = cache_dir or (Path(tempfile.gettempdir()) / "tracecode_upstream_v31")
    task_meta = manifest["task"]
    task_dir = dest_root / task_meta["task_id"]
    repo_dir = task_dir / "repo"
    hidden_dir = task_dir / "hidden_tests"
    repo_dir.mkdir(parents=True, exist_ok=True)
    hidden_dir.mkdir(parents=True, exist_ok=True)

    staging_map: dict[str, str] = manifest["staging_map"]
    for src_path, digest in manifest["base"]["sha256"].items():
        data = fetch_pinned_raw(
            manifest["repository"], manifest["base"]["commit"], src_path, digest, cdir
        )
        dst_rel = staging_map[src_path]
        dst = repo_dir / dst_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)

    ht_src = manifest["hidden_tests"]["source"]
    fixed_test_bytes = fetch_pinned_raw(
        manifest["repository"],
        manifest["fix"]["commit"],
        ht_src,
        manifest["fix"]["sha256"][ht_src],
        cdir,
    )
    hidden_bytes = build_hidden_test_bytes(manifest, fixed_test_bytes)
    hidden_sha = hashlib.sha256(hidden_bytes).hexdigest()
    (hidden_dir / "test_regression.py").write_bytes(hidden_bytes)
    (task_dir / "task.json").write_text(json.dumps(task_meta, indent=2) + "\n", encoding="utf-8")

    spec = TaskSpec(
        **task_meta,
        repo_dir=str(repo_dir),
        hidden_tests_dir=str(hidden_dir),
    )
    return spec, hidden_sha


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.export_dir.exists() and (not args.export_dir.is_dir() or any(args.export_dir.iterdir())):
        parser.error("Use a new or empty --export-dir. Existing files will not be removed.")
    args.export_dir.mkdir(parents=True, exist_ok=True)
    for name in DEFAULT_MANIFESTS:
        spec, hsha = stage_upstream_task(UPSTREAM_DIR / name, args.export_dir)
        print(f"STAGED {spec.task_id} hidden_test_sha256={hsha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
