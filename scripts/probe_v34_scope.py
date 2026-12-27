"""Post-hoc diagnostic only. Run unscoped pytest on the untouched, frozen base slices."""
from __future__ import annotations

import argparse
import re
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.audit_v34 import FROZEN, check, check_inputs
from scripts.run_holdout_v34 import (MANIFESTS_DIR, SUITE_DIR, WSL2DockerSandbox, load_settings,
                                     read, stage_one, write_json_atomic)


def probe(meta, work, distro, image):
    tid = meta["task_id"]
    task, actual, _ = stage_one(MANIFESTS_DIR / (tid + ".json"), work,
                                Path(tempfile.gettempdir()) / "tc34cache")
    check(actual == meta, "Snapshot drift")
    targets = [""]
    if tid == "distro_319":
        targets.append("tests/test_distro.py::TestOSRelease")
    outcomes = []
    for target in targets:
        box = WSL2DockerSandbox(distro=distro, image=image)
        try:
            box.prepare_workspace(task.repo_dir, "scope-" + tid)
            result = box.exec_pytest(target, timeout_sec=50)
            counts = {k: int(v) for v, k in re.findall(
                r"(\d+) (passed|skipped|failed|errors?|xfailed|xpassed)\b", result.stdout.splitlines()[-1]
                if result.stdout else "")}
            outcomes.append(dict(target=target or "all", exit_code=result.exit_code,
                                 timed_out=result.timed_out, counts=counts))
        finally:
            box.cleanup()
    print(tid, outcomes, flush=True)
    return dict(task_id=tid, visible=task.visible_tests, base_only=outcomes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, type=Path)
    args = parser.parse_args()
    check_inputs(SUITE_DIR)
    p = read(SUITE_DIR / "protocol.json")
    cfg = load_settings()
    image = WSL2DockerSandbox(distro=cfg.wsl_distro, image=cfg.docker_image).image_id()
    check(image == p["image_id"], "Image drift")
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(lambda meta: probe(meta, args.work, cfg.wsl_distro, image), p["tasks"]))
    write_json_atomic(args.work / "scope_check.json", {
        "protocol_sha256": FROZEN, "post_hoc": True, "image_id": image, "untouched_base": rows,
    })


if __name__ == "__main__":
    main()
