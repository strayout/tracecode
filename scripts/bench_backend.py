"""Reproducible end-to-end backend stress benchmark against real MySQL 8 + Redis 7."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tracecode.config import Settings
from tracecode.eval.harness import load_task
from tracecode.llm.base import LLMResponse
from tracecode.llm.mock_client import MockLLMClient
from tracecode.models import (
    RunStatus,
    RunTrace,
    StepRecord,
    TokenUsage,
    ToolCall,
    ToolResult,
    utc_now_iso,
)
from tracecode.runtime.loop import AgentRuntime
from tracecode.sandbox.local_temp import LocalTempSandbox
from tracecode.server.app import create_app
from tracecode.server.event_bus import RedisEventBus
from tracecode.storage.mysql_repo import MysqlTraceRepository

ROOT = Path(__file__).resolve().parent.parent
OUT_FILE = ROOT / "benchmarks" / "results" / "backend_stress.json"
MYSQL_URL = "mysql+pymysql://tracecode:tracecode_dev@127.0.0.1:3306/tracecode"
REDIS_URL = "redis://127.0.0.1:6379/0"


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return round(s[idx], 2)


def _run_redis_xread_reconnect(bus: RedisEventBus, stream_rid: str) -> dict:
    """Real Redis Streams SSE disconnect/reconnect via subscribe() (XRANGE + live XREAD)."""
    pub_lat_ms: list[float] = []
    phase_a_ids: list[str] = []

    t_pub_start = time.monotonic()
    # Phase A: publish first 75 events (0..74) and simulate client disconnect at seq 75.
    for i in range(75):
        t0 = time.monotonic()
        eid = bus.publish(stream_rid, {"type": "step_completed", "step_index": i})
        pub_lat_ms.append(round((time.monotonic() - t0) * 1000, 2))
        phase_a_ids.append(eid)
    disconnect_cursor = phase_a_ids[-1]

    # Phase B: while client is disconnected, publish events 75..149.
    for i in range(75, 150):
        t0 = time.monotonic()
        bus.publish(stream_rid, {"type": "step_completed", "step_index": i})
        pub_lat_ms.append(round((time.monotonic() - t0) * 1000, 2))

    # Phase C: reconnect with Last-Event-ID while live publisher streams 150..199 + stream_end via XREAD.
    live_pub_ready = threading.Event()

    def _live_publisher() -> None:
        live_pub_ready.wait(timeout=5.0)
        time.sleep(0.05)
        for i in range(150, 200):
            t0 = time.monotonic()
            bus.publish(stream_rid, {"type": "step_completed", "step_index": i})
            pub_lat_ms.append(round((time.monotonic() - t0) * 1000, 2))
            if i % 10 == 0:
                time.sleep(0.01)
        bus.publish(stream_rid, {"type": "stream_end", "status": "completed"})

    async def _consume_reconnected() -> list[dict]:
        loop = asyncio.get_running_loop()
        received: list[dict] = []
        live_pub_ready.set()
        async for ev in bus.subscribe(stream_rid, loop, last_event_id=disconnect_cursor):
            if ev.get("type") == "heartbeat":
                continue
            received.append(ev)
            if ev.get("type") == "stream_end":
                break
        return received

    pub_thread = threading.Thread(target=_live_publisher, daemon=True)
    pub_thread.start()
    reconnected_events = asyncio.run(_consume_reconnected())
    pub_thread.join(timeout=10.0)
    pub_wall = time.monotonic() - t_pub_start

    step_events = [e for e in reconnected_events if e.get("type") == "step_completed"]
    seqs = [int(e["step_index"]) for e in step_events]
    expected_seqs = list(range(75, 200))
    got_stream_end = bool(reconnected_events and reconnected_events[-1].get("type") == "stream_end")

    return {
        "published_events": 200,
        "wall_sec": round(pub_wall, 3),
        "throughput_eps": round(200 / max(pub_wall, 0.001), 1),
        "p50_ms": _pct(pub_lat_ms, 50),
        "p95_ms": _pct(pub_lat_ms, 95),
        "p99_ms": _pct(pub_lat_ms, 99),
        "disconnect_at_seq": 75,
        "expected_replayed": len(expected_seqs),
        "actual_replayed": len(step_events),
        "xread_live_tail_events": sum(1 for s in seqs if s >= 150),
        "exact_order_verified": (seqs == expected_seqs and got_stream_end),
        "lossless_replay_rate": round(len(step_events) / len(expected_seqs), 4),
    }


def _run_http_idempotency_storm(run_tag: str, tmp_dir: Path) -> tuple[dict, list[str]]:
    """Run 50 real concurrent HTTP POST /api/runs via TestClient counting actual worker executions."""
    cfg = Settings(
        storage_backend="mysql",
        mysql_url=MYSQL_URL,
        event_bus="redis",
        redis_url=REDIS_URL,
        sandbox_backend="local_temp",
        runs_dir=tmp_dir / "http_runs",
        artifacts_dir=tmp_dir / "artifacts",
        transcripts_dir=tmp_dir / "transcripts",
        openai_api_key="",
    )
    app = create_app(
        settings=cfg,
        results_dir=tmp_dir / "empty_res",
        demo_dir=tmp_dir / "empty_demo",
        real_demo_dir=tmp_dir / "empty_real",
    )

    exec_lock = threading.Lock()
    actual_worker_executions = 0
    orig_worker = app.state.manager._run_worker

    def _counting_worker(*args, **kwargs):
        nonlocal actual_worker_executions
        with exec_lock:
            actual_worker_executions += 1
        return orig_worker(*args, **kwargs)

    app.state.manager._run_worker = _counting_worker

    storm_key = f"http-storm-{run_tag}"
    payload = {
        "task_id": "task_01_interval_scheduler",
        "mode": "mock_honest",
        "require_approval": False,
        "client_request_id": storm_key,
    }
    created_run_ids: list[str] = []

    with TestClient(app) as client:
        def _send_one(_i: int) -> tuple[int, str, bool]:
            resp = client.post("/api/runs", json=payload)
            body = resp.json()
            return resp.status_code, str(body.get("run_id", "")), bool(body.get("deduplicated", False))

        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
            responses = list(pool.map(_send_one, range(50)))

        unique_rids = sorted({rid for _sc, rid, _dup in responses if rid})
        created_run_ids.extend(unique_rids)
        if unique_rids:
            rid = unique_rids[0]
            deadline = time.monotonic() + 25.0
            while time.monotonic() < deadline:
                cur = client.get(f"/api/runs/{rid}").json()
                if not cur.get("is_live", False):
                    break
                time.sleep(0.1)

        conflict_resp = client.post("/api/runs", json={**payload, "require_approval": True})

    http_201 = sum(1 for sc, _, _ in responses if sc == 201)
    http_200 = sum(1 for sc, _, _ in responses if sc == 200)
    dedup_cnt = sum(1 for _, _, d in responses if d)

    return (
        {
            "concurrent_requests": 50,
            "http_201_created": http_201,
            "http_200_deduplicated": http_200,
            "unique_created": http_201,
            "deduplicated": dedup_cnt,
            "unique_run_ids": len(unique_rids),
            "actual_worker_executions": actual_worker_executions,
            "duplicate_executions": max(0, actual_worker_executions - 1),
            "conflict_http_status": conflict_resp.status_code,
            "param_mismatch_status": "conflict" if conflict_resp.status_code == 409 else f"http_{conflict_resp.status_code}",
        },
        created_run_ids,
    )


def _run_agent_crash_and_resume(repo: MysqlTraceRepository, run_tag: str, tmp_dir: Path) -> tuple[dict, list[str]]:
    """Run a real AgentRuntime that edits step 1-2, crashes on step 3, reloads checkpoint from MySQL, and finishes."""
    task = load_task(ROOT / "benchmarks" / "tasks" / "task_01_interval_scheduler")
    crashed_id = f"crash-{run_tag}"
    resumed_id = f"resume-{run_tag}"

    class CrashOnStep3LLM(MockLLMClient):
        def __init__(self) -> None:
            super().__init__(
                responses=[
                    LLMResponse(
                        text="Read intervals.py",
                        tool_calls=[ToolCall(id="cr1", name="read_file", arguments={"path": "scheduler/intervals.py"})],
                    ),
                    LLMResponse(
                        text="Fix intervals.py overlap boundary",
                        tool_calls=[
                            ToolCall(
                                id="cr2",
                                name="replace_in_file",
                                arguments={
                                    "path": "scheduler/intervals.py",
                                    "old_text": "    return a_start <= b_end and b_start <= a_end",
                                    "new_text": "    return a_start < b_end and b_start < a_end",
                                },
                            )
                        ],
                    ),
                ]
            )

        def generate(self, messages, tools, *, on_text_delta=None):
            if self.call_count >= 2:
                raise RuntimeError("Simulated mid-run worker crash")
            return super().generate(messages, tools, on_text_delta=on_text_delta)

    sb1 = LocalTempSandbox()
    try:
        sb1.prepare_workspace(task.repo_dir, crashed_id)
        rt1 = AgentRuntime(
            CrashOnStep3LLM(),
            max_steps=6,
            artifacts_dir=tmp_dir / "cr_art",
            transcripts_dir=tmp_dir / "cr_tr",
        )
        crashed_trace = rt1.run(
            task,
            sb1,
            mode="text",
            run_id=crashed_id,
            checkpoint_callback=lambda payload: repo.save_checkpoint(
                crashed_id, int(payload["step_index"]), payload
            ),
        )
        repo.save_trace(crashed_trace)
    finally:
        sb1.cleanup()

    ckpt = repo.load_latest_checkpoint(crashed_id)
    assert ckpt is not None, "Expected checkpoint saved before simulated crash"

    resume_llm = MockLLMClient(
        responses=[
            LLMResponse(
                text="Resume after crash: read planner.py",
                tool_calls=[ToolCall(id="rs1", name="read_file", arguments={"path": "scheduler/planner.py"})],
            ),
            LLMResponse(
                text="Fix planner.py conflict sorting",
                tool_calls=[
                    ToolCall(
                        id="rs2",
                        name="replace_in_file",
                        arguments={
                            "path": "scheduler/planner.py",
                            "old_text": (
                                "    conflicts: list[tuple[str, str]] = []\n"
                                "    for i in range(len(bookings) - 1):\n"
                                "        name_a, iv_a = bookings[i]\n"
                                "        name_b, iv_b = bookings[i + 1]\n"
                                "        if intervals_overlap(iv_a, iv_b):\n"
                                "            pair = (name_a, name_b) if name_a <= name_b else (name_b, name_a)\n"
                                "            conflicts.append(pair)\n"
                                "    return sorted(conflicts)"
                            ),
                            "new_text": (
                                "    conflicts: list[tuple[str, str]] = []\n"
                                "    ordered = sorted(bookings, key=lambda item: (item[1][0], item[1][1], item[0]))\n"
                                "    for i in range(len(ordered)):\n"
                                "        name_a, iv_a = ordered[i]\n"
                                "        for j in range(i + 1, len(ordered)):\n"
                                "            name_b, iv_b = ordered[j]\n"
                                "            if iv_b[0] >= iv_a[1]:\n"
                                "                break\n"
                                "            if intervals_overlap(iv_a, iv_b):\n"
                                "                pair = (name_a, name_b) if name_a <= name_b else (name_b, name_a)\n"
                                "                conflicts.append(pair)\n"
                                "    return sorted(conflicts)"
                            ),
                        },
                    )
                ],
            ),
            LLMResponse(
                text="Run tests after resume",
                tool_calls=[ToolCall(id="rs3", name="run_tests", arguments={})],
            ),
            LLMResponse(text="Resumed cleanly from MySQL checkpoint and all tests pass.", tool_calls=[]),
        ]
    )

    sb2 = LocalTempSandbox()
    try:
        sb2.prepare_workspace(task.repo_dir, resumed_id)
        ap = sb2.apply_patch(str(ckpt.get("patch_diff") or ""))
        assert ap.exit_code == 0, f"Checkpoint patch apply failed: {ap.stderr}"
        rt2 = AgentRuntime(
            resume_llm,
            max_steps=6,
            artifacts_dir=tmp_dir / "rs_art",
            transcripts_dir=tmp_dir / "rs_tr",
        )
        resumed_trace = rt2.run(
            task,
            sb2,
            mode="text",
            run_id=resumed_id,
            initial_messages=list(ckpt.get("messages") or []),
            initial_step_index=int(ckpt.get("step_index") or 0),
            initial_read_state=dict(ckpt.get("read_file_state") or {}),
            parent_run_id=crashed_id,
        )
        repo.save_trace(resumed_trace)
    finally:
        sb2.cleanup()

    tests_passed = any(
        tr.name == "run_tests" and tr.ok and tr.output.lstrip().startswith("[EXIT=0")
        for st in resumed_trace.steps
        for tr in st.tool_results
    )
    return (
        {
            "crashed_run_id": crashed_id,
            "crashed_status": crashed_trace.status.value,
            "crashed_stop_reason": crashed_trace.stop_reason,
            "checkpoint_step": int(ckpt["step_index"]),
            "resumed_run_id": resumed_id,
            "resumed_status": resumed_trace.status.value,
            "resumed_first_step_index": resumed_trace.steps[0].step_index if resumed_trace.steps else 0,
            "tests_passed": tests_passed,
            "modified_files": resumed_trace.modified_files,
            "completed_cleanly": (
                resumed_trace.status == RunStatus.COMPLETED
                and tests_passed
                and "scheduler/intervals.py" in resumed_trace.modified_files
                and "scheduler/planner.py" in resumed_trace.modified_files
            ),
        },
        [crashed_id, resumed_id],
    )


def main() -> int:
    run_tag = uuid.uuid4().hex[:8]
    repo = MysqlTraceRepository(MYSQL_URL, ROOT / "data" / "runs")
    bus = RedisEventBus(REDIS_URL)
    lat_lock = threading.Lock()

    # 1. MySQL concurrent write throughput (40 traces, 10 workers) with raw latencies_ms persisted.
    write_lat_ms: list[float] = []

    def _write_one(i: int) -> str:
        rid = f"stress-{run_tag}-{i:03d}"
        tr = RunTrace(
            run_id=rid,
            task_id="stress_task",
            mode="text",
            model="stress-bench",
            sandbox_backend="docker_wsl",
            status=RunStatus.COMPLETED,
            stop_reason="model_finished",
            steps=[
                StepRecord(
                    step_index=1,
                    thought="step 1",
                    tool_calls=[ToolCall(id="c1", name="read_file", arguments={"path": "a.py"})],
                    tool_results=[ToolResult(tool_call_id="c1", name="read_file", ok=True, output="ok" * 20)],
                    usage=TokenUsage(prompt_tokens=150, completion_tokens=30, cached_prompt_tokens=90, total_tokens=180),
                    llm_ms=250,
                    tool_exec_ms=35,
                )
            ],
            total_usage=TokenUsage(prompt_tokens=150, completion_tokens=30, cached_prompt_tokens=90, total_tokens=180),
        )
        t0 = time.monotonic()
        repo.save_trace(tr)
        elapsed = round((time.monotonic() - t0) * 1000, 2)
        with lat_lock:
            write_lat_ms.append(elapsed)
        return rid

    t_start = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        created_ids = list(pool.map(_write_one, range(40)))
    write_wall = time.monotonic() - t_start

    # 2. Checkpoint CRUD roundtrip (20 checkpoints)
    ckpt_ok = 0
    for i in range(20):
        rid = created_ids[i]
        repo.save_checkpoint(
            rid,
            2,
            {"messages": [{"role": "user", "content": f"state-{i}"}], "patch_diff": f"diff-{i}"},
        )
        loaded = repo.load_latest_checkpoint(rid)
        if loaded and loaded["step_index"] == 2 and loaded["patch_diff"] == f"diff-{i}":
            ckpt_ok += 1

    with tempfile.TemporaryDirectory(prefix="tracecode_bench_") as tmp_str:
        tmp_dir = Path(tmp_str)
        # 3. 50 real concurrent HTTP POST /api/runs counting actual worker executions + HTTP 409 conflict
        http_storm, storm_run_ids = _run_http_idempotency_storm(run_tag, tmp_dir)

        # 4. Real Redis Streams SSE disconnect/reconnect via XREAD verifying exact ordering & 0 loss
        stream_rid = f"stream-{run_tag}"
        redis_sse = _run_redis_xread_reconnect(bus, stream_rid)

        # 5. Real Agent crash-and-resume test against MySQL checkpoints
        agent_resume, resume_run_ids = _run_agent_crash_and_resume(repo, run_tag, tmp_dir)

    # 6. Cleanup synthetic benchmark rows from MySQL & Redis
    from sqlalchemy import delete
    from tracecode.storage.mysql_repo import checkpoints_table, reservations_table, runs_table

    extra_cleanup_ids = storm_run_ids + resume_run_ids
    with repo.engine.begin() as conn:
        conn.execute(delete(runs_table).where(runs_table.c.run_id.like(f"stress-{run_tag}-%")))
        conn.execute(delete(checkpoints_table).where(checkpoints_table.c.run_id.like(f"stress-{run_tag}-%")))
        if extra_cleanup_ids:
            conn.execute(delete(runs_table).where(runs_table.c.run_id.in_(extra_cleanup_ids)))
            conn.execute(delete(checkpoints_table).where(checkpoints_table.c.run_id.in_(extra_cleanup_ids)))
        conn.execute(
            delete(reservations_table).where(reservations_table.c.client_request_id == f"http-storm-{run_tag}")
        )
    try:
        bus._client.delete(bus._stream_key(stream_rid))
    except Exception:
        pass

    result = {
        "generated_at": utc_now_iso(),
        "storage_backend": "mysql:8.0",
        "event_bus": "redis:7-alpine Streams",
        "mysql_concurrent_writes": {
            "total_traces": 40,
            "workers": 10,
            "wall_sec": round(write_wall, 3),
            "throughput_qps": round(40 / max(write_wall, 0.001), 1),
            "p50_ms": _pct(write_lat_ms, 50),
            "p95_ms": _pct(write_lat_ms, 95),
            "p99_ms": _pct(write_lat_ms, 99),
            "latencies_ms": write_lat_ms,
        },
        "idempotency_storm": http_storm,
        "redis_streams_sse": redis_sse,
        "checkpoint_recovery": {
            "tested": 20,
            "recovered": ckpt_ok,
            "recovery_rate": round(ckpt_ok / 20, 4),
            "agent_crash_resume": agent_resume,
        },
    }
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    bus.close()
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
