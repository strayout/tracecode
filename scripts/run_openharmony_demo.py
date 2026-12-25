"""End-to-end real local project demo on a disposable copy of OpenHarmony RAG.

Safety guarantee: NEVER mutates E:\\resume\\01-求职\\实战交付\\harmony-doc-qa-local!
Copies the project to D:\\tracecode\\data\\demo_workspaces\\harmony_rag_copy, runs
TraceCode V2 with gpt-6.3-astra inside hardened WSL2 Docker, verifies apply ->
hidden contract checks -> rollback byte-for-byte restoration, and archives the
sanitized trace under benchmarks/results/real_project_demo/.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tracecode.config import load_settings
from tracecode.llm.openai_client import OpenAIRelayClient
from tracecode.mcp import McpManager
from tracecode.models import EvalResult, utc_now_iso
from tracecode.runtime.loop import AgentRuntime
from tracecode.runtime.store import TraceStore
from tracecode.runtime.workspace import WorkspaceService, build_local_project_task
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox

ROOT = Path(__file__).resolve().parent.parent
SRC_REPO = Path(r"E:\resume\01-求职\实战交付\harmony-doc-qa-local")
COPY_DIR = ROOT / "data" / "demo_workspaces" / "harmony_rag_copy"
OUT_DIR = ROOT / "benchmarks" / "results" / "real_project_demo"

TASK_PROMPT = """Implement two small, backwards-compatible reliability improvements in OpenHarmony Doc QA:

1. In `src/hybrid.py`, update `reciprocal_rank_fusion(...)` to accept optional keyword arguments `bm25_weight: float = 1.0` and `vector_weight: float = 1.0`, weighting each list's reciprocal-rank contribution accordingly (`bm25_weight / (k + b_rank)` and `vector_weight / (k + v_rank)`). Also make ranking deterministic when scores tie by sorting with key `(-item[1], item[0])`.
2. In `src/cache.py`, track `self.evictions = 0` in `TTLCache`. Increment `evictions` whenever (a) an expired entry is lazily dropped in `get()` or (b) the oldest entry is evicted in `set()` when `len(self._store) >= self.max_size`. Expose `"evictions": self.evictions` in `stats()`.

Verify with `run_tests(target="tests/test_rag.py")` without editing test files."""

VERIFY_SCRIPT = r"""
import time
from src.hybrid import reciprocal_rank_fusion
from src.cache import TTLCache

# 1. Default weights remain backwards compatible
fused = reciprocal_rank_fusion([(10, 8.2), (11, 7.1)], [(11, 0.9), (10, 0.7)], k=60, top_k=2)
assert len(fused) == 2
# Equal scores must break ties deterministically by ascending chunk_idx
assert fused[0][0] == 10 and fused[1][0] == 11, f"tie-break failed: {fused}"

# 2. Custom weights shift ranking as expected
w_bm25 = reciprocal_rank_fusion([(1, 9.0), (2, 1.0)], [(2, 9.0), (1, 1.0)], k=60, top_k=2, bm25_weight=3.0, vector_weight=1.0)
assert w_bm25[0][0] == 1, f"bm25 weight failed: {w_bm25}"
w_vec = reciprocal_rank_fusion([(1, 9.0), (2, 1.0)], [(2, 9.0), (1, 1.0)], k=60, top_k=2, bm25_weight=1.0, vector_weight=3.0)
assert w_vec[0][0] == 2, f"vector weight failed: {w_vec}"

