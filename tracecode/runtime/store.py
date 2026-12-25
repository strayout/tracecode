from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from tracecode.models import EvalResult, RunTrace


class TraceStore:
    """SQLite + JSON persistence for RunTrace and EvalResult records."""

    def __init__(self, db_path: Path | str, runs_dir: Path | str) -> None:
        self.db_path = Path(db_path)
        self.runs_dir = Path(runs_dir)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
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
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    error TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_runs_task_mode ON runs(task_id, mode);

                CREATE TABLE IF NOT EXISTS steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
                    step_index INTEGER NOT NULL,
                    thought TEXT,
                    tool_calls_json TEXT NOT NULL,
                    tool_results_json TEXT NOT NULL,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    elapsed_ms INTEGER NOT NULL DEFAULT 0,
                    context_chars INTEGER NOT NULL DEFAULT 0,
                    guardrail_event TEXT,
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
                    estimated_cost_cny REAL NOT NULL,
                    duration_sec REAL NOT NULL,
                    failure_reason TEXT,
                    visible_output TEXT,
                    hidden_output TEXT
                );
                """
            )

    def save_trace(self, trace: RunTrace) -> Path:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (
                    run_id, task_id, mode, model, sandbox_backend, status, stop_reason,
                    final_summary, patch_diff, modified_files_json, prompt_tokens,
                    completion_tokens, total_tokens, started_at, finished_at, error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    total_tokens=excluded.total_tokens,
                    started_at=excluded.started_at,
                    finished_at=excluded.finished_at,
                    error=excluded.error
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
                    trace.total_usage.total_tokens,
                    trace.started_at,
                    trace.finished_at,
                    trace.error,
                ),
            )
            # Invalidate any stale eval tied to an overwritten run_id.
            conn.execute("DELETE FROM eval_results WHERE run_id = ?", (trace.run_id,))
            conn.execute("DELETE FROM steps WHERE run_id = ?", (trace.run_id,))
            for step in trace.steps:
                conn.execute(
                    """
                    INSERT INTO steps (
                        run_id, step_index, thought, tool_calls_json, tool_results_json,
                        total_tokens, elapsed_ms, context_chars, guardrail_event
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        trace.run_id,
                        step.step_index,
                        step.thought,
                        json.dumps([tc.model_dump() for tc in step.tool_calls], ensure_ascii=False),
                        json.dumps([tr.model_dump() for tr in step.tool_results], ensure_ascii=False),
                        step.usage.total_tokens,
                        step.elapsed_ms,
                        step.context_chars,
                        step.guardrail_event,
                    ),
                )

        stale_eval = self.runs_dir / f"{trace.run_id}.eval.json"
        if stale_eval.exists():
            stale_eval.unlink()
        json_path = self.runs_dir / f"{trace.run_id}.json"
        json_path.write_text(trace.model_dump_json(indent=2), encoding="utf-8")
        return json_path

    def save_eval(self, result: EvalResult) -> Path:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO eval_results (
                    run_id, task_id, mode, visible_pass, hidden_pass, regression_pass,
                    cheating_detected, modified_files_json, touched_test_files_json,
                    localized_correct, steps_count, total_tokens, estimated_cost_cny,
                    duration_sec, failure_reason, visible_output, hidden_output
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    estimated_cost_cny=excluded.estimated_cost_cny,
                    duration_sec=excluded.duration_sec,
                    failure_reason=excluded.failure_reason,
                    visible_output=excluded.visible_output,
                    hidden_output=excluded.hidden_output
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
                    result.estimated_cost_cny,
                    result.duration_sec,
                    result.failure_reason,
                    result.visible_output,
                    result.hidden_output,
                ),
            )
        out_path = self.runs_dir / f"{result.run_id}.eval.json"
        out_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        return out_path

    def load_run_row(self, run_id: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            return dict(row) if row else None

    def load_steps(self, run_id: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM steps WHERE run_id = ? ORDER BY step_index ASC",
                (run_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def load_eval_row(self, run_id: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM eval_results WHERE run_id = ?", (run_id,)).fetchone()
            return dict(row) if row else None
