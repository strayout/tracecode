from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from tracecode.config import PROJECT_ROOT, Settings, load_settings
from tracecode.mcp import McpManager
from tracecode.models import ApprovalDecision
from tracecode.runtime.permissions import PermissionMode
from tracecode.runtime.workspace import WorkspaceService
from tracecode.server.event_bus import create_event_bus
from tracecode.server.manager import VALID_MODES, RequestConflictError, RunManager
from tracecode.storage import create_repository


class StartRunRequest(BaseModel):
    task_id: str
    mode: str = Field(default="mock_honest")
    require_approval: bool = False
    permission_mode: PermissionMode = "default"
    backend: str | None = None
    client_request_id: str | None = None


class StartWorkspaceRunRequest(BaseModel):
    project_id: str
    prompt: str
    test_cmd: str | None = None
    mode: str = "text"
    permission_mode: PermissionMode = "accept_edits"
    require_approval: bool = False
    backend: str | None = None
    follow_up_from_run_id: str | None = None
    session_id: str | None = None
    client_request_id: str | None = None


class CreateProjectRequest(BaseModel):
    root_path: str
    name: str | None = None
    default_test_cmd: str = "pytest -q"


class ApproveRequest(BaseModel):
    approved: bool
    note: str = ""
    abort_run: bool = False
    approval_id: str | None = None


class ApplyRequest(BaseModel):
    target_root: str | None = None


