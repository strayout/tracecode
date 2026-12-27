"""Post-hoc API compatibility check. Does not alter the frozen holdout verdicts."""
from __future__ import annotations

import argparse
import hashlib
import json
import runpy
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.run_holdout import CASES, WSL2DockerSandbox, load_settings, read, score, tree_hash, write_record

CASES_TO_CHECK = [
    [3000, "%.2f"],
    [3000, "~%.2f"],
    [-3000, "%+.1f!"],
    [999999, "%.1f"],
    [999999, "~%.1f"],
]


def probe(box, root, name, *, patch="", fixed=None):
    try:
        box.prepare_workspace(root, "probe-" + name)
        if patch:
            applied = box.apply_patch(patch)
            if applied.exit_code or applied.timed_out:
                raise RuntimeError(f"Could not apply {name} patch")
        if fixed is not None:
            box.write_file("src/humanize/filesize.py", fixed.decode("utf-8"))
        code = f"""
import json, sys
sys.path.insert(0, 'src')
from humanize import naturalsize
observations = []
for value, fmt in {CASES_TO_CHECK!r}:
    try:
        observations.append({{'value': naturalsize(value, format=fmt)}})
    except Exception as exc:
        observations.append({{'error': type(exc).__name__}})
print(json.dumps(observations))
"""
        box.write_file("probe_api.py", code)
        result = box.exec_cmd("python probe_api.py", timeout_sec=30)
        if result.exit_code or result.timed_out:
            raise RuntimeError(f"Could not evaluate {name}")
        values = json.loads(result.stdout)
        if len(values) != len(CASES_TO_CHECK):
            raise ValueError("Incomplete probe")
        return values
    finally:
        box.cleanup()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    archive = read(CASES / "evidence.json")
    score(archive)
    image = archive["protocol"]["image_id"]
    case = next(t for t in archive["protocol"]["tasks"] if t["task_id"] == "humanize_329")
    rows = [r for r in archive["runs"] if r["task_id"] == case["task_id"]]
    module = runpy.run_path(str(CASES / case["task_id"] / "stage.py"))
    cfg = load_settings()

    def sandbox():
        return WSL2DockerSandbox(distro=cfg.wsl_distro, image=image)

    with tempfile.TemporaryDirectory() as td:
        root = Path(module["stage"](Path(td)).repo_dir)
        if tree_hash(root) != case["snapshot_sha256"] or sandbox().image_id() != image:
            raise ValueError("Holdout source or image mismatch")
        gold = module["_read"]("fix", "src/humanize/filesize.py")
        results = {"base": probe(sandbox(), root, "base"),
                   "upstream": probe(sandbox(), root, "upstream", fixed=gold)}
        for r in rows:
            results[r["mode"]] = probe(sandbox(), root, r["mode"], patch=r["patch_diff"])
    report = dict(post_hoc=True, protocol_sha256=archive["protocol_sha256"], image_id=image,
                  task_id=case["task_id"], cases=CASES_TO_CHECK, outputs=results,
                  fixed_sha256=hashlib.sha256(gold).hexdigest(),
                  patches={r["mode"]: r["patch_sha256"] for r in rows})
    if args.output:
        write_record(args.output, report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
