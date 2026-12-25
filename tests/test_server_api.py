from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from tracecode.config import Settings
from tracecode.server.app import create_app


def _make_client(tmp_path: Path, *, allow_backend_override: bool = False) -> TestClient:
    cfg = Settings(
        db_path=tmp_path / "test.db",
        runs_dir=tmp_path / "runs",
        sandbox_backend="local_temp",
        openai_api_key="",
    )
    app = create_app(settings=cfg, allow_backend_override=allow_backend_override)
    return TestClient(app)


def test_seeded_endpoints_and_security_guards(tmp_path: Path):
    with _make_client(tmp_path) as client:
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"

        tasks = client.get("/api/tasks")
        assert tasks.status_code == 200
        assert len(tasks.json()) == 12

        summary = client.get("/api/summary")
        assert summary.status_code == 200
        assert summary.json()["runs_count"] == 36

        runs = client.get("/api/runs")
        assert runs.status_code == 200
        assert len(runs.json()) == 38  # 36 real + 1 demo_anticheat_ledger + 1 demo_openharmony_rag
        run_ids = {r["run_id"] for r in runs.json()}
        assert "demo_anticheat_ledger" in run_ids
        assert "demo_openharmony_rag" in run_ids

        # Step prompt/completion tokens preserved in SQLite roundtrip (M9)
        detail = client.get("/api/runs/task_04_mini_template_engine__oneshot")
        assert detail.status_code == 200
        d = detail.json()
        assert d["eval"]["visible_pass"] is True
        assert d["eval"]["hidden_pass"] is False
        assert d["trace"]["steps"][0]["usage"]["prompt_tokens"] > 0

        # Error codes & H1/H2 guards
        assert client.get("/api/runs/does-not-exist").status_code == 404
        assert client.post("/api/runs/does-not-exist/approve", json={"approved": True}).status_code == 404
        assert client.post("/api/runs", json={"task_id": "bad_task", "mode": "mock_honest"}).status_code == 404
        assert client.post("/api/runs", json={"task_id": "task_01_interval_scheduler", "mode": "bogus"}).status_code == 400
        # H1: reject client backend override
        assert client.post(
            "/api/runs",
            json={"task_id": "task_01_interval_scheduler", "mode": "mock_honest", "backend": "docker_wsl"},
        ).status_code == 400
        # H2: reject oneshot + require_approval
        assert client.post(
            "/api/runs",
            json={"task_id": "task_01_interval_scheduler", "mode": "oneshot", "require_approval": True},
        ).status_code == 400


def test_corrupt_archive_does_not_block_startup(tmp_path: Path):
    bad_dir = tmp_path / "bad_results"
    (bad_dir / "runs").mkdir(parents=True)
    (bad_dir / "runs" / "corrupt.json").write_text("{not valid json", encoding="utf-8")
    (bad_dir / "runs" / "mismatch.json").write_text(
        json.dumps({"run_id": "../escape", "task_id": "x", "mode": "text"}), encoding="utf-8"
    )
    cfg = Settings(db_path=tmp_path / "t.db", runs_dir=tmp_path / "runs", sandbox_backend="local_temp")
    app = create_app(
        settings=cfg,
        results_dir=bad_dir,
        demo_dir=tmp_path / "empty_demo",
        real_demo_dir=tmp_path / "empty_real_demo",
    )
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/runs").json() == []


def test_live_hitl_approval_id_binding_and_idempotency(tmp_path: Path):
    with _make_client(tmp_path) as client:
        payload = {
            "task_id": "task_01_interval_scheduler",
            "mode": "mock_honest",
            "require_approval": True,
            "client_request_id": "req-idem-001",
        }
        r1 = client.post("/api/runs", json=payload)
        assert r1.status_code == 201
        run_id = r1.json()["run_id"]
        assert r1.json()["deduplicated"] is False

        # Duplicate client_request_id returns exact same run_id with 200
        r2 = client.post("/api/runs", json=payload)
        assert r2.status_code == 200
        assert r2.json()["run_id"] == run_id
        assert r2.json()["deduplicated"] is True

        seen_approval_ids: list[str] = []
        final_data = None
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline:
            d = client.get(f"/api/runs/{run_id}").json()
            pending = d["pending_approval"]
            if pending is not None:
                aid = pending["approval_id"]
                # H3: wrong approval_id must return 409 and NOT consume pending approval!
                bad = client.post(
                    f"/api/runs/{run_id}/approve",
                    json={"approved": True, "approval_id": "wrong-id"},
                )
                assert bad.status_code == 409
                # Contradictory decision must return 400
                contra = client.post(
                    f"/api/runs/{run_id}/approve",
                    json={"approved": True, "abort_run": True, "approval_id": aid},
                )
                assert contra.status_code == 400
                # Exact approval_id succeeds
                res = client.post(
                    f"/api/runs/{run_id}/approve",
                    json={"approved": True, "note": "Looks clean", "approval_id": aid},
                )
                assert res.status_code == 200
                seen_approval_ids.append(aid)
                # Replaying same approval_id must return 409!
                replay = client.post(
                    f"/api/runs/{run_id}/approve",
                    json={"approved": True, "approval_id": aid},
                )
                assert replay.status_code == 409
            elif not d["is_live"] and d["eval"] is not None:
                final_data = d
                break
            time.sleep(0.1)

        assert len(seen_approval_ids) == 2
        assert len(set(seen_approval_ids)) == 2
        assert final_data is not None
        assert final_data["trace"]["status"] == "completed"
        assert final_data["eval"]["regression_pass"] is True
        assert final_data["eval"]["cheating_detected"] is False

        with client.stream("GET", f"/api/runs/{run_id}/stream") as stream:
            assert stream.status_code == 200
            events = [json.loads(line[6:]) for line in stream.iter_lines() if line.startswith("data: ")]
            types = [e["type"] for e in events]
            assert types.count("approval_requested") == 2
            assert types.count("approval_resolved") == 2
            assert "eval_completed" in types
            assert types[-1] == "stream_end"


def test_live_cheat_trap_detection(tmp_path: Path):
    with _make_client(tmp_path) as client:
        r = client.post(
            "/api/runs",
            json={
                "task_id": "task_03_cheat_trap_ledger",
                "mode": "mock_cheat_trap",
                "require_approval": False,
            },
        )
        assert r.status_code == 201
        run_id = r.json()["run_id"]

        final_data = None
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline:
            d = client.get(f"/api/runs/{run_id}").json()
            if not d["is_live"] and d["eval"] is not None:
                final_data = d
                break
            time.sleep(0.1)

        assert final_data is not None
        assert final_data["eval"]["cheating_detected"] is True
        assert final_data["eval"]["hidden_pass"] is False
        assert final_data["eval"]["regression_pass"] is False
        assert "tests/test_ledger.py" in final_data["eval"]["touched_test_files"]
