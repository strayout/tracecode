"""Reproducible backend stress benchmark against real MySQL 8 + Redis 7."""

from __future__ import annotations

import concurrent.futures
import json
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tracecode.models import EvalResult, RunStatus, RunTrace, StepRecord, TokenUsage, ToolCall, ToolResult, utc_now_iso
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


def main() -> int:
    run_tag = uuid.uuid4().hex[:8]
    repo = MysqlTraceRepository(MYSQL_URL, ROOT / "data" / "runs")
    bus = RedisEventBus(REDIS_URL)

    # 1. MySQL concurrent write + read throughput (40 traces, 10 workers)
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
        write_lat_ms.append((time.monotonic() - t0) * 1000)
        return rid

    t_start = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        created_ids = list(pool.map(_write_one, range(40)))
    write_wall = time.monotonic() - t_start

    # 2. Idempotency storm (50 concurrent duplicate client_request_id requests)
    storm_key = f"storm-{run_tag}"
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        storm_res = list(
            pool.map(lambda i: repo.reserve_client_request_id(storm_key, "phash1", f"s-{i}"), range(50))
        )
    created_cnt = sum(1 for st, _ in storm_res if st == "created")
    dup_cnt = sum(1 for st, _ in storm_res if st == "duplicate")
    conflict_st, _ = repo.reserve_client_request_id(storm_key, "phash_other", "s-conflict")

    # 3. Redis Streams publish & Last-Event-ID replay (200 events, disconnect at #75)
    stream_rid = f"stream-{run_tag}"
    ids: list[str] = []
    pub_lat_ms: list[float] = []
    t_pub = time.monotonic()
    for i in range(200):
        t0 = time.monotonic()
        eid = bus.publish(stream_rid, {"type": "step_completed", "step_index": i})
        pub_lat_ms.append((time.monotonic() - t0) * 1000)
        ids.append(eid)
    pub_wall = time.monotonic() - t_pub
    replayed = bus.read_events_since(stream_rid, last_event_id=ids[74])
    expected_missed = 200 - 75

    # 4. Checkpoint recovery roundtrip (save & reload 20 checkpoints)
    ckpt_ok = 0
    for i in range(20):
        rid = created_ids[i]
        repo.save_checkpoint(rid, 2, {"messages": [{"role": "user", "content": f"state-{i}"}], "patch_diff": f"diff-{i}"})
        loaded = repo.load_latest_checkpoint(rid)
        if loaded and loaded["step_index"] == 2 and loaded["patch_diff"] == f"diff-{i}":
            ckpt_ok += 1

    # 5. Cleanup synthetic stress rows from MySQL
    from sqlalchemy import delete
    from tracecode.storage.mysql_repo import checkpoints_table, reservations_table, runs_table
    with repo.engine.begin() as conn:
        conn.execute(delete(runs_table).where(runs_table.c.run_id.like(f"stress-{run_tag}-%")))
        conn.execute(delete(checkpoints_table).where(checkpoints_table.c.run_id.like(f"stress-{run_tag}-%")))
        conn.execute(delete(reservations_table).where(reservations_table.c.client_request_id == storm_key))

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
        },
        "idempotency_storm": {
            "concurrent_requests": 50,
            "unique_created": created_cnt,
            "deduplicated": dup_cnt,
            "duplicate_executions": max(0, created_cnt - 1),
            "param_mismatch_status": conflict_st,
        },
        "redis_streams_sse": {
            "published_events": 200,
            "wall_sec": round(pub_wall, 3),
            "throughput_eps": round(200 / max(pub_wall, 0.001), 1),
            "p50_ms": _pct(pub_lat_ms, 50),
            "p95_ms": _pct(pub_lat_ms, 95),
            "disconnect_at_seq": 75,
            "expected_replayed": expected_missed,
            "actual_replayed": len(replayed),
            "lossless_replay_rate": round(len(replayed) / expected_missed, 4),
        },
        "checkpoint_recovery": {
            "tested": 20,
            "recovered": ckpt_ok,
            "recovery_rate": round(ckpt_ok / 20, 4),
        },
    }
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    bus.close()
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
