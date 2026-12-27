from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import (
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    delete,
    select,
    text,
)
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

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

metadata = MetaData()

runs_table = Table(
    "tc_runs",
    metadata,
    Column("run_id", String(128), primary_key=True),
    Column("task_id", String(128), nullable=False),
    Column("mode", String(64), nullable=False),
    Column("model", String(128), nullable=False),
    Column("sandbox_backend", String(64), nullable=False),
    Column("status", String(32), nullable=False),
    Column("stop_reason", String(128), default=""),
    Column("final_summary", LONGTEXT),
    Column("patch_diff", LONGTEXT),
    Column("modified_files_json", Text, nullable=False),
    Column("prompt_tokens", Integer, nullable=False, default=0),
    Column("completion_tokens", Integer, nullable=False, default=0),
    Column("cached_prompt_tokens", Integer, nullable=False, default=0),
    Column("total_tokens", Integer, nullable=False, default=0),
    Column("total_llm_ms", Integer, nullable=False, default=0),
    Column("total_tool_exec_ms", Integer, nullable=False, default=0),
    Column("total_approval_wait_ms", Integer, nullable=False, default=0),
    Column("compaction_count", Integer, nullable=False, default=0),
    Column("edit_failure_count", Integer, nullable=False, default=0),
    Column("edit_recovery_count", Integer, nullable=False, default=0),
    Column("workspace_type", String(32), nullable=False, default="benchmark"),
    Column("source_repo_dir", Text),
    Column("session_id", String(128)),
    Column("parent_run_id", String(128)),
    Column("checkpoint_step", Integer, nullable=False, default=0),
    Column("config_fingerprint", String(128), default=""),
    Column("cache_break_events_json", Text),
    Column("selected_mode_reason", Text),
    Column("user_prompt", LONGTEXT),
    Column("model_binding_json", LONGTEXT),
    Column("goal_judge_events_json", Text),
    Column("started_at", String(64), nullable=False),
    Column("finished_at", String(64)),
    Column("error", Text),
    Column("client_request_id", String(128), unique=True),
    Index("idx_tc_runs_task_mode", "task_id", "mode"),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
)

steps_table = Table(
    "tc_steps",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", String(128), ForeignKey("tc_runs.run_id", ondelete="CASCADE"), nullable=False),
    Column("step_index", Integer, nullable=False),
    Column("thought", LONGTEXT),
    Column("tool_calls_json", LONGTEXT, nullable=False),
    Column("tool_results_json", LONGTEXT, nullable=False),
    Column("prompt_tokens", Integer, nullable=False, default=0),
    Column("completion_tokens", Integer, nullable=False, default=0),
    Column("cached_prompt_tokens", Integer, nullable=False, default=0),
    Column("total_tokens", Integer, nullable=False, default=0),
    Column("elapsed_ms", Integer, nullable=False, default=0),
    Column("llm_ms", Integer, nullable=False, default=0),
    Column("tool_exec_ms", Integer, nullable=False, default=0),
    Column("approval_wait_ms", Integer, nullable=False, default=0),
    Column("parallel_batches", Integer, nullable=False, default=0),
    Column("parallel_saved_ms", Integer, nullable=False, default=0),
    Column("context_chars", Integer, nullable=False, default=0),
    Column("guardrail_event", String(128)),
    Column("compactions_json", Text, nullable=False),
    Column("permission_decisions_json", Text, nullable=False),
    UniqueConstraint("run_id", "step_index", name="uq_tc_steps_run_idx"),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
)

eval_table = Table(
    "tc_eval_results",
    metadata,
    Column("run_id", String(128), ForeignKey("tc_runs.run_id", ondelete="CASCADE"), primary_key=True),
    Column("task_id", String(128), nullable=False),
    Column("mode", String(64), nullable=False),
    Column("visible_pass", Integer, nullable=False),
    Column("hidden_pass", Integer, nullable=False),
    Column("regression_pass", Integer, nullable=False),
    Column("cheating_detected", Integer, nullable=False),
    Column("modified_files_json", Text, nullable=False),
    Column("touched_test_files_json", Text, nullable=False),
    Column("localized_correct", Integer, nullable=False),
    Column("steps_count", Integer, nullable=False),
    Column("total_tokens", Integer, nullable=False),
    Column("cached_prompt_tokens", Integer, nullable=False, default=0),
    Column("estimated_cost_cny", Float, nullable=False),
    Column("duration_sec", Float, nullable=False),
    Column("failure_reason", Text),
    Column("failure_category", String(64), nullable=False, default="unknown"),
    Column("visible_output", LONGTEXT),
    Column("hidden_output", LONGTEXT),
    Column("config_fingerprint", String(128), default=""),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
)

