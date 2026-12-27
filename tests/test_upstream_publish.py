"""Offline fail-closed checks for the live upstream runner and zero-model replay."""
import json
import sys
from types import SimpleNamespace

import pytest

from scripts import run_upstream_eval as runner
from scripts.replay_upstream_suite import SUITE_EVIDENCE, validate_matrix
from tracecode.config import Settings


@pytest.fixture
def evidence():
    return json.loads(SUITE_EVIDENCE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("corruption", ["empty", "missing", "duplicate", "patch", "base", "mode", "manifest"])
def test_replay_rejects_inconsistent_matrix(evidence, corruption):
    assert validate_matrix(evidence) == 9
    task = evidence["tasks"][0]
    if corruption == "empty":
        evidence["tasks"] = []
    elif corruption == "missing":
        task["runs"].pop()
    elif corruption == "duplicate":
        task["runs"].append(task["runs"][0])
    elif corruption == "patch":
        task["runs"][0]["patch_diff"] += "changed"
    elif corruption == "base":
        task["base_commit"] = "0" * 40
    elif corruption == "manifest":
        task["manifest"] = "../unrelated"
    elif corruption == "mode":
        evidence["modes"] = ["text", "ast"]
    with pytest.raises(ValueError):
        validate_matrix(evidence)


@pytest.mark.parametrize("change", ["mode", "config_fingerprint", "patch_diff", "usage"])
def test_reject_stale_cache(tmp_path, evidence, change):
    record = evidence["tasks"][0]["runs"][0]
    path = tmp_path / "cache.json"
    mode, fp = record["mode"], record["config_fingerprint"]
    runner.write_record(path, record)
    assert runner.load_cached_run(path, mode, fp) == record
    if change == "usage":
        record["usage"]["total_tokens"] += 1
    else:
        record[change] += "changed"
    runner.write_record(path, record)
    with pytest.raises(ValueError):
        runner.load_cached_run(path, mode, fp)


@pytest.mark.parametrize("case,code", [("budget", 2), ("empty", 1), ("mismatch", 1), ("pass", 0)])
def test_only_publish_complete_reproduced_suite(tmp_path, monkeypatch, evidence, case, code):
    output = tmp_path / "result.json"
    output.write_bytes(b"previous")
    monkeypatch.setattr(sys, "argv", ["run", "--cache-dir", str(tmp_path), "--output", str(output),
                                     "--modes", "text", "--max-usd", "0"])
    monkeypatch.setattr(runner, "load_settings", lambda: Settings(openai_api_key="offline"))
    monkeypatch.setattr(runner, "OpenAIRelayClient", lambda **kwargs: None)
    monkeypatch.setattr(runner.WSL2DockerSandbox, "image_id", lambda self: "test-image")
    monkeypatch.setattr(runner, "compute_config_fingerprint", lambda *args, **kwargs: "test-fp")
    monkeypatch.setattr(runner, "stage_upstream_task", lambda path, root: (SimpleNamespace(task_id=path.stem), "sha"))
    if case != "budget":
        for task in evidence["tasks"]:
            run = next(r for r in task["runs"] if r["mode"] == "text")
            run["config_fingerprint"] = "test-fp"
            runner.write_record(tmp_path / f"{task['task_id']}__text.json", run)

    def replay(path, *, distro, image):
        assert image == "test-image"
        assert output.read_bytes() == b"previous"
        assert validate_matrix(json.loads(path.read_text(encoding="utf-8"))) == 3
        return dict(verdicts_matched={"empty": 0, "mismatch": 2, "pass": 3}[case],
                    verdicts_checked=0 if case == "empty" else 3)

    monkeypatch.setattr(runner, "replay_evidence", replay)
    assert runner.main() == code
    if code:
        assert output.read_bytes() == b"previous"
    else:
        data = json.loads(output.read_text(encoding="utf-8"))
        assert data["session_spent_usd"] == 0 and data["matrix_total_cost_cny"] > 0
        assert data["verified_replay"]["verdicts_matched"] == 3


def test_export_does_not_remove_existing_project(tmp_path, monkeypatch):
    from scripts import verify_upstream_suite

    note = tmp_path / "note.txt"
    note.write_text("keep", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["verify", "--export-dir", str(tmp_path)])
    monkeypatch.setattr(verify_upstream_suite, "stage_upstream_task", lambda *a: pytest.fail("unexpected download"))
    with pytest.raises(SystemExit) as exc:
        verify_upstream_suite.main()
    assert exc.value.code == 2
    assert note.read_text(encoding="utf-8") == "keep"
