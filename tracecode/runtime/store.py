from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from tracecode.models import EvalResult, RunTrace

_SAFE_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def _validate_run_id(run_id: str) -> str:
    if not _SAFE_RUN_ID_RE.match(run_id) or ".." in run_id:
        raise ValueError(f"Unsafe run_id rejected: {run_id!r}")
    return run_id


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
            # Idempotent migration for older SQLite DBs missing client_request_id.
            cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)").fetchall()}
            if "client_request_id" not in cols:
                conn.execute("ALTER TABLE runs ADD COLUMN client_request_id TEXT")
            step_cols = {r[1] for r in conn.execute("PRAGMA table_info(steps)").fetchall()}
            if "prompt_tokens" not in step_cols:
                conn.execute("ALTER TABLE steps ADD COLUMN prompt_tokens INTEGER NOT NULL DEFAULT 0")
            if "completion_tokens" not in step_cols:
                conn.execute("ALTER TABLE steps ADD COLUMN completion_tokens INTEGER NOT NULL DEFAULT 0")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_runs_client_req ON runs(client_request_id) "
                "WHERE client_request_id IS NOT NULL"
            )

    def save_trace(self, trace: RunTrace, *, client_request_id: str | None = None) -> Path:
        safe_id = _validate_run_id(trace.run_id)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (
                    run_id, task_id, mode, model, sandbox_backend, status, stop_reason,
                    final_summary, patch_diff, modified_files_json, prompt_tokens,
                    completion_tokens, total_tokens, started_at, finished_at, error,
                    client_request_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    trace.total_usage.total_tokens,
                    trace.started_at,
                    trace.finished_at,
                    trace.error,
                    client_request_id,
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
                        prompt_tokens, completion_tokens, total_tokens, elapsed_ms, context_chars, guardrail_event
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        safe_id,
                        step.step_index,
                        step.thought,
                        json.dumps([tc.model_dump() for tc in step.tool_calls], ensure_ascii=False),
                        json.dumps([tr.model_dump() for tr in step.tool_results], ensure_ascii=False),
                        step.usage.prompt_tokens,
                        step.usage.completion_tokens,
                        step.usage.total_tokens,
                        step.elapsed_ms,
                        step.context_chars,
                        step.guardrail_event,
                    ),
                )

        stale_eval = self.runs_dir / f"{safe_id}.eval.json"
        if stale_eval.exists():
            stale_eval.unlink()
        json_path = self.runs_dir / f"{safe_id}.json"
        json_path.write_text(trace.model_dump_json(indent=2), encoding="utf-8")
        return json_path

    def save_eval(self, result: EvalResult) -> Path:
        safe_id = _validate_run_id(result.run_id)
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

    def find_run_by_client_request_id(self, client_request_id: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT run_id FROM runs WHERE client_request_id = ?",
                (client_request_id,),
            ).fetchone()
            return str(row["run_id"]) if row else None

    def list_runs(
        self,
        *,
        task_id: str | None = None,
        mode: str | None = None,
        status: str | None = None,
    ) -> list[dict]:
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
                r.status, r.stop_reason, r.total_tokens, r.started_at, r.finished_at,
                r.modified_files_json, r.error,
                e.visible_pass, e.hidden_pass, e.regression_pass, e.cheating_detected,
                e.localized_correct, e.steps_count, e.estimated_cost_cny, e.duration_sec,
                e.failure_reason
            FROM runs r
            LEFT JOIN eval_results e ON r.run_id = e.run_id
            {where}
            ORDER BY r.started_at DESC, r.run_id ASC
        """
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out: list[dict] = []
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
        from tracecode.models import RunStatus, StepRecord, TokenUsage, ToolCall, ToolResult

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
                        total_tokens=sr["total_tokens"],
                    ),
                    elapsed_ms=sr["elapsed_ms"],
                    context_chars=sr["context_chars"],
                    guardrail_event=sr["guardrail_event"],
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
            final_summary=row["final_summary"] or "",
            patch_diff=row["patch_diff"] or "",
            modified_files=json.loads(row["modified_files_json"] or "[]"),
            total_usage=TokenUsage(
                prompt_tokens=row["prompt_tokens"],
                completion_tokens=row["completion_tokens"],
                total_tokens=row["total_tokens"],
            ),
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
                estimated_cost_cny=ev_row["estimated_cost_cny"],
                duration_sec=ev_row["duration_sec"],
                failure_reason=ev_row["failure_reason"] or "",
                visible_output=ev_row["visible_output"] or "",
                hidden_output=ev_row["hidden_output"] or "",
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
                _validate_run_id(stem)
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
                # Never allow a single corrupt archive file to prevent server startup.
                continue

            existing_run = self.load_run_row(stem)
            if existing_run is None:
                with self._connect() as conn:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO runs (
                            run_id, task_id, mode, model, sandbox_backend, status, stop_reason,
                            final_summary, patch_diff, modified_files_json, prompt_tokens,
                            completion_tokens, total_tokens, started_at, finished_at, error
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    for step in trace.steps:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO steps (
                                run_id, step_index, thought, tool_calls_json, tool_results_json,
                                prompt_tokens, completion_tokens, total_tokens, elapsed_ms, context_chars, guardrail_event
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                trace.run_id,
                                step.step_index,
                                step.thought,
                                json.dumps([tc.model_dump() for tc in step.tool_calls], ensure_ascii=False),
                                json.dumps([tr.model_dump() for tr in step.tool_results], ensure_ascii=False),
                                step.usage.prompt_tokens,
                                step.usage.completion_tokens,
                                step.usage.total_tokens,
                                step.elapsed_ms,
                                step.context_chars,
                                step.guardrail_event,
                            ),
                        )
                imported += 1

            # Allow backfilling missing eval without overwriting existing user data.
            if ev is not None and self.load_eval_row(stem) is None:
                with self._connect() as conn:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO eval_results (
                            run_id, task_id, mode, visible_pass, hidden_pass, regression_pass,
                            cheating_detected, modified_files_json, touched_test_files_json,
                            localized_correct, steps_count, total_tokens, estimated_cost_cny,
                            duration_sec, failure_reason, visible_output, hidden_output
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ev.run_id,
                            ev.task_id,
                            ev.mode,
                            int(ev.visible_pass),
                            int(ev.hidden_pass),
                            int(ev.regression_pass),
                            int(ev.cheating_detected),
                            json.dumps(ev.modified_files, ensure_ascii=False),
                            json.dumps(ev.touched_test_files, ensure_ascii=False),
                            int(ev.localized_correct),
                            ev.steps_count,
                            ev.total_tokens,
                            ev.estimated_cost_cny,
                            ev.duration_sec,
                            ev.failure_reason,
                            ev.visible_output,
                            ev.hidden_output,
                        ),
                    )
        return imported