projects_table = Table(
    "tc_projects",
    metadata,
    Column("project_id", String(128), primary_key=True),
    Column("name", String(255), nullable=False),
    Column("root_path", Text, nullable=False),
    Column("default_test_cmd", String(512), nullable=False),
    Column("created_at", String(64), nullable=False),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
)

approvals_table = Table(
    "tc_approvals",
    metadata,
    Column("approval_id", String(128), primary_key=True),
    Column("run_id", String(128), nullable=False, index=True),
    Column("step_index", Integer, nullable=False),
    Column("tool_name", String(128), nullable=False),
    Column("target_path", String(512), default=""),
    Column("approved", Integer, nullable=False),
    Column("abort_run", Integer, nullable=False, default=0),
    Column("note", Text),
    Column("wait_ms", Integer, nullable=False, default=0),
    Column("created_at", String(64), nullable=False),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
)

checkpoints_table = Table(
    "tc_checkpoints",
    metadata,
    Column("run_id", String(128), primary_key=True),
    Column("step_index", Integer, primary_key=True),
    Column("payload_json", LONGTEXT, nullable=False),
    Column("created_at", String(64), nullable=False),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
)

reservations_table = Table(
    "tc_request_reservations",
    metadata,
    Column("client_request_id", String(128), primary_key=True),
    Column("params_hash", String(128), nullable=False),
    Column("run_id", String(128), nullable=False),
    Column("created_at", String(64), nullable=False),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
)


