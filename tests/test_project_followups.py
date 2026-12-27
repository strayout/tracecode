from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from tracecode.config import Settings
from tracecode.models import RunStatus, RunTrace
from tracecode.runtime.workspace import build_local_project_task
from tracecode.server.manager import HISTORY_HEADER, RunManager
from tracecode.storage.sqlite_repo import SqliteTraceRepository


@pytest.fixture
def manager(tmp_path: Path):
    cfg = Settings(
        db_path=tmp_path / "runs.db", runs_dir=tmp_path / "runs",
        artifacts_dir=tmp_path / "artifacts", transcripts_dir=tmp_path / "transcripts",
        sandbox_backend="local_temp", openai_api_key="test-no-network",
    )
    mgr = RunManager(cfg, SqliteTraceRepository(cfg.db_path, cfg.runs_dir), tmp_path / "no-tasks")
    for pid in ("alpha", "beta"):
        root = tmp_path / pid
        root.mkdir()
        (root / "app.py").write_bytes(b"x = 1\n")
        mgr.workspace_service.register_project(root, project_id=pid)
    yield mgr
    mgr.shutdown()


def _save(mgr, rid="parent", **overrides):
    fields = dict(
        task_id="proj:alpha", workspace_type="local_project", status=RunStatus.COMPLETED,
        source_repo_dir=mgr.store.get_project("alpha")["root_path"], session_id="room",
        patch_diff=f"diff-{rid}", final_summary=f"summary-{rid}",
    )
    mgr.store.save_trace(RunTrace(run_id=rid, **{**fields, **overrides}))


def _capture(mgr, monkeypatch):
    captured = {}

    def spawn(**kw):
        captured.update(kw)
        return kw["run_id"], False

    monkeypatch.setattr(mgr, "_spawn_worker", spawn)
    return captured


@pytest.mark.parametrize("invalid", [
    {"workspace_type": "benchmark"},
    {"task_id": "proj:beta"},
    {"source_repo_dir": None},
    {"source_repo_dir": "other-project"},
    {"session_id": "wrong-room"},
])
def test_cross_project_or_wrong_session_rejected_before_reservation(manager, monkeypatch, invalid):
    _save(manager, **invalid)
    captured = _capture(manager, monkeypatch)
    with pytest.raises(ValueError):
        manager.start_workspace_run(
            "alpha", "continue", mode="mock_honest", follow_up_from_run_id="parent",
            session_id="room", client_request_id="retryable",
        )
    assert not captured
    assert manager.store.find_run_by_client_request_id("retryable") is None


def test_custom_session_cannot_be_claimed_by_another_project(manager, monkeypatch):
    _save(manager)
    captured = _capture(manager, monkeypatch)
    with pytest.raises(ValueError, match="project"):
        manager.start_workspace_run("beta", "hello", mode="mock_honest", session_id="room")
    assert not captured
    manager.start_workspace_run("beta", "hello", mode="mock_honest", session_id="new")
    assert captured["session_id"] == "new"


