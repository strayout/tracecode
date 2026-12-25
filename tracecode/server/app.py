from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from tracecode.config import PROJECT_ROOT, Settings, load_settings
from tracecode.models import ApprovalDecision
from tracecode.runtime.store import TraceStore
from tracecode.server.manager import VALID_MODES, RunManager


class StartRunRequest(BaseModel):
    task_id: str
    mode: str = Field(default="mock_honest")
    require_approval: bool = False
    backend: str | None = None
    client_request_id: str | None = None


class ApproveRequest(BaseModel):
    approved: bool
    note: str = ""
    abort_run: bool = False
    approval_id: str | None = None


def _count_task_stats(task_dir: Path) -> tuple[int, int]:
    repo = task_dir / "repo"
    py_files = [
        p for p in repo.rglob("*.py")
        if "tests" not in p.relative_to(repo).parts and "__pycache__" not in p.parts
    ]
    loc = sum(len(p.read_text(encoding="utf-8").splitlines()) for p in py_files)
    return len(py_files), loc


def create_app(
    *,
    settings: Settings | None = None,
    results_dir: Path | str | None = None,
    demo_dir: Path | str | None = None,
    static_dir: Path | str | None = None,
    allow_backend_override: bool = False,
) -> FastAPI:
    cfg = settings or load_settings()
    store = TraceStore(cfg.db_path, cfg.runs_dir)
    tasks_dir = PROJECT_ROOT / "benchmarks" / "tasks"
    res_dir = Path(results_dir) if results_dir is not None else PROJECT_ROOT / "benchmarks" / "results" / "slice2"
    d_dir = Path(demo_dir) if demo_dir is not None else PROJECT_ROOT / "benchmarks" / "results" / "slice2_demos"
    dist_dir = Path(static_dir) if static_dir is not None else PROJECT_ROOT / "web" / "dist"

    # Idempotently seed archived Slice 2 runs & demo anti-cheat run into SQLite.
    store.seed_from_results_dir(res_dir / "runs")
    store.seed_from_results_dir(d_dir)

    manager = RunManager(cfg, store, tasks_dir, allow_backend_override=allow_backend_override)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        manager.shutdown()

    app = FastAPI(title="TraceCode Control Plane", version="0.3.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:8799",
            "http://localhost:8799",
        ],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.store = store
    app.state.manager = manager
    app.state.settings = cfg

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "model": cfg.model,
            "sandbox_backend": cfg.sandbox_backend,
            "relay_configured": bool(cfg.openai_api_key and not cfg.openai_api_key.startswith("sk-your-")),
        }

    @app.get("/api/tasks")
    def list_tasks() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for spec in manager.list_tasks():
            src_files, src_loc = _count_task_stats(Path(spec.repo_dir).parent)
            out.append(
                {
                    "task_id": spec.task_id,
                    "title": spec.title,
                    "description": spec.description,
                    "category": spec.category,
                    "difficulty": spec.difficulty,
                    "target_files": spec.target_files,
                    "visible_tests": spec.visible_tests,
                    "source_file_count": src_files,
                    "source_loc": src_loc,
                    "allow_test_edits_in_sandbox": spec.allow_test_edits_in_sandbox,
                }
            )
        return out

    @app.get("/api/summary")
    def get_summary() -> dict[str, Any]:
        summary_file = res_dir / "summary.json"
        if not summary_file.is_file():
            raise HTTPException(status_code=404, detail="Benchmark summary.json not found.")
        return json.loads(summary_file.read_text(encoding="utf-8"))

    @app.get("/api/runs")
    def list_runs(
        task_id: str | None = Query(default=None),
        mode: str | None = Query(default=None),
        status: str | None = Query(default=None),
    ) -> list[dict[str, Any]]:
        return store.list_runs(task_id=task_id, mode=mode, status=status)

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, Any]:
        live = manager.get_live_state(run_id)
        if live is not None:
            with live.lock:
                pending = live.pending_approval.model_dump() if live.pending_approval else None
                live_status = live.status.value
                live_finished = live.finished
                live_trace = live.trace.model_dump() if live.trace else None
                live_eval = live.eval_result.model_dump() if live.eval_result else None
            if live_trace is not None:
                return {
                    "trace": live_trace,
                    "eval": live_eval,
                    "pending_approval": pending,
                    "is_live": not live_finished,
                }
            # Still executing before persistence
            return {
                "trace": {
                    "run_id": run_id,
                    "task_id": live.task_id,
                    "mode": live.mode,
                    "status": live_status,
                    "steps": [],
                    "modified_files": [],
                    "patch_diff": "",
                },
                "eval": None,
                "pending_approval": pending,
                "is_live": True,
            }

        loaded = store.load_full_run(run_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        trace, ev = loaded
        return {
            "trace": trace.model_dump(),
            "eval": ev.model_dump() if ev else None,
            "pending_approval": None,
            "is_live": False,
        }

    @app.post("/api/runs")
    def start_run(body: StartRunRequest) -> JSONResponse:
        if body.mode not in VALID_MODES:
            raise HTTPException(status_code=400, detail=f"Unsupported mode: {body.mode}")
        try:
            run_id, deduplicated = manager.start_run(
                body.task_id,
                body.mode,
                require_approval=body.require_approval,
                backend=body.backend,
                client_request_id=body.client_request_id,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return JSONResponse(
            status_code=200 if deduplicated else 201,
            content={"run_id": run_id, "deduplicated": deduplicated, "status": "accepted"},
        )

    @app.get("/api/runs/{run_id}/stream")
    async def stream_run(run_id: str):
        live = manager.get_live_state(run_id)
        if live is None:
            loaded = store.load_full_run(run_id)
            if loaded is None:
                raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
            trace, ev = loaded

            async def replay_completed():
                payload = {"type": "replay_full", "run_id": run_id, "trace": trace.model_dump(), "eval": ev.model_dump() if ev else None}
                yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                end_ev = {"type": "stream_end", "run_id": run_id, "status": trace.status.value, "stop_reason": trace.stop_reason}
                yield f"data: {json.dumps(end_ev, ensure_ascii=False)}\n\n"

            return StreamingResponse(
                replay_completed(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        loop = asyncio.get_running_loop()

        async def event_gen():
            async for ev in manager.subscribe(run_id, loop):
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/runs/{run_id}/approve")
    def approve_run(run_id: str, body: ApproveRequest) -> dict[str, Any]:
        decision = ApprovalDecision(approved=body.approved, note=body.note, abort_run=body.abort_run)
        try:
            return manager.resolve_approval(run_id, decision, approval_id=body.approval_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    # Serve built Vite single-file frontend if available.
    if dist_dir.is_dir() and (dist_dir / "index.html").is_file():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/")
        def serve_index():
            return FileResponse(dist_dir / "index.html")
    else:
        @app.get("/")
        def serve_fallback() -> dict[str, str]:
            return {"message": "TraceCode API running. Build web/dist/index.html to view console."}

    return app
