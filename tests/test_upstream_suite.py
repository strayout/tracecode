from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UPSTREAM_DIR = ROOT / "benchmarks" / "upstream"
NEW_MANIFESTS = ("bottle-1449.json", "boltons-475.json", "packaging-1504.json")


def test_upstream_manifests_pinned_and_complete():
    # Original Codex boltons-513 remains intact alongside the 3 V3.1 manifests
    assert (UPSTREAM_DIR / "boltons-513.json").is_file()
    assert (UPSTREAM_DIR / "evidence" / "runs.json").is_file()

    seen_ids: set[str] = set()
    for name in NEW_MANIFESTS:
        m = json.loads((UPSTREAM_DIR / name).read_text(encoding="utf-8"))
        tid = m["task"]["task_id"]
        assert tid not in seen_ids
        seen_ids.add(tid)
        assert len(m["base"]["commit"]) == 40
        assert len(m["fix"]["commit"]) == 40
        assert m["base"]["sha256"]
        assert set(m["base"]["sha256"]).issubset(set(m["staging_map"]))
        for _p, digest in m["base"]["sha256"].items():
            assert len(digest) == 64
        for _p, digest in m["fix"]["sha256"].items():
            assert len(digest) == 64
        lic_file = UPSTREAM_DIR / m["license_evidence"]
        assert lic_file.is_file(), f"Missing license file {lic_file}"
        assert m["hidden_tests"]["source"] in m["fix"]["sha256"]
        assert m["hidden_tests"]["fix_lines_inclusive"]


def test_upstream_suite_evidence_hashes_when_present():
    ev_path = UPSTREAM_DIR / "evidence" / "suite_runs.json"
    if not ev_path.is_file():
        return
    data = json.loads(ev_path.read_text(encoding="utf-8"))
    assert data["suite_version"] == "v3.1"
    for task in data["tasks"]:
        assert (UPSTREAM_DIR / task["manifest"]).is_file()
        assert len(task["hidden_test_sha256"]) == 64
        for run in task["runs"]:
            assert hashlib.sha256(run["patch_diff"].encode("utf-8")).hexdigest() == run["patch_sha256"]
            finished = run["status"] == "completed" and run["stop_reason"] == "model_finished"
            assert run["completed_normally"] is finished
    if "verified_replay" in data:
        vr = data["verified_replay"]
        assert vr["model_calls"] == 0
        assert vr["verdicts_matched"] == vr["verdicts_checked"]