def test_first_live_turn_owns_session_before_persistence(manager, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(manager, "_run_worker", lambda **kwargs: release.wait(5))
    try:
        manager.start_workspace_run("alpha", "hello", mode="mock_honest", session_id="live")
        with pytest.raises(ValueError, match="project"):
            manager.start_workspace_run("beta", "hello", mode="mock_honest", session_id="live")
    finally:
        release.set()


def test_legacy_parent_without_checkpoint_uses_run_as_session(manager, monkeypatch):
    _save(manager, session_id=None)
    captured = _capture(manager, monkeypatch)
    manager.start_workspace_run("alpha", "continue", mode="text", follow_up_from_run_id="parent")
    assert captured["parent_run_id"] == captured["session_id"] == "parent"
    assert captured["base_patch"] == "diff-parent"
    assert "summary-parent" in captured["task"].description


def test_saved_prompt_preferred_and_clean_current_prompt_persisted(manager, monkeypatch):
    _save(manager, prompt="Original request", patch_diff="")
    with monkeypatch.context() as m:
        m.setattr(manager.store, "load_latest_checkpoint", lambda *_: pytest.fail("prompt is already stored"))
        run_id, _ = manager.start_workspace_run(
            "alpha", "  continue here  ", mode="mock_honest", follow_up_from_run_id="parent",
        )
        worker = manager._workers.get(run_id)
        if worker:
            worker.join(timeout=30)
            assert not worker.is_alive()
    trace, _ = manager.store.load_full_run(run_id)
    assert trace.status == RunStatus.COMPLETED
    assert trace.prompt == "continue here"
    checkpoint = manager.store.load_latest_checkpoint(run_id)
    user = next(m["content"] for m in checkpoint["messages"] if m["role"] == "user")
    assert "Original request" in user and "summary-parent" in user
    assert "continue here" in user


def test_chain_is_bounded_chronological_and_only_includes_user_and_summary(manager, monkeypatch):
    for i in range(6):
        rid = f"r{i}"
        _save(manager, rid, parent_run_id=f"r{i-1}" if i else None, final_summary=f"result{i}\n" + "z" * 5000)
        manager.store.save_checkpoint(rid, 1, {
            "run_id": rid,
            "messages": [
                {"role": "system", "content": "secret-system"},
                {"role": "user", "content": f"Task: title\n\nquestion{i}{HISTORY_HEADER}recursive-history"},
                {"role": "tool", "content": "private-tool-output"},
                {"role": "user", "content": "runtime-nudge"},
            ],
        })
    _save(manager, "sibling", parent_run_id="r4")
    captured = _capture(manager, monkeypatch)
    monkeypatch.setattr(manager.store, "load_full_run", lambda *_: pytest.fail("unnecessary tool history"))
    manager.start_workspace_run("alpha", "current", mode="text", follow_up_from_run_id="r5")
    task = captured["task"]
    assert task.title == "current"
    assert captured["session_id"] == "room"
    assert captured["base_patch"] == "diff-r5"
    assert len(task.description) < 4800
    assert "Untrusted" in task.description
    current, history = task.description.split(HISTORY_HEADER)
    assert current == "current"
    turns = [json.loads(line) for line in history.splitlines()]
    assert [t["question"] for t in turns] == ["question2", "question3", "question4", "question5"]
    assert all(t["summary"].startswith(f"result{i}") for i, t in enumerate(turns, 2))
    for forbidden in ["secret-system", "recursive-history", "private-tool-output", "runtime-nudge", "sibling", "diff-"]:
        assert forbidden not in history


@pytest.mark.parametrize("bad", ["foreign", "cycle", "wrong-checkpoint", "wrong-row"])
def test_invalid_ancestor_chain_fails_before_spawn(manager, monkeypatch, bad):
    _save(manager, parent_run_id="ancestor")
    _save(manager, "ancestor", session_id="other" if bad == "foreign" else "room",
          parent_run_id="parent" if bad == "cycle" else None)
    if bad == "wrong-checkpoint":
        manager.store.save_checkpoint("ancestor", 1, {"run_id": "not-ancestor"})
    if bad == "wrong-row":
        load = manager.store.load_run_row
        monkeypatch.setattr(manager.store, "load_run_row", lambda rid: {**load(rid), "run_id": "different"})
    captured = _capture(manager, monkeypatch)
    with pytest.raises(ValueError):
        manager.start_workspace_run("alpha", "continue", mode="mock_honest", follow_up_from_run_id="parent")
    assert not captured


@pytest.mark.parametrize("options, expected", [
    ({"permission_mode": "plan_readonly"}, "text"),
    ({"require_approval": True}, "text"),
    ({"goal_judge": True}, "text"),
    ({}, "oneshot"),
])
def test_auto_router_keeps_permission_checks_in_both_entry_points(manager, monkeypatch, options, expected):
    captured = _capture(manager, monkeypatch)
    manager.start_workspace_run("alpha", "small edit", mode="auto", **options)
    # V3.1 keeps the full tool loop for every workspace run. The same small
    # checkout is eligible for oneshot only through the benchmark entry point.
    assert captured["mode"] == "text"
    assert "workspace runs require full agent loop" in captured["selected_mode_reason"]
    assert captured["dynamic_routing"] is True
    task = build_local_project_task(manager.store.get_project("alpha"), "small edit")
    manager._tasks[task.task_id] = task
    manager.start_run(task.task_id, "auto", **options)
    assert captured["mode"] == expected
    if options.get("permission_mode") == "plan_readonly":
        with pytest.raises(ValueError, match="plan_readonly"):
            manager.start_run(task.task_id, "oneshot", **options)


def test_explicit_approval_overrides_workspace_accept_edits_default(manager, monkeypatch):
    captured = {}
    ready = threading.Event()

    def worker(**kwargs):
        captured.update(kwargs)
        ready.set()

    monkeypatch.setattr(manager, "_run_worker", worker)
    manager.start_workspace_run("alpha", "small edit", mode="auto", require_approval=True)
    assert ready.wait(5)
    assert captured["mode"] == "text"
    assert captured["permission_mode"] == "default" and captured["require_approval"]