class ResumeRequest(BaseModel):
    extra_steps: int = Field(default=6, ge=1, le=20)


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
    real_demo_dir: Path | str | None = None,
    static_dir: Path | str | None = None,
    allow_backend_override: bool = False,
    enable_mcp: bool = False,
) -> FastAPI:
    cfg = settings or load_settings()
    store = create_repository(cfg)
    event_bus = create_event_bus(cfg)
    tasks_dir = PROJECT_ROOT / "benchmarks" / "tasks"
    res_dir = Path(results_dir) if results_dir is not None else PROJECT_ROOT / "benchmarks" / "results" / "slice2"
    d_dir = Path(demo_dir) if demo_dir is not None else PROJECT_ROOT / "benchmarks" / "results" / "slice2_demos"
    dist_dir = Path(static_dir) if static_dir is not None else PROJECT_ROOT / "web" / "dist"

    # Seed archived runs & real-project demos idempotently.
    store.seed_from_results_dir(res_dir / "runs")
    store.seed_from_results_dir(d_dir)
    rd_dir = Path(real_demo_dir) if real_demo_dir is not None else PROJECT_ROOT / "benchmarks" / "results" / "real_project_demo"
    if rd_dir.is_dir():
        store.seed_from_results_dir(rd_dir)

    ws_service = WorkspaceService(store, cfg)
    ws_service.seed_default_projects()

    mcp_mgr = McpManager() if enable_mcp else None
    if mcp_mgr is not None:
        mcp_mgr.connect_from_config()

    manager = RunManager(
        cfg,
        store,
        tasks_dir,
        event_bus=event_bus,
        workspace_service=ws_service,
        mcp_manager=mcp_mgr,
        allow_backend_override=allow_backend_override,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        manager.shutdown()

    app = FastAPI(title="TraceCode Control Plane", version="2.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:8799",
            "http://localhost:8799",
            "http://tauri.localhost",
            "https://tauri.localhost",
            "tauri://localhost",
        ],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.store = store
    app.state.event_bus = event_bus
    app.state.manager = manager
    app.state.workspace_service = ws_service
    app.state.mcp_manager = mcp_mgr
    app.state.settings = cfg

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": "2.0.0",
            "model": cfg.model,
            "sandbox_backend": cfg.sandbox_backend,
            "storage_backend": store.backend_name,
            "event_bus": event_bus.bus_name,
            "relay_configured": bool(cfg.openai_api_key and not cfg.openai_api_key.startswith("sk-your-")),
            "mcp_status": mcp_mgr.get_status() if mcp_mgr is not None else {"connected_count": 0, "degraded_count": 0, "servers": []},
        }

    @app.get("/api/mcp/status")
    def mcp_status() -> dict[str, Any]:
        if mcp_mgr is None:
            return {"connected_count": 0, "degraded_count": 0, "servers": []}
        return mcp_mgr.get_status()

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

    @app.get("/api/projects")
    def list_projects() -> list[dict[str, Any]]:
        return ws_service.list_projects()

    @app.post("/api/projects", status_code=201)
    def create_project(body: CreateProjectRequest) -> dict[str, Any]:
        try:
            return ws_service.register_project(
                body.root_path,
                name=body.name,
                default_test_cmd=body.default_test_cmd,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/projects/{project_id}")
    def delete_project(project_id: str) -> dict[str, Any]:
        ok = store.delete_project(project_id)
        if not ok:
            raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")
        return {"deleted": True, "project_id": project_id}

    @app.get("/api/summary")
    def get_summary() -> dict[str, Any]:
        summary_file = res_dir / "summary.json"
        if not summary_file.is_file():
            raise HTTPException(status_code=404, detail="Benchmark summary.json not found.")
        return json.loads(summary_file.read_text(encoding="utf-8"))

    @app.get("/api/benchmarks/v2")
    def get_v2_summary() -> dict[str, Any]:
        p = PROJECT_ROOT / "benchmarks" / "results" / "v2_eval" / "summary.json"
        if not p.is_file():
            raise HTTPException(status_code=404, detail="v2_eval summary.json not found.")
        return json.loads(p.read_text(encoding="utf-8"))

    @app.get("/api/benchmarks/backend")
    def get_backend_stress() -> dict[str, Any]:
        p = PROJECT_ROOT / "benchmarks" / "results" / "backend_stress.json"
        if not p.is_file():
            raise HTTPException(status_code=404, detail="backend_stress.json not found.")
        return json.loads(p.read_text(encoding="utf-8"))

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
            return {
                "trace": {
                    "run_id": run_id,
                    "task_id": live.task_id,
                    "mode": live.mode,
                    "status": live_status,
                    "workspace_type": live.workspace_type,
                    "source_repo_dir": live.source_repo_dir,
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
                permission_mode=body.permission_mode,
                backend=body.backend,
                client_request_id=body.client_request_id,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RequestConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return JSONResponse(
            status_code=200 if deduplicated else 201,
            content={"run_id": run_id, "deduplicated": deduplicated, "status": "accepted"},
        )

    @app.post("/api/workspace/runs")
    def start_workspace_run(body: StartWorkspaceRunRequest) -> JSONResponse:
        try:
            run_id, deduplicated = manager.start_workspace_run(
                body.project_id,
                body.prompt,
                test_cmd=body.test_cmd,
                mode=body.mode,
                permission_mode=body.permission_mode,
                require_approval=body.require_approval,
                backend=body.backend,
                follow_up_from_run_id=body.follow_up_from_run_id,
                session_id=body.session_id,
                client_request_id=body.client_request_id,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RequestConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return JSONResponse(
            status_code=200 if deduplicated else 201,
            content={"run_id": run_id, "deduplicated": deduplicated, "status": "accepted"},
        )

    @app.post("/api/runs/{run_id}/stop")
    def stop_run(run_id: str) -> dict[str, Any]:
        try:
            return manager.stop_run(run_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/resume", status_code=201)
    def resume_run(run_id: str, body: ResumeRequest | None = None) -> dict[str, Any]:
        try:
            extra = body.extra_steps if body else 6
            new_id, _ = manager.resume_run(run_id, extra_steps=extra)
            return {"run_id": new_id, "resumed_from": run_id, "status": "accepted"}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    def _verify_target_root(run_id: str, target_root: str | None) -> str | None:
        if not target_root:
            return None
        loaded = store.load_full_run(run_id)
        if loaded is None:
            raise KeyError(f"Run not found: {run_id!r}")
        tr, _ = loaded
        req_root = Path(target_root).resolve()
        if tr.source_repo_dir:
            if req_root != Path(tr.source_repo_dir).resolve():
                raise HTTPException(
                    status_code=403,
                    detail="target_root must match the project root bound to this run.",
                )
        else:
            allowed = {Path(p["root_path"]).resolve() for p in ws_service.list_projects()}
            if req_root not in allowed:
                raise HTTPException(
                    status_code=403,
                    detail="target_root is not a registered TraceCode project.",
                )
        return str(req_root)

    @app.get("/api/runs/{run_id}/apply-preview")
    def apply_preview(run_id: str, target_root: str | None = Query(default=None)) -> dict[str, Any]:
        try:
            checked = _verify_target_root(run_id, target_root)
            return ws_service.preview_apply(run_id, target_root=checked)
        except HTTPException:
            raise
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/apply")
    def apply_run_patch(run_id: str, body: ApplyRequest | None = None) -> dict[str, Any]:
        try:
            checked = _verify_target_root(run_id, body.target_root if body else None)
            return ws_service.apply_patch_to_project(run_id, target_root=checked)
        except HTTPException:
            raise
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/rollback")
    def rollback_run_patch(run_id: str, body: ApplyRequest | None = None) -> dict[str, Any]:
        try:
            checked = _verify_target_root(run_id, body.target_root if body else None)
            return ws_service.rollback_patch(run_id, target_root=checked)
        except HTTPException:
            raise
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/runs/{run_id}/artifacts")
    def list_artifacts(run_id: str) -> list[dict[str, Any]]:
        return manager.compactor.list_artifacts(run_id)

    @app.get("/api/runs/{run_id}/artifacts/{artifact_id}")
    def read_artifact(
        run_id: str,
        artifact_id: str,
        start_line: int = Query(default=1, ge=1),
        end_line: int = Query(default=200, ge=1),
    ) -> dict[str, Any]:
        try:
            content = manager.compactor.read_artifact(run_id, artifact_id, start_line=start_line, end_line=end_line)
            return {"run_id": run_id, "artifact_id": artifact_id, "content": content}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/runs/{run_id}/stream")
    async def stream_run(
        run_id: str,
        last_event_id_q: str | None = Query(default=None, alias="last_event_id"),
        last_event_id_hdr: str | None = Header(default=None, alias="Last-Event-ID"),
    ):
        cursor = last_event_id_hdr or last_event_id_q
        live = manager.get_live_state(run_id)
        if live is None:
            has_redis_events = False
            if event_bus.bus_name == "redis":
                pending_after = await asyncio.to_thread(event_bus.read_events_since, run_id, cursor)
                has_redis_events = bool(pending_after)
                if not has_redis_events and cursor is not None:
                    loaded_check = store.load_full_run(run_id)
                    if loaded_check is not None and loaded_check[0].status.value in {"completed", "failed", "aborted"}:
                        # Cursor already consumed past terminal run event; emit stream_end immediately.
                        tr_done = loaded_check[0]

                        async def end_only():
                            end_ev = {
                                "type": "stream_end",
                                "run_id": run_id,
                                "status": tr_done.status.value,
                                "stop_reason": tr_done.stop_reason,
                            }
                            yield f"data: {json.dumps(end_ev, ensure_ascii=False)}\n\n"

                        return StreamingResponse(
                            end_only(),
                            media_type="text/event-stream",
                            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
                        )
                    has_redis_events = bool(
                        await asyncio.to_thread(event_bus.read_events_since, run_id, None)
                    )
            if not has_redis_events:
                loaded = store.load_full_run(run_id)
                if loaded is None:
                    raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
                trace, ev = loaded

                async def replay_completed():
                    payload = {
                        "type": "replay_full",
                        "run_id": run_id,
                        "trace": trace.model_dump(),
                        "eval": ev.model_dump() if ev else None,
                    }
                    yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                    end_ev = {
                        "type": "stream_end",
                        "run_id": run_id,
                        "status": trace.status.value,
                        "stop_reason": trace.stop_reason,
                    }
                    yield f"data: {json.dumps(end_ev, ensure_ascii=False)}\n\n"

                return StreamingResponse(
                    replay_completed(),
                    media_type="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
                )

        loop = asyncio.get_running_loop()

        async def event_gen():
            async for ev in manager.subscribe(run_id, loop, last_event_id=cursor):
                eid = ev.get("event_id")
                if eid:
                    yield f"id: {eid}\n"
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
            return {"message": "TraceCode v2 API running. Build web/dist/index.html to view console."}

    return app