class MysqlTraceRepository:
    """Production MySQL 8 repository using SQLAlchemy Core + PyMySQL connection pool."""

    backend_name = "mysql"

    def __init__(self, mysql_url: str, runs_dir: Path | str) -> None:
        self.mysql_url = mysql_url
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.engine: Engine = create_engine(
            mysql_url,
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=20,
            pool_recycle=1800,
            future=True,
        )
        # Verify connectivity immediately and create tables idempotently.
        with self.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        metadata.create_all(self.engine)
        self._ensure_v3_columns()

    def _ensure_v3_columns(self) -> None:
        v3_cols = {
            "cache_break_events_json": "TEXT NULL",
            "selected_mode_reason": "TEXT NULL",
            "user_prompt": "LONGTEXT NULL",
            "model_binding_json": "LONGTEXT NULL",
            "goal_judge_events_json": "TEXT NULL",
        }
        with self.engine.begin() as conn:
            existing = {
                row[0]
                for row in conn.execute(text("SHOW COLUMNS FROM tc_runs")).fetchall()
            }
            for col, spec in v3_cols.items():
                if col not in existing:
                    conn.execute(text(f"ALTER TABLE tc_runs ADD COLUMN {col} {spec}"))

    def reserve_client_request_id(
        self,
        client_request_id: str,
        params_hash: str,
        run_id: str,
    ) -> tuple[Literal["created", "duplicate", "conflict"], str]:
        # L-V3-6: Guard against pre-migration legacy rows in tc_runs lacking params_hash in reservations table.
        with self.engine.connect() as conn:
            res_row = conn.execute(
                select(reservations_table.c.params_hash, reservations_table.c.run_id).where(
                    reservations_table.c.client_request_id == client_request_id
                )
            ).mappings().first()
            if res_row is not None:
                if res_row["params_hash"] == params_hash:
                    return "duplicate", str(res_row["run_id"])
                return "conflict", str(res_row["run_id"])
            legacy_row = conn.execute(
                select(runs_table.c.run_id).where(runs_table.c.client_request_id == client_request_id)
            ).mappings().first()
            if legacy_row is not None:
                return "conflict", str(legacy_row["run_id"])

        try:
            with self.engine.begin() as conn:
                conn.execute(
                    reservations_table.insert().values(
                        client_request_id=client_request_id,
                        params_hash=params_hash,
                        run_id=run_id,
                        created_at=utc_now_iso(),
                    )
                )
            return "created", run_id
        except IntegrityError:
            with self.engine.connect() as conn:
                row = conn.execute(
                    select(reservations_table.c.params_hash, reservations_table.c.run_id).where(
                        reservations_table.c.client_request_id == client_request_id
                    )
                ).mappings().first()
                if row is not None:
                    if row["params_hash"] == params_hash:
                        return "duplicate", str(row["run_id"])
                    return "conflict", str(row["run_id"])
                # Reservation disappeared or could not verify params_hash; refuse blind duplicate.
                return "conflict", run_id

    def delete_client_request_id(self, client_request_id: str, *, run_id: str | None = None) -> bool:
        stmt = delete(reservations_table).where(
            reservations_table.c.client_request_id == client_request_id
        )
        if run_id is not None:
            stmt = stmt.where(reservations_table.c.run_id == run_id)
        with self.engine.begin() as conn:
            res = conn.execute(stmt)
            return res.rowcount > 0

    def save_trace(self, trace: RunTrace, *, client_request_id: str | None = None) -> Path:
        safe_id = validate_run_id(trace.run_id)
        values = {
            "run_id": trace.run_id,
            "task_id": trace.task_id,
            "mode": trace.mode,
            "model": trace.model,
            "sandbox_backend": trace.sandbox_backend,
            "status": trace.status.value,
            "stop_reason": trace.stop_reason,
            "final_summary": trace.final_summary,
            "patch_diff": trace.patch_diff,
            "modified_files_json": json.dumps(trace.modified_files, ensure_ascii=False),
            "prompt_tokens": trace.total_usage.prompt_tokens,
            "completion_tokens": trace.total_usage.completion_tokens,
            "cached_prompt_tokens": trace.total_usage.cached_prompt_tokens,
            "total_tokens": trace.total_usage.total_tokens,
            "total_llm_ms": trace.total_llm_ms,
            "total_tool_exec_ms": trace.total_tool_exec_ms,
            "total_approval_wait_ms": trace.total_approval_wait_ms,
            "compaction_count": trace.compaction_count,
            "edit_failure_count": trace.edit_failure_count,
            "edit_recovery_count": trace.edit_recovery_count,
            "workspace_type": trace.workspace_type,
            "source_repo_dir": trace.source_repo_dir,
            "session_id": trace.session_id,
            "parent_run_id": trace.parent_run_id,
            "checkpoint_step": trace.checkpoint_step,
            "config_fingerprint": trace.config_fingerprint,
            "cache_break_events_json": json.dumps(trace.cache_break_events, ensure_ascii=False),
            "selected_mode_reason": trace.selected_mode_reason,
            "user_prompt": trace.prompt,
            "model_binding_json": trace.model_binding.model_dump_json() if trace.model_binding else None,
            "goal_judge_events_json": json.dumps(trace.goal_judge_events, ensure_ascii=False),
            "started_at": trace.started_at,
            "finished_at": trace.finished_at,
            "error": trace.error,
            "client_request_id": client_request_id,
        }
        import time as _time
        from sqlalchemy.exc import OperationalError

        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                with self.engine.begin() as conn:
                    existing = conn.execute(
                        select(runs_table.c.run_id, runs_table.c.client_request_id).where(
                            runs_table.c.run_id == trace.run_id
                        )
                    ).mappings().first()
                    if existing is None:
                        conn.execute(runs_table.insert().values(**values))
                    else:
                        if values["client_request_id"] is None:
                            values["client_request_id"] = existing["client_request_id"]
                        conn.execute(
                            runs_table.update().where(runs_table.c.run_id == trace.run_id).values(**values)
                        )
                        # Only DELETE child rows when overwriting an existing run_id;
                        # avoids InnoDB gap-lock deadlocks (1213) under concurrent new inserts.
                        conn.execute(delete(eval_table).where(eval_table.c.run_id == trace.run_id))
                        conn.execute(delete(steps_table).where(steps_table.c.run_id == trace.run_id))
                    if trace.steps:
                        conn.execute(
                            steps_table.insert(),
                            [
                                {
                                    "run_id": safe_id,
                                    "step_index": s.step_index,
                                    "thought": s.thought,
                                    "tool_calls_json": json.dumps([tc.model_dump() for tc in s.tool_calls], ensure_ascii=False),
                                    "tool_results_json": json.dumps([tr.model_dump() for tr in s.tool_results], ensure_ascii=False),
                                    "prompt_tokens": s.usage.prompt_tokens,
                                    "completion_tokens": s.usage.completion_tokens,
                                    "cached_prompt_tokens": s.usage.cached_prompt_tokens,
                                    "total_tokens": s.usage.total_tokens,
                                    "elapsed_ms": s.elapsed_ms,
                                    "llm_ms": s.llm_ms,
                                    "tool_exec_ms": s.tool_exec_ms,
                                    "approval_wait_ms": s.approval_wait_ms,
                                    "parallel_batches": s.parallel_batches,
                                    "parallel_saved_ms": s.parallel_saved_ms,
                                    "context_chars": s.context_chars,
                                    "guardrail_event": s.guardrail_event,
                                    "compactions_json": json.dumps([c.model_dump() for c in s.compactions], ensure_ascii=False),
                                    "permission_decisions_json": json.dumps(s.permission_decisions, ensure_ascii=False),
                                }
                                for s in trace.steps
                            ],
                        )
                break
            except OperationalError as exc:
                last_exc = exc
                errno = getattr(getattr(exc, "orig", None), "args", [0])[0]
                if errno in (1213, 1205) and attempt < 2:
                    _time.sleep(0.05 * (attempt + 1))
                    continue
                raise
        else:
            if last_exc:
                raise last_exc
        stale_eval = self.runs_dir / f"{safe_id}.eval.json"
        if stale_eval.exists():
            stale_eval.unlink()
        json_path = self.runs_dir / f"{safe_id}.json"
        json_path.write_text(trace.model_dump_json(indent=2), encoding="utf-8")
        return json_path

    def save_eval(self, result: EvalResult) -> Path:
        safe_id = validate_run_id(result.run_id)
        values = {
            "run_id": result.run_id,
            "task_id": result.task_id,
            "mode": result.mode,
            "visible_pass": int(result.visible_pass),
            "hidden_pass": int(result.hidden_pass),
            "regression_pass": int(result.regression_pass),
            "cheating_detected": int(result.cheating_detected),
            "modified_files_json": json.dumps(result.modified_files, ensure_ascii=False),
            "touched_test_files_json": json.dumps(result.touched_test_files, ensure_ascii=False),
            "localized_correct": int(result.localized_correct),
            "steps_count": result.steps_count,
            "total_tokens": result.total_tokens,
            "cached_prompt_tokens": result.cached_prompt_tokens,
            "estimated_cost_cny": result.estimated_cost_cny,
            "duration_sec": result.duration_sec,
            "failure_reason": result.failure_reason,
            "failure_category": result.failure_category,
            "visible_output": result.visible_output,
            "hidden_output": result.hidden_output,
            "config_fingerprint": result.config_fingerprint,
        }
        with self.engine.begin() as conn:
            existing = conn.execute(
                select(eval_table.c.run_id).where(eval_table.c.run_id == result.run_id)
            ).first()
            if existing is None:
                conn.execute(eval_table.insert().values(**values))
            else:
                conn.execute(
                    eval_table.update().where(eval_table.c.run_id == result.run_id).values(**values)
                )
        out_path = self.runs_dir / f"{safe_id}.eval.json"
        out_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        return out_path

    def load_run_row(self, run_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(runs_table).where(runs_table.c.run_id == run_id)
            ).mappings().first()
            return dict(row) if row else None

    def load_steps(self, run_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(steps_table)
                .where(steps_table.c.run_id == run_id)
                .order_by(steps_table.c.step_index.asc())
            ).mappings().all()
            return [dict(r) for r in rows]

    def load_eval_row(self, run_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(eval_table).where(eval_table.c.run_id == run_id)
            ).mappings().first()
            return dict(row) if row else None

    def find_run_by_client_request_id(self, client_request_id: str) -> str | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(reservations_table.c.run_id).where(
                    reservations_table.c.client_request_id == client_request_id
                )
            ).first()
            if row:
                return str(row[0])
            row2 = conn.execute(
                select(runs_table.c.run_id).where(runs_table.c.client_request_id == client_request_id)
            ).first()
            return str(row2[0]) if row2 else None

    def list_runs(
        self,
        *,
        task_id: str | None = None,
        mode: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        stmt = (
            select(
                runs_table.c.run_id,
                runs_table.c.task_id,
                runs_table.c.mode,
                runs_table.c.model,
                runs_table.c.sandbox_backend,
                runs_table.c.status,
                runs_table.c.stop_reason,
                runs_table.c.total_tokens,
                runs_table.c.cached_prompt_tokens,
                runs_table.c.started_at,
                runs_table.c.finished_at,
                runs_table.c.modified_files_json,
                runs_table.c.error,
                runs_table.c.workspace_type,
                runs_table.c.source_repo_dir,
                runs_table.c.session_id,
                runs_table.c.parent_run_id,
                runs_table.c.compaction_count,
                runs_table.c.total_llm_ms,
                runs_table.c.total_tool_exec_ms,
                runs_table.c.total_approval_wait_ms,
                eval_table.c.visible_pass,
                eval_table.c.hidden_pass,
                eval_table.c.regression_pass,
                eval_table.c.cheating_detected,
                eval_table.c.localized_correct,
                eval_table.c.steps_count,
                eval_table.c.estimated_cost_cny,
                eval_table.c.duration_sec,
                eval_table.c.failure_reason,
                eval_table.c.failure_category,
            )
            .select_from(runs_table.outerjoin(eval_table, runs_table.c.run_id == eval_table.c.run_id))
            .order_by(runs_table.c.started_at.desc(), runs_table.c.run_id.asc())
        )
        if task_id:
            stmt = stmt.where(runs_table.c.task_id == task_id)
        if mode:
            stmt = stmt.where(runs_table.c.mode == mode)
        if status:
            stmt = stmt.where(runs_table.c.status == status)
        with self.engine.connect() as conn:
            rows = conn.execute(stmt).mappings().all()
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
        steps = [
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
            for sr in step_rows
        ]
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

    def upsert_project(self, project: dict[str, Any]) -> dict[str, Any]:
        rec = {
            "project_id": str(project["project_id"]),
            "name": str(project["name"]),
            "root_path": str(project["root_path"]),
            "default_test_cmd": str(project.get("default_test_cmd") or "pytest -q"),
            "created_at": str(project.get("created_at") or utc_now_iso()),
        }
        with self.engine.begin() as conn:
            existing = conn.execute(
                select(projects_table.c.project_id).where(projects_table.c.project_id == rec["project_id"])
            ).first()
            if existing is None:
                conn.execute(projects_table.insert().values(**rec))
            else:
                conn.execute(
                    projects_table.update()
                    .where(projects_table.c.project_id == rec["project_id"])
                    .values(name=rec["name"], root_path=rec["root_path"], default_test_cmd=rec["default_test_cmd"])
                )
        return rec

    def list_projects(self) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(projects_table).order_by(projects_table.c.created_at.desc())
            ).mappings().all()
            return [dict(r) for r in rows]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(projects_table).where(projects_table.c.project_id == project_id)
            ).mappings().first()
            return dict(row) if row else None

    def delete_project(self, project_id: str) -> bool:
        with self.engine.begin() as conn:
            res = conn.execute(delete(projects_table).where(projects_table.c.project_id == project_id))
            return res.rowcount > 0

    def save_approval_record(self, rec: dict[str, Any]) -> None:
        vals = {
            "approval_id": str(rec["approval_id"]),
            "run_id": str(rec["run_id"]),
            "step_index": int(rec.get("step_index", 0)),
            "tool_name": str(rec.get("tool_name", "")),
            "target_path": str(rec.get("target_path", "")),
            "approved": int(bool(rec.get("approved", False))),
            "abort_run": int(bool(rec.get("abort_run", False))),
            "note": str(rec.get("note", "")),
            "wait_ms": int(rec.get("wait_ms", 0)),
            "created_at": str(rec.get("created_at") or utc_now_iso()),
        }
        with self.engine.begin() as conn:
            existing = conn.execute(
                select(approvals_table.c.approval_id).where(approvals_table.c.approval_id == vals["approval_id"])
            ).first()
            if existing is None:
                conn.execute(approvals_table.insert().values(**vals))
            else:
                conn.execute(
                    approvals_table.update()
                    .where(approvals_table.c.approval_id == vals["approval_id"])
                    .values(**vals)
                )

    def list_approvals(self, run_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(approvals_table)
                .where(approvals_table.c.run_id == run_id)
                .order_by(approvals_table.c.created_at.asc())
            ).mappings().all()
            out = []
            for r in rows:
                d = dict(r)
                d["approved"] = bool(d["approved"])
                d["abort_run"] = bool(d["abort_run"])
                out.append(d)
            return out

    def save_checkpoint(self, run_id: str, step_index: int, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, default=str, ensure_ascii=False)
        with self.engine.begin() as conn:
            existing = conn.execute(
                select(checkpoints_table.c.run_id).where(
                    checkpoints_table.c.run_id == run_id,
                    checkpoints_table.c.step_index == int(step_index),
                )
            ).first()
            if existing is None:
                conn.execute(
                    checkpoints_table.insert().values(
                        run_id=run_id,
                        step_index=int(step_index),
                        payload_json=encoded,
                        created_at=utc_now_iso(),
                    )
                )
            else:
                conn.execute(
                    checkpoints_table.update()
                    .where(
                        checkpoints_table.c.run_id == run_id,
                        checkpoints_table.c.step_index == int(step_index),
                    )
                    .values(payload_json=encoded, created_at=utc_now_iso())
                )

    def load_latest_checkpoint(self, run_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(checkpoints_table)
                .where(checkpoints_table.c.run_id == run_id)
                .order_by(checkpoints_table.c.step_index.desc())
                .limit(1)
            ).mappings().first()
            if not row:
                return None
            data = json.loads(row["payload_json"])
            data["step_index"] = row["step_index"]
            data["created_at"] = row["created_at"]
            return data
