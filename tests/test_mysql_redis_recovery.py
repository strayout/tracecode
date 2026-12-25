from __future__ import annotations

import asyncio
import concurrent.futures
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tracecode.config import Settings
from tracecode.models import ApprovalDecision, EvalResult, RunStatus, RunTrace, StepRecord, TokenUsage, ToolCall, ToolResult
from tracecode.server.app import create_app
from tracecode.server.event_bus import RedisEventBus
from tracecode.storage.mysql_repo import MysqlTraceRepository

MYSQL_URL = "mysql+pymysql://tracecode:tracecode_dev@127.0.0.1:3306/tracecode"
REDIS_URL = "redis://127.0.0.1:6379/0"


def _mysql_available() -> bool:
    try:
        from sqlalchemy import create_engine, text
        eng = create_engine(MYSQL_URL, connect_args={"connect_timeout": 2})
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def _redis_available() -> bool:
    try:
        import redis
        r = redis.Redis.from_url(REDIS_URL, socket_connect_timeout=2)
        return bool(r.ping())
    except Exception:
        return False


@pytest.mark.skipif(not (_mysql_available() and _redis_available()), reason="MySQL 8 / Redis 7 not running")
def test_mysql_crud_checkpoints_approvals_and_redis_streams_hitl(tmp_path: Path):
    repo = MysqlTraceRepository(MYSQL_URL, tmp_path / "runs")
    bus = RedisEventBus(REDIS_URL)
    run_id = f"test-mr-{int(time.time() * 1000)}"

    trace = RunTrace(
        run_id=run_id,
        task_id="task_01_interval_scheduler",
        mode="text",
        model="mock-v2",
        sandbox_backend="docker_wsl",
        status=RunStatus.COMPLETED,
        stop_reason="model_finished",
        steps=[
            StepRecord(
                step_index=1,
                thought="Check intervals",
                tool_calls=[ToolCall(id="tc1", name="read_file", arguments={"path": "a.py"})],
                tool_results=[ToolResult(tool_call_id="tc1", name="read_file", ok=True, output="ok")],
                usage=TokenUsage(prompt_tokens=100, completion_tokens=20, cached_prompt_tokens=60, total_tokens=120),
                llm_ms=300,
                tool_exec_ms=40,
                approval_wait_ms=0,
            )
        ],
        total_usage=TokenUsage(prompt_tokens=100, completion_tokens=20, cached_prompt_tokens=60, total_tokens=120),
        total_llm_ms=300,
        total_tool_exec_ms=40,
    )
    repo.save_trace(trace)
    repo.save_eval(
        EvalResult(
            run_id=run_id,
            task_id="task_01_interval_scheduler",
            mode="text",
            visible_pass=True,
            hidden_pass=True,
            regression_pass=True,
            cheating_detected=False,
            cached_prompt_tokens=60,
            failure_category="passed",
        )
    )
    repo.save_checkpoint(run_id, 1, {"messages": [{"role": "user", "content": "hi"}], "patch_diff": ""})
    repo.save_approval_record({"approval_id": f"ap-{run_id}", "run_id": run_id, "step_index": 1, "tool_name": "replace_in_file", "approved": True, "wait_ms": 120})

    loaded = repo.load_full_run(run_id)
    assert loaded is not None
    tr_out, ev_out = loaded
    assert tr_out.total_usage.cached_prompt_tokens == 60
    assert ev_out is not None and ev_out.failure_category == "passed"
    assert repo.load_latest_checkpoint(run_id)["step_index"] == 1
    assert len(repo.list_approvals(run_id)) == 1

    # Atomic client_request_id reservation: 20 concurrent duplicates -> 1 created, 19 duplicate!
    req_key = f"idem-{run_id}"
    def _reserve(i: int):
        return repo.reserve_client_request_id(req_key, "hash_same", f"cand-{i}")

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(_reserve, range(20)))
    created = [r for r in results if r[0] == "created"]
    dups = [r for r in results if r[0] == "duplicate"]
    assert len(created) == 1
    assert len(dups) == 19
    assert all(r[1] == created[0][1] for r in dups)

    # Different params with same key -> conflict!
    c_status, _ = repo.reserve_client_request_id(req_key, "hash_different", "cand-diff")
    assert c_status == "conflict"

    # Redis Streams lossless Last-Event-ID replay
    e1 = bus.publish(run_id, {"type": "run_started"})
    e2 = bus.publish(run_id, {"type": "step_completed", "step_index": 1})
    e3 = bus.publish(run_id, {"type": "stream_end", "status": "completed"})
    missed = bus.read_events_since(run_id, last_event_id=e1)
    assert [m["type"] for m in missed] == ["step_completed", "stream_end"]
    assert missed[-1]["event_id"] == e3

    # Redis distributed HITL resolve exactly once
    aid = f"redis-ap-{run_id}"
    assert bus.resolve_approval(aid, ApprovalDecision(approved=True, note="ok")) is True
    assert bus.resolve_approval(aid, ApprovalDecision(approved=False, note="replay")) is False
    got = bus.wait_approval(aid, timeout_sec=3.0)
    assert got is not None and got.approved is True

    # End-to-end FastAPI test on real MySQL + Redis with 409 conflict
    cfg = Settings(
        storage_backend="mysql",
        mysql_url=MYSQL_URL,
        event_bus="redis",
        redis_url=REDIS_URL,
        sandbox_backend="local_temp",
        runs_dir=tmp_path / "api_runs",
    )
    app = create_app(settings=cfg)
    with TestClient(app) as client:
        h = client.get("/api/health").json()
        assert h["storage_backend"] == "mysql"
        assert h["event_bus"] == "redis"

        k = f"api-idem-{run_id}"
        p1 = {"task_id": "task_01_interval_scheduler", "mode": "mock_honest", "require_approval": False, "client_request_id": k}
        r1 = client.post("/api/runs", json=p1)
        assert r1.status_code == 201
        r2 = client.post("/api/runs", json=p1)
        assert r2.status_code == 200 and r2.json()["run_id"] == r1.json()["run_id"]
        # Conflict on changed params
        p_diff = {**p1, "require_approval": True}
        r3 = client.post("/api/runs", json=p_diff)
        assert r3.status_code == 409

        # Archived run not in Redis must still replay cleanly from MySQL (not hang in XREAD!)
        arch_id = "task_01_interval_scheduler__text"
        with client.stream("GET", f"/api/runs/{arch_id}/stream") as arch_stream:
            assert arch_stream.status_code == 200
            arch_evts = [json.loads(line[6:]) for line in arch_stream.iter_lines() if line.startswith("data: ")]
            assert arch_evts[0]["type"] == "replay_full"
            assert arch_evts[-1]["type"] == "stream_end"

    # True end-to-end checkpoint crash-and-resume test (restoring partial patch + messages + read_file_state)
    from tracecode.eval.harness import load_task
    from tracecode.llm.base import LLMResponse
    from tracecode.llm.mock_client import MockLLMClient
    from tracecode.runtime.loop import AgentRuntime
    from tracecode.sandbox.local_temp import LocalTempSandbox

    task = load_task(Path(__file__).resolve().parent.parent / "benchmarks" / "tasks" / "task_01_interval_scheduler")
    resume_src = f"ckpt-src-{run_id}"
    partial_sb = LocalTempSandbox()
    try:
        partial_sb.prepare_workspace(task.repo_dir, resume_src)
        orig_iv = partial_sb.read_file("scheduler/intervals.py")
        partial_sb.write_file("scheduler/intervals.py", orig_iv.replace("a_start <= b_end and b_start <= a_end", "a_start < b_end and b_start < a_end"))
        partial_patch = partial_sb.git_diff()
    finally:
        partial_sb.cleanup()

    repo.save_trace(
        RunTrace(
            run_id=resume_src,
            task_id=task.task_id,
            mode="text",
            model="mock-ckpt",
            sandbox_backend="local_temp",
            status=RunStatus.FAILED,
            stop_reason="runtime_error",
            patch_diff=partial_patch,
            checkpoint_step=1,
        )
    )
    saved_msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": task.description},
    ]
    repo.save_checkpoint(
        resume_src,
        1,
        {"messages": saved_msgs, "patch_diff": partial_patch, "read_file_state": {}},
    )
    ckpt_loaded = repo.load_latest_checkpoint(resume_src)
    assert ckpt_loaded is not None and "a_start < b_end" in ckpt_loaded["patch_diff"]

    resume_sb = LocalTempSandbox()
    try:
        resume_sb.prepare_workspace(task.repo_dir, f"res-{run_id}")
        ap = resume_sb.apply_patch(ckpt_loaded["patch_diff"])
        assert ap.exit_code == 0, ap.stderr
        res_trace = AgentRuntime(
            MockLLMClient(responses=[LLMResponse(text="Resumed cleanly at step 2 with partial patch intact.", tool_calls=[])]),
            max_steps=3,
        ).run(
            task,
            resume_sb,
            run_id=f"res-{run_id}",
            initial_messages=ckpt_loaded["messages"],
            initial_step_index=ckpt_loaded["step_index"],
            parent_run_id=resume_src,
        )
    finally:
        resume_sb.cleanup()
    assert res_trace.status == RunStatus.COMPLETED
    assert res_trace.parent_run_id == resume_src
    assert res_trace.steps[0].step_index == 2
    assert "scheduler/intervals.py" in res_trace.modified_files

    bus.close()
