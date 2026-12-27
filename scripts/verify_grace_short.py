"""Post-hoc validation of the deployed summary instruction on all four decision prefixes."""
from __future__ import annotations

import argparse
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.audit_grace_ab import FROZEN, OUT
from scripts.run_grace_ab import (
    MODEL, WSL2DockerSandbox, canonical_digest, discover_manifest_paths, load_settings,
    plan, prefix_for, profile_controls, read, require, resolve_profiles, run_one,
    runtime_hash, selected, stage_one, write_json_atomic,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    args = parser.parse_args()
    work = args.work
    require(not (work / "evidence.json").exists(), "Completed run")
    cfg = load_settings()
    base = read(OUT / "protocol.json")
    protocol = plan(args.source)
    require(canonical_digest(base) == FROZEN and protocol == {
        **base, "frozen_at": protocol["frozen_at"], "runtime": runtime_hash(),
    }, "Inputs changed beyond the runtime")
    protocol.update(parent_trial=FROZEN, cohorts=["prefix"], enabled=True, factor="summary_instruction")
    path = work / "protocol.json"
    if path.exists():
        previous = read(path)
        require(previous == {**protocol, "frozen_at": previous["frozen_at"]}, "Resume drift")
        protocol = previous
    else:
        write_json_atomic(path, protocol)
    print("Frozen follow-up", canonical_digest(protocol), flush=True)
    image = WSL2DockerSandbox(distro=cfg.wsl_distro, image=cfg.docker_image).image_id()
    profiles = resolve_profiles([MODEL], cfg)
    require(image == base["image_id"] and profile_controls(profiles)[MODEL] == base["provider"], "Environment drift")
    parent, rows = selected()
    wanted = [r["task_id"] for r in rows]
    staged = [stage_one(mp, work, Path(tempfile.gettempdir()) / "tc34cache") for mp in discover_manifest_paths(wanted)]
    require([m for _, m, _ in staged] == [m for m in parent["tasks"] if m["task_id"] in wanted], "Fixture drift")

    def factory():
        return WSL2DockerSandbox(distro=cfg.wsl_distro, image=image, default_timeout_sec=35)

    def verify(item):
        spec, row, (task, _, _) = item
        require(spec["task_id"] == row["task_id"] == task.task_id, "Mismatched task")
        return run_one(work, protocol, "prefix", spec, True, task, factory,
                       profiles[MODEL], prefix_for(row, args.source))

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(verify, zip(protocol["tasks"], rows, staged, strict=True)))
    write_json_atomic(work / "evidence.json", dict(protocol=protocol, runs=results))


if __name__ == "__main__":
    main()
