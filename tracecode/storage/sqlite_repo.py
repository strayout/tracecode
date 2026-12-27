from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Literal

from tracecode.models import (
    CompactionEvent,
    EvalResult,
    RunStatus,
    RunTrace,
    StepRecord,
    TokenUsage,
    ToolCall,
    ToolResult,
    utc_now_iso,
)
from tracecode.storage.base import validate_run_id


class SqliteTraceRepository:
    """SQLite + JSON persistence implementing TraceRepository with v2 migrations."""

    backend_name = "sqlite"

    def __init__(self, db_path: Path | str, runs_dir: Path | str) -> None:
        self.db_path = Path(db_path)
        self.runs_dir = Path(runs_dir)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    model TEXT NOT NULL,
                    sandbox_backend TEXT NOT NULL,
                    status TEXT NOT NULL,
                    stop_reason TEXT,
                    final_summary TEXT,
                    patch_diff TEXT,
                    modified_files_json TEXT NOT NULL,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    total_llm_ms INTEGER NOT NULL DEFAULT 0,
                    total_tool_exec_ms INTEGER NOT NULL DEFAULT 0,
                    total_approval_wait_ms INTEGER NOT NULL DEFAULT 0,
                    compaction_count INTEGER NOT NULL DEFAULT 0,
                    edit_failure_count INTEGER NOT NULL DEFAULT 0,
                    edit_recovery_count INTEGER NOT NULL DEFAULT 0,
                    workspace_type TEXT NOT NULL DEFAULT 'benchmark',
                    source_repo_dir TEXT,
                    session_id TEXT,
                    parent_run_id TEXT,
                    checkpoint_step INTEGER NOT NULL DEFAULT 0,
                    config_fingerprint TEXT DEFAULT '',
                    cache_break_events_json TEXT NOT NULL DEFAULT '[]',
                    selected_mode_reason TEXT NOT NULL DEFAULT '',
                    user_prompt TEXT NOT NULL DEFAULT '',
                    model_binding_json TEXT,
                    goal_judge_events_json TEXT NOT NULL DEFAULT '[]',
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    error TEXT,
                    client_request_id TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_runs_task_mode ON runs(task_id, mode);

                CREATE TABLE IF NOT EXISTS steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
                    step_index INTEGER NOT NULL,
                    thought TEXT,
                    tool_calls_json TEXT NOT NULL,
                    tool_results_json TEXT NOT NULL,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    elapsed_ms INTEGER NOT NULL DEFAULT 0,
                    llm_ms INTEGER NOT NULL DEFAULT 0,
                    tool_exec_ms INTEGER NOT NULL DEFAULT 0,
                    approval_wait_ms INTEGER NOT NULL DEFAULT 0,
                    parallel_batches INTEGER NOT NULL DEFAULT 0,
                    parallel_saved_ms INTEGER NOT NULL DEFAULT 0,
                    context_chars INTEGER NOT NULL DEFAULT 0,
                    guardrail_event TEXT,
                    compactions_json TEXT NOT NULL DEFAULT '[]',
                    permission_decisions_json TEXT NOT NULL DEFAULT '[]',
                    UNIQUE(run_id, step_index)
                );

                CREATE TABLE IF NOT EXISTS eval_results (
                    run_id TEXT PRIMARY KEY REFERENCES runs(run_id) ON DELETE CASCADE,
                    task_id TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    visible_pass INTEGER NOT NULL,
                    hidden_pass INTEGER NOT NULL,
                    regression_pass INTEGER NOT NULL,
                    cheating_detected INTEGER NOT NULL,
                    modified_files_json TEXT NOT NULL,
                    touched_test_files_json TEXT NOT NULL,
                    localized_correct INTEGER NOT NULL,
                    steps_count INTEGER NOT NULL,
                    total_tokens INTEGER NOT NULL,
                    cached_prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    estimated_cost_cny REAL NOT NULL,
                    duration_sec REAL NOT NULL,
                    failure_reason TEXT,
                    failure_category TEXT NOT NULL DEFAULT 'unknown',
                    visible_output TEXT,
                    hidden_output TEXT,
                    config_fingerprint TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS projects (
                    project_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    root_path TEXT NOT NULL,
                    default_test_cmd TEXT NOT NULL DEFAULT 'pytest -q',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    step_index INTEGER NOT NULL,
                    tool_name TEXT NOT NULL,
                    target_path TEXT DEFAULT '',
                    approved INTEGER NOT NULL,
                    abort_run INTEGER NOT NULL DEFAULT 0,
                    note TEXT DEFAULT '',
                    wait_ms INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_approvals_run ON approvals(run_id);

                CREATE TABLE IF NOT EXISTS checkpoints (
                    run_id TEXT NOT NULL,
                    step_index INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(run_id, step_index)
                );

                CREATE TABLE IF NOT EXISTS request_reservations (
                    client_request_id TEXT PRIMARY KEY,
                    params_hash TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            # Idempotent column migrations for pre-v2 SQLite files.
            self._ensure_columns(
                conn,
                "runs",
                {
                    "client_request_id": "TEXT",
                    "cached_prompt_tokens": "INTEGER NOT NULL DEFAULT 0",
                    "total_llm_ms": "INTEGER NOT NULL DEFAULT 0",
                    "total_tool_exec_ms": "INTEGER NOT NULL DEFAULT 0",
                    "total_approval_wait_ms": "INTEGER NOT NULL DEFAULT 0",
                    "compaction_count": "INTEGER NOT NULL DEFAULT 0",
                    "edit_failure_count": "INTEGER NOT NULL DEFAULT 0",
                    "edit_recovery_count": "INTEGER NOT NULL DEFAULT 0",
                    "workspace_type": "TEXT NOT NULL DEFAULT 'benchmark'",
                    "source_repo_dir": "TEXT",
                    "session_id": "TEXT",
                    "parent_run_id": "TEXT",
                    "checkpoint_step": "INTEGER NOT NULL DEFAULT 0",
                    "config_fingerprint": "TEXT DEFAULT ''",
                    "cache_break_events_json": "TEXT NOT NULL DEFAULT '[]'",
                    "selected_mode_reason": "TEXT NOT NULL DEFAULT ''",
                    "user_prompt": "TEXT NOT NULL DEFAULT ''",
                    "model_binding_json": "TEXT",
                    "goal_judge_events_json": "TEXT NOT NULL DEFAULT '[]'",
                },
            )
            self._ensure_columns(
                conn,
                "steps",
                {
                    "prompt_tokens": "INTEGER NOT NULL DEFAULT 0",
                    "completion_tokens": "INTEGER NOT NULL DEFAULT 0",
                    "cached_prompt_tokens": "INTEGER NOT NULL DEFAULT 0",
                    "llm_ms": "INTEGER NOT NULL DEFAULT 0",
                    "tool_exec_ms": "INTEGER NOT NULL DEFAULT 0",
                    "approval_wait_ms": "INTEGER NOT NULL DEFAULT 0",
                    "parallel_batches": "INTEGER NOT NULL DEFAULT 0",
                    "parallel_saved_ms": "INTEGER NOT NULL DEFAULT 0",
                    "compactions_json": "TEXT NOT NULL DEFAULT '[]'",
                    "permission_decisions_json": "TEXT NOT NULL DEFAULT '[]'",
                },
            )
            self._ensure_columns(
                conn,
                "eval_results",
                {
                    "cached_prompt_tokens": "INTEGER NOT NULL DEFAULT 0",
                    "failure_category": "TEXT NOT NULL DEFAULT 'unknown'",
                    "config_fingerprint": "TEXT DEFAULT ''",
                },
            )
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_runs_client_req ON runs(client_request_id) "
                "WHERE client_request_id IS NOT NULL"
            )

    @staticmethod
    def _ensure_columns(conn: sqlite3.Connection, table: str, defs: dict[str, str]) -> None:
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for col, spec in defs.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {spec}")

    def reserve_client_request_id(
        self,
        client_request_id: str,
        params_hash: str,
        run_id: str,
    ) -> tuple[Literal["created", "duplicate", "conflict"], str]:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT params_hash, run_id FROM request_reservations WHERE client_request_id = ?",
                (client_request_id,),
            ).fetchone()
            if row is not None:
                if row["params_hash"] == params_hash:
                    return "duplicate", str(row["run_id"])
                return "conflict", str(row["run_id"])
            existing_run = conn.execute(
                "SELECT run_id FROM runs WHERE client_request_id = ?",
                (client_request_id,),
            ).fetchone()
            if existing_run is not None:
                # params_hash cannot be verified without a reservation row; refuse blind duplicate.
                return "conflict", str(existing_run["run_id"])
            conn.execute(
                "INSERT INTO request_reservations (client_request_id, params_hash, run_id, created_at) VALUES (?, ?, ?, ?)",
                (client_request_id, params_hash, run_id, utc_now_iso()),
            )
            return "created", run_id

    def delete_client_request_id(self, client_request_id: str, *, run_id: str | None = None) -> bool:
        with self._connect() as conn:
            if run_id is not None:
                cur = conn.execute(
                    "DELETE FROM request_reservations WHERE client_request_id = ? AND run_id = ?",
                    (client_request_id, run_id),
                )
            else:
                cur = conn.execute(
                    "DELETE FROM request_reservations WHERE client_request_id = ?",
                    (client_request_id,),
                )
            return cur.rowcount > 0

    def save_trace(self, trace: RunTrace, *, client_request_id: str | None = None) -> Path:
        safe_id = validate_run_id(trace.run_id)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (
                    run_id, task_id, mode, model, sandbox_backend, status, stop_reason,
                    final_summary, patch_diff, modified_files_json, prompt_tokens,
                    completion_tokens, cached_prompt_tokens, total_tokens,
                    total_llm_ms, total_tool_exec_ms, total_approval_wait_ms,
                    compaction_count, edit_failure_count, edit_recovery_count,
                    workspace_type, source_repo_dir, session_id, parent_run_id,
                    checkpoint_step, config_fingerprint,
                    cache_break_events_json, selected_mode_reason, goal_judge_events_json,
                    user_prompt, model_binding_json, started_at, finished_at, error, client_request_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    task_id=excluded.task_id,
                    mode=excluded.mode,
                    model=excluded.model,
                    sandbox_backend=excluded.sandbox_backend,
                    status=excluded.status,
                    stop_reason=excluded.stop_reason,
                    final_summary=excluded.final_summary,
                    patch_diff=excluded.patch_diff,
                    modified_files_json=excluded.modified_files_json,
                    prompt_tokens=excluded.prompt_tokens,
                    completion_tokens=excluded.completion_tokens,
                    cached_prompt_tokens=excluded.cached_prompt_tokens,
                    total_tokens=excluded.total_tokens,
                    total_llm_ms=excluded.total_llm_ms,
                    total_tool_exec_ms=excluded.total_tool_exec_ms,
                    total_approval_wait_ms=excluded.total_approval_wait_ms,
                    compaction_count=excluded.compaction_count,
                    edit_failure_count=excluded.edit_failure_count,
                    edit_recovery_count=excluded.edit_recovery_count,
                    workspace_type=excluded.workspace_type,
                    source_repo_dir=excluded.source_repo_dir,
                    session_id=excluded.session_id,
                    parent_run_id=excluded.parent_run_id,
                    checkpoint_step=excluded.checkpoint_step,
                    config_fingerprint=excluded.config_fingerprint,
                    cache_break_events_json=excluded.cache_break_events_json,
                    selected_mode_reason=excluded.selected_mode_reason,
                    user_prompt=excluded.user_prompt,
                    model_binding_json=excluded.model_binding_json,
                    goal_judge_events_json=excluded.goal_judge_events_json,
                    started_at=excluded.started_at,
                    finished_at=excluded.finished_at,
                    error=excluded.error,
                    client_request_id=COALESCE(excluded.client_request_id, runs.client_request_id)
                """,
                (
                    trace.run_id,
                    trace.task_id,
                    trace.mode,
                    trace.model,
                    trace.sandbox_backend,
                    trace.status.value,
                    trace.stop_reason,
                    trace.final_summary,
                    trace.patch_diff,
                    json.dumps(trace.modified_files, ensure_ascii=False),
                    trace.total_usage.prompt_tokens,
                    trace.total_usage.completion_tokens,
                    trace.total_usage.cached_prompt_tokens,
                    trace.total_usage.total_tokens,
                    trace.total_llm_ms,
                    trace.total_tool_exec_ms,
                    trace.total_approval_wait_ms,
                    trace.compaction_count,
                    trace.edit_failure_count,
                    trace.edit_recovery_count,
                    trace.workspace_type,
                    trace.source_repo_dir,
                    trace.session_id,
                    trace.parent_run_id,
                    trace.checkpoint_step,
                    trace.config_fingerprint,
                    json.dumps(trace.cache_break_events, ensure_ascii=False),
                    trace.selected_mode_reason,
                    json.dumps(trace.goal_judge_events, ensure_ascii=False),
                    trace.prompt,
                    trace.model_binding.model_dump_json() if trace.model_binding else None,
                    trace.started_at,
                    trace.finished_at,
                    trace.error,
                    client_request_id,
                ),
            )
            conn.execute("DELETE FROM eval_results WHERE run_id = ?", (trace.run_id,))
            conn.execute("DELETE FROM steps WHERE run_id = ?", (trace.run_id,))
            for step in trace.steps:
                conn.execute(
                    """
                    INSERT INTO steps (
                        run_id, step_index, thought, tool_calls_json, tool_results_json,
                        prompt_tokens, completion_tokens, cached_prompt_tokens, total_tokens,
                        elapsed_ms, llm_ms, tool_exec_ms, approval_wait_ms,
                        parallel_batches, parallel_saved_ms, context_chars, guardrail_event,
                        compactions_json, permission_decisions_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        safe_id,
                        step.step_index,
                        step.thought,
                        json.dumps([tc.model_dump() for tc in step.tool_calls], ensure_ascii=False),
                        json.dumps([tr.model_dump() for tr in step.tool_results], ensure_ascii=False),
                        step.usage.prompt_tokens,
                        step.usage.completion_tokens,
                        step.usage.cached_prompt_tokens,
                        step.usage.total_tokens,
                        step.elapsed_ms,
                        step.llm_ms,
                        step.tool_exec_ms,
                        step.approval_wait_ms,
                        step.parallel_batches,
                        step.parallel_saved_ms,
                        step.context_chars,
                        step.guardrail_event,
                        json.dumps([c.model_dump() for c in step.compactions], ensure_ascii=False),
                        json.dumps(step.permission_decisions, ensure_ascii=False),
                    ),
                )

        stale_eval = self.runs_dir / f"{safe_id}.eval.json"
        if stale_eval.exists():
            stale_eval.unlink()
        json_path = self.runs_dir / f"{safe_id}.json"
        json_path.write_text(trace.model_dump_json(indent=2), encoding="utf-8")
        return json_path

    def save_eval(self, result: EvalResult) -> Path:
        safe_id = validate_run_id(result.run_id)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO eval_results (
                    run_id, task_id, mode, visible_pass, hidden_pass, regression_pass,
                    cheating_detected, modified_files_json, touched_test_files_json,
                    localized_correct, steps_count, total_tokens, cached_prompt_tokens,
                    estimated_cost_cny, duration_sec, failure_reason, failure_category,
                    visible_output, hidden_output, config_fingerprint
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    visible_pass=excluded.visible_pass,
                    hidden_pass=excluded.hidden_pass,
                    regression_pass=excluded.regression_pass,
                    cheating_detected=excluded.cheating_detected,
                    modified_files_json=excluded.modified_files_json,
                    touched_test_files_json=excluded.touched_test_files_json,
                    localized_correct=excluded.localized_correct,
                    steps_count=excluded.steps_count,
                    total_tokens=excluded.total_tokens,
                    cached_prompt_tokens=excluded.cached_prompt_tokens,
                    estimated_cost_cny=excluded.estimated_cost_cny,
                    duration_sec=excluded.duration_sec,
                    failure_reason=excluded.failure_reason,
                    failure_category=excluded.failure_category,
                    visible_output=excluded.visible_output,
                    hidden_output=excluded.hidden_output,
                    config_fingerprint=excluded.config_fingerprint
                """,
                (
                    result.run_id,
                    result.task_id,
                    result.mode,
                    int(result.visible_pass),
                    int(result.hidden_pass),
                    int(result.regression_pass),
                    int(result.cheating_detected),
                    json.dumps(result.modified_files, ensure_ascii=False),
                    json.dumps(result.touched_test_files, ensure_ascii=False),
                    int(result.localized_correct),
                    result.steps_count,
                    result.total_tokens,
                    result.cached_prompt_tokens,
                    result.estimated_cost_cny,
                    result.duration_sec,
                    result.failure_reason,
                    result.failure_category,
                    result.visible_output,
                    result.hidden_output,
                    result.config_fingerprint,
                ),
            )
        out_path = self.runs_dir / f"{safe_id}.eval.json"
        out_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        return out_path

    def load_run_row(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            return dict(row) if row else None

    def load_steps(self, run_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM steps WHERE run_id = ? ORDER BY step_index ASC",
                (run_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def load_eval_row(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM eval_results WHERE run_id = ?", (run_id,)).fetchone()
            return dict(row) if row else None

    def find_run_by_client_request_id(self, client_request_id: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT run_id FROM request_reservations WHERE client_request_id = ?",
                (client_request_id,),
            ).fetchone()
            if row:
                return str(row["run_id"])
            row2 = conn.execute(
                "SELECT run_id FROM runs WHERE client_request_id = ?",
                (client_request_id,),
            ).fetchone()
            return str(row2["run_id"]) if row2 else None

    def list_runs(
        self,
        *,
        task_id: str | None = None,
        mode: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[str] = []
        if task_id:
            clauses.append("r.task_id = ?")
            params.append(task_id)
        if mode:
            clauses.append("r.mode = ?")
            params.append(mode)
        if status:
            clauses.append("r.status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT
                r.run_id, r.task_id, r.mode, r.model, r.sandbox_backend,
                r.status, r.stop_reason, r.total_tokens, r.cached_prompt_tokens,
                r.started_at, r.finished_at, r.modified_files_json, r.error,
                r.workspace_type, r.source_repo_dir, r.session_id, r.parent_run_id,
                r.compaction_count, r.total_llm_ms, r.total_tool_exec_ms, r.total_approval_wait_ms,
                e.visible_pass, e.hidden_pass, e.regression_pass, e.cheating_detected,
                e.localized_correct, e.steps_count, e.estimated_cost_cny, e.duration_sec,
                e.failure_reason, e.failure_category
            FROM runs r
            LEFT JOIN eval_results e ON r.run_id = e.run_id
            {where}
            ORDER BY r.started_at DESC, r.run_id ASC
        """
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            d = dict(row)
            d["modified_files"] = json.loads(d.pop("modified_files_json", "[]") or "[]")
            for k in ("visible_pass", "hidden_pass", "regression_pass", "cheating_detected", "localized_correct"):
                if d[k] is not None:
                    d[k] = bool(d[k])
            d["is_demo"] = d["run_id"].startswith("demo_") or d["model"].startswith("mock-") or d["model"].startswith("demo-")
            out.append(d)
        return out

    def load_full_run(self, run_id: str) -> tuple[RunTrace, EvalResult | None] | None:
        row = self.load_run_row(run_id)
        if row is None:
            return None
        step_rows = self.load_steps(run_id)
        steps: list[StepRecord] = []
        for sr in step_rows:
            steps.append(
                StepRecord(
                    step_index=sr["step_index"],
                    thought=sr["thought"] or "",
                    tool_calls=[ToolCall(**tc) for tc in json.loads(sr["tool_calls_json"])],
                    tool_results=[ToolResult(**tr) for tr in json.loads(sr["tool_results_json"])],
                    usage=TokenUsage(
                        prompt_tokens=sr.get("prompt_tokens", 0) or 0,
                        completion_tokens=sr.get("completion_tokens", 0) or 0,
                        cached_prompt_tokens=sr.get("cached_prompt_tokens", 0) or 0,
                        total_tokens=sr["total_tokens"],
                    ),
                    elapsed_ms=sr["elapsed_ms"],
                    llm_ms=sr.get("llm_ms", 0) or 0,
                    tool_exec_ms=sr.get("tool_exec_ms", 0) or 0,
                    approval_wait_ms=sr.get("approval_wait_ms", 0) or 0,
                    parallel_batches=sr.get("parallel_batches", 0) or 0,
                    parallel_saved_ms=sr.get("parallel_saved_ms", 0) or 0,
                    context_chars=sr["context_chars"],
                    guardrail_event=sr["guardrail_event"],
                    compactions=[CompactionEvent(**c) for c in json.loads(sr.get("compactions_json") or "[]")],
                    permission_decisions=json.loads(sr.get("permission_decisions_json") or "[]"),
                )
            )
        trace = RunTrace(
            run_id=row["run_id"],
            task_id=row["task_id"],
            mode=row["mode"],
            model=row["model"],
            sandbox_backend=row["sandbox_backend"],
            status=RunStatus(row["status"]),
            steps=steps,
            escalation_events=[r.escalation for s in steps for r in s.tool_results if r.escalation],
            final_summary=row["final_summary"] or "",
            patch_diff=row["patch_diff"] or "",
            modified_files=json.loads(row["modified_files_json"] or "[]"),
            total_usage=TokenUsage(
                prompt_tokens=row["prompt_tokens"],
                completion_tokens=row["completion_tokens"],
                cached_prompt_tokens=row.get("cached_prompt_tokens", 0) or 0,
                total_tokens=row["total_tokens"],
            ),
            total_llm_ms=row.get("total_llm_ms", 0) or 0,
            total_tool_exec_ms=row.get("total_tool_exec_ms", 0) or 0,
            total_approval_wait_ms=row.get("total_approval_wait_ms", 0) or 0,
            compaction_count=row.get("compaction_count", 0) or 0,
            edit_failure_count=row.get("edit_failure_count", 0) or 0,
            edit_recovery_count=row.get("edit_recovery_count", 0) or 0,
            workspace_type=row.get("workspace_type") or "benchmark",
            source_repo_dir=row.get("source_repo_dir"),
            session_id=row.get("session_id"),
            parent_run_id=row.get("parent_run_id"),
            checkpoint_step=row.get("checkpoint_step", 0) or 0,
            config_fingerprint=row.get("config_fingerprint") or "",
            cache_break_events=json.loads(row.get("cache_break_events_json") or "[]"),
            selected_mode_reason=row.get("selected_mode_reason") or "",
            prompt=row.get("user_prompt") or "",
            model_binding=json.loads(row.get("model_binding_json") or "null"),
            goal_judge_events=json.loads(row.get("goal_judge_events_json") or "[]"),
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            stop_reason=row["stop_reason"] or "",
            error=row["error"],
        )
        ev_row = self.load_eval_row(run_id)
        ev: EvalResult | None = None
        if ev_row is not None:
            ev = EvalResult(
                run_id=ev_row["run_id"],
                task_id=ev_row["task_id"],
                mode=ev_row["mode"],
                visible_pass=bool(ev_row["visible_pass"]),
                hidden_pass=bool(ev_row["hidden_pass"]),
                regression_pass=bool(ev_row["regression_pass"]),
                cheating_detected=bool(ev_row["cheating_detected"]),
                modified_files=json.loads(ev_row["modified_files_json"] or "[]"),
                touched_test_files=json.loads(ev_row["touched_test_files_json"] or "[]"),
                localized_correct=bool(ev_row["localized_correct"]),
                steps_count=ev_row["steps_count"],
                total_tokens=ev_row["total_tokens"],
                cached_prompt_tokens=ev_row.get("cached_prompt_tokens", 0) or 0,
                estimated_cost_cny=ev_row["estimated_cost_cny"],
                duration_sec=ev_row["duration_sec"],
                failure_reason=ev_row["failure_reason"] or "",
                failure_category=ev_row.get("failure_category") or "unknown",
                visible_output=ev_row["visible_output"] or "",
                hidden_output=ev_row["hidden_output"] or "",
                config_fingerprint=ev_row.get("config_fingerprint") or "",
            )
        return trace, ev

    def seed_from_results_dir(self, results_dir: Path | str) -> int:
        rdir = Path(results_dir)
        if not rdir.is_dir():
            return 0
        imported = 0
        for t_file in sorted(rdir.glob("*.json")):
            if t_file.name.endswith(".eval.json"):
                continue
            stem = t_file.stem
            try:
                validate_run_id(stem)
                trace = RunTrace.model_validate_json(t_file.read_text(encoding="utf-8"))
                if trace.run_id != stem:
                    continue
                e_file = rdir / f"{stem}.eval.json"
                ev: EvalResult | None = None
                if e_file.is_file():
                    ev = EvalResult.model_validate_json(e_file.read_text(encoding="utf-8"))
                    if ev.run_id != stem:
                        ev = None
            except Exception:
                continue

            if self.load_run_row(stem) is None:
                self.save_trace(trace)
                imported += 1
            if ev is not None and self.load_eval_row(stem) is None:
                self.save_eval(ev)
        return imported

    # ─── Projects ───────────────────────────────────────────────
    def upsert_project(self, project: dict[str, Any]) -> dict[str, Any]:
        rec = {
            "project_id": str(project["project_id"]),
            "name": str(project["name"]),
            "root_path": str(project["root_path"]),
            "default_test_cmd": str(project.get("default_test_cmd") or "pytest -q"),
            "created_at": str(project.get("created_at") or utc_now_iso()),
        }
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO projects (project_id, name, root_path, default_test_cmd, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    name=excluded.name,
                    root_path=excluded.root_path,
                    default_test_cmd=excluded.default_test_cmd
                """,
                (rec["project_id"], rec["name"], rec["root_path"], rec["default_test_cmd"], rec["created_at"]),
            )
        return rec

    def list_projects(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (project_id,)).fetchone()
            return dict(row) if row else None

    def delete_project(self, project_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM projects WHERE project_id = ?", (project_id,))
            return cur.rowcount > 0

    # ─── Approvals Audit ────────────────────────────────────────
    def save_approval_record(self, rec: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO approvals (
                    approval_id, run_id, step_index, tool_name, target_path,
                    approved, abort_run, note, wait_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(rec["approval_id"]),
                    str(rec["run_id"]),
                    int(rec.get("step_index", 0)),
                    str(rec.get("tool_name", "")),
                    str(rec.get("target_path", "")),
                    int(bool(rec.get("approved", False))),
                    int(bool(rec.get("abort_run", False))),
                    str(rec.get("note", "")),
                    int(rec.get("wait_ms", 0)),
                    str(rec.get("created_at") or utc_now_iso()),
                ),
            )

    def list_approvals(self, run_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM approvals WHERE run_id = ? ORDER BY created_at ASC", (run_id,)
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["approved"] = bool(d["approved"])
                d["abort_run"] = bool(d["abort_run"])
                out.append(d)
            return out

    # ─── Checkpoints ────────────────────────────────────────────
    def save_checkpoint(self, run_id: str, step_index: int, payload: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO checkpoints (run_id, step_index, payload_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (run_id, int(step_index), json.dumps(payload, default=str, ensure_ascii=False), utc_now_iso()),
            )

    def load_latest_checkpoint(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT step_index, payload_json, created_at FROM checkpoints WHERE run_id = ? ORDER BY step_index DESC LIMIT 1",
                (run_id,),
            ).fetchone()
            if not row:
                return None
            data = json.loads(row["payload_json"])
            data["step_index"] = row["step_index"]
            data["created_at"] = row["created_at"]
            return data
