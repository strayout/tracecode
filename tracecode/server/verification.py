"""Local-only verification of a stored run, with no client-controlled shell or path."""
from pathlib import Path
from threading import BoundedSemaphore

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from tracecode.config import Settings
from tracecode.eval.verification import Verification, verify_patch
from tracecode.models import RunStatus
from tracecode.storage.base import TraceRepository


class VerificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str


def verification_router(store: TraceRepository, settings: Settings) -> APIRouter:
    router = APIRouter()
    capacity = BoundedSemaphore(1)

    @router.post("/api/runs/{run_id}/verify")
    def verify(run_id: str, body: VerificationRequest) -> Verification:
        if settings.sandbox_backend not in {"docker_wsl", "docker_local"}:
            raise HTTPException(409, "Clean verification requires the Docker backend.")
        loaded = store.load_full_run(run_id)
        project = store.get_project(body.project_id)
        if loaded is None or not project:
            raise HTTPException(404, "Run or project not found.")
        trace, _ = loaded
        root = Path(project["root_path"]).resolve()
        if (trace.workspace_type != "local_project" or not trace.source_repo_dir
                or trace.task_id != f"proj:{body.project_id}"
                or Path(trace.source_repo_dir).resolve() != root):
            raise HTTPException(403, "Run does not belong to the selected project.")
        if trace.status not in (RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.ABORTED):
            raise HTTPException(409, "Wait for this run to finish.")
        if not capacity.acquire(blocking=False):
            raise HTTPException(429, "A verification is already running.", headers={"Retry-After": "5"})
        try:
            return verify_patch(trace, root, project.get("default_test_cmd") or "pytest -q", settings)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except TimeoutError as exc:
            raise HTTPException(504, "Docker verification timed out.") from exc
        except (RuntimeError, OSError) as exc:
            raise HTTPException(503, "Verification unavailable. Check the Docker service, image and pytest dependencies.") from exc
        finally:
            capacity.release()

    return router