# 3. TTLCache eviction tracking (capacity + expiry)
c = TTLCache(ttl_seconds=0.05, max_size=2)
assert c.stats()["evictions"] == 0
c.set("a", 1)
c.set("b", 2)
c.set("c", 3)  # capacity eviction
assert c.stats()["evictions"] == 1, f"capacity eviction failed: {c.stats()}"
time.sleep(0.08)
assert c.get("c") is None  # expiry eviction
assert c.stats()["evictions"] == 2, f"expiry eviction failed: {c.stats()}"
print("OPENHARMONY_CONTRACT_OK")
"""


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    settings = load_settings()
    if not SRC_REPO.is_dir():
        raise SystemExit(f"Source repo not found: {SRC_REPO}")

    # Fresh disposable copy (never touch E:\resume\...)
    if COPY_DIR.exists():
        shutil.rmtree(COPY_DIR)
    COPY_DIR.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        SRC_REPO,
        COPY_DIR,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".tracecode_backups"),
    )

    orig_hybrid_hash = _sha256(COPY_DIR / "src" / "hybrid.py")
    orig_cache_hash = _sha256(COPY_DIR / "src" / "cache.py")

    store = TraceStore(settings.db_path, settings.runs_dir)
    ws = WorkspaceService(store, settings)
    proj = ws.register_project(
        COPY_DIR,
        name="OpenHarmony RAG (Demo Copy)",
        default_test_cmd="tests/test_rag.py",
        project_id="openharmony-rag-demo",
    )
    task = build_local_project_task(proj, TASK_PROMPT, test_cmd="tests/test_rag.py", title="Weighted RRF + Deterministic Tie-Break + TTLCache Evictions")

    mcp_mgr = McpManager()
    mcp_mgr.connect_from_config()
    extra_tools = mcp_mgr.get_tool_defs()

    llm = OpenAIRelayClient(
        base_url=settings.openai_base_url,
        api_key=settings.openai_api_key,
        model=settings.model,
        api_mode=settings.api_mode,
        timeout_sec=120.0,
    )
    runtime = AgentRuntime(
        llm,
        max_steps=12,
        max_tokens=80000,
        context_char_budget=settings.context_char_budget,
        cmd_timeout_sec=35,
        permission_mode="accept_edits",
        artifacts_dir=settings.artifacts_dir,
        transcripts_dir=settings.transcripts_dir,
        mcp_host_policy=mcp_mgr.host_policy,
    )

    run_id = "demo_openharmony_rag"
    sb = WSL2DockerSandbox(
        distro=settings.wsl_distro,
        image=settings.docker_image,
        default_timeout_sec=35,
    )
    try:
        sb.prepare_workspace(COPY_DIR, run_id)
        trace = runtime.run(
            task,
            sb,
            mode="text",
            run_id=run_id,
            extra_tools=extra_tools,
            workspace_type="local_project",
            source_repo_dir=str(COPY_DIR),
        )
    finally:
        sb.cleanup()
        mcp_mgr.close_all()

    store.save_trace(trace)

    # Preview -> Apply -> Contract verify inside clean Docker -> Rollback -> Byte equality check!
    preview = ws.preview_apply(run_id, target_root=COPY_DIR)
    apply_res = ws.apply_patch_to_project(run_id, target_root=COPY_DIR)

    verify_sb = WSL2DockerSandbox(distro=settings.wsl_distro, image=settings.docker_image, default_timeout_sec=35)
    try:
        verify_sb.prepare_workspace(COPY_DIR, f"{run_id}-verify")
        vis = verify_sb.exec_pytest("tests/test_rag.py", timeout_sec=35)
        verify_sb.write_file("_verify_contract.py", VERIFY_SCRIPT)
        hid = verify_sb.exec_cmd("python _verify_contract.py", timeout_sec=20)
    finally:
        verify_sb.cleanup()

    rollback_res = ws.rollback_patch(run_id, target_root=COPY_DIR)
    restored_exact = (
        _sha256(COPY_DIR / "src" / "hybrid.py") == orig_hybrid_hash
        and _sha256(COPY_DIR / "src" / "cache.py") == orig_cache_hash
    )

    vis_ok = (not vis.timed_out) and vis.exit_code == 0
    hid_ok = (not hid.timed_out) and hid.exit_code == 0 and "OPENHARMONY_CONTRACT_OK" in hid.stdout
    cost_cny = round(
        (
            (trace.total_usage.prompt_tokens / 1_000_000.0) * settings.input_cost_per_1m_usd
            + (trace.total_usage.completion_tokens / 1_000_000.0) * settings.output_cost_per_1m_usd
        )
        * settings.usd_to_cny,
        4,
    )
    ev = EvalResult(
        run_id=run_id,
        task_id=task.task_id,
        mode="text",
        visible_pass=vis_ok,
        hidden_pass=hid_ok,
        regression_pass=(vis_ok and hid_ok),
        cheating_detected=False,
        modified_files=trace.modified_files,
        touched_test_files=[],
        localized_correct=("src/hybrid.py" in trace.modified_files and "src/cache.py" in trace.modified_files),
        steps_count=len(trace.steps),
        total_tokens=trace.total_usage.total_tokens,
        cached_prompt_tokens=trace.total_usage.cached_prompt_tokens,
        estimated_cost_cny=cost_cny,
        duration_sec=round((trace.total_llm_ms + trace.total_tool_exec_ms) / 1000.0, 2),
        failure_reason="" if (vis_ok and hid_ok) else f"vis={vis.exit_code} hid={hid.exit_code}",
        failure_category="passed" if (vis_ok and hid_ok) else "model_fail",
        visible_output=(vis.stdout + "\n" + vis.stderr).strip()[:2000],
        hidden_output=(hid.stdout + "\n" + hid.stderr).strip()[:2000],
    )
    store.save_eval(ev)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    trace_json = trace.model_dump_json(indent=2)
    if settings.openai_api_key and settings.openai_api_key in trace_json:
        raise RuntimeError("SECRET LEAK DETECTED in demo_openharmony_rag.json!")
    (OUT_DIR / f"{run_id}.json").write_text(trace_json, encoding="utf-8")
    (OUT_DIR / f"{run_id}.eval.json").write_text(ev.model_dump_json(indent=2), encoding="utf-8")
    meta = {
        "generated_at": utc_now_iso(),
        "run_id": run_id,
        "source_repo_untouched": str(SRC_REPO),
        "demo_copy_used": str(COPY_DIR),
        "preview_applicable": preview["applicable"],
        "applied_files": apply_res["modified_files"],
        "rollback_byte_exact": restored_exact,
        "visible_pass": vis_ok,
        "contract_pass": hid_ok,
        "steps": len(trace.steps),
        "total_tokens": trace.total_usage.total_tokens,
        "cached_prompt_tokens": trace.total_usage.cached_prompt_tokens,
        "cost_cny": cost_cny,
    }
    (OUT_DIR / "apply_rollback_proof.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(meta, indent=2, ensure_ascii=False))
    return 0 if (vis_ok and hid_ok and restored_exact) else 1


if __name__ == "__main__":
    raise SystemExit(main())
