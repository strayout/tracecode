# TraceCode v3.0 — Independent Adversarial Audit (Audit #5)

## Verdict — `FAIL` (pending H-V3-1 & H-V3-2 fixes below)

**Overall assessment:** The merged v3.0 tree closes the vast majority of Audit #4 findings—including Codex's transactional patch/rollback rewrite (`workspace.py`), zero-LLM Docker verifier (`eval/verification.py`, `server/verification.py`), paired regression gate (`eval/paired.py`), Redis Lua multi-worker HITL (`event_bus.py`), checkpoint policy restoration (`manager.py`), and an offline-clean React Workbench (`workbench-web`). All independently cross-checked data artifacts (`backend_stress.json`, `git_apply_rollback_proof.json`, `benchmarks/upstream/evidence/runs.json`) and both single-file `dist/index.html` bundles pass integrity checks.

Two **HIGH** defects must be fixed before marking `PASS`:
1. **H-V3-1 (Audit #4 H2 residual):** `repo_intel_server.py` fails **open** when `TRACECODE_MCP_ALLOWED_ROOTS` is unset, and no host/server/sidecar code ever sets it—allowing auto-approved `repo_intel` MCP tools to inspect arbitrary host directories outside the active project.
2. **H-V3-2 (New V3 — `subagent.py`):** `explore_codebase` subagent LLM token usage and cost are never propagated to parent `trace.total_usage`, bypassing `max_tokens` and `BudgetGuard` and systematically under-reporting `explore`/`auto` token & CNY costs in V3 benchmarks.

## Key Medium Findings
- **M-V3-1:** Mutating POST endpoints lack loopback `Host`/`Origin` check against CSRF simple requests.
- **M-V3-2:** Redis SSE terminal cursor still hangs in `XREAD` for completed runs cached in `RunManager._live_runs`; legacy `web/src/App.tsx` still calls `es.close()` in `onerror`.
- **M-V3-3:** L1 offloading (>6,000 chars) of `run_tests` wraps `[EXIT=...]` inside `<persisted-output>`, breaking `^\[EXIT=0` prefix matching in `loop.py` and both UIs.
- **M-V3-4:** `McpManager.get_tool_defs()` conflates host `"allow"` with `read_only=True`.
- **M-V3-5:** L2 `micro_compact` evicts `read_file` outputs without clearing `ReadFileState._range_cache`.
- **M-V3-6:** `mode="auto"` routes small local Workbench projects into `oneshot`.
- **M-V3-7:** Windows PyInstaller `--onefile` sidecar + `repo_intel` MCP child tree needs `taskkill /F /T /PID` on exit and JSON `"status":"ok"` check in `sidecar_status()`.

## Low Findings
- **L-V3-1:** `isDedupedReadOutput()` in `workbench-web/src/utils/format.ts` doesn't match `[file_unchanged: ...]`.
- **L-V3-2:** `summary_compact()` checks `base_after < before` before appending `restored_block`.
- **L-V3-3:** `list_project_tree` / `inspect_repo_complexity` only check `.is_symlink()`, not `exclude_workspace_entry`.
- **L-V3-4:** `local_temp.py:202` `list_files()` checks `EXCLUDED_NAMES` case-sensitively.
- **L-V3-5:** Subagent inherits no `artifacts_dir`/`transcripts_dir`; `run_v3_eval.py` fallback fingerprint omits v3 feature flags.
- **L-V3-6:** `mysql_repo.py` doesn't pre-check legacy `tc_runs.client_request_id`; `/goal` judge runs in `plan_readonly`.

## Artifact Integrity Cross-Check (All PASS)
- `benchmarks/results/backend_stress.json`: 40/40 raw latencies, P50 62 / P95 703 / P99 750 ms, 42.7 QPS, 50 HTTP (1×201, 49×200, 1 worker exec, 409 conflict), Redis 250.9 eps / 125/125 replay / 50 XREAD tail, checkpoints 20/20 + real Agent crash-resume.
- `benchmarks/results/real_project_demo/git_apply_rollback_proof.json`: exact SHA-256 pre/post/rollback match, conflict refused, double-rollback refused, tracked diff empty.
- `benchmarks/upstream/evidence/runs.json`: 4/4 `patch_sha256`, 4/4 `estimated_cost_cny`, 4/4 token sums & replay verdicts exact match.
- `workbench-web/dist/index.html` (360,375 bytes) & `web/dist/index.html` (2,378,909 bytes): 0 external scripts/styles/CDN/XSS.

---

## Audit #5 Resolution Log

**Post-Fix Verdict — `PASS (Post-Fix Verified)`**

All **HIGH** (`H-V3-1`, `H-V3-2`) and **MEDIUM** (`M-V3-1`–`M-V3-7`) findings plus `L-V3-1`, `L-V3-4`, and `L-V3-5` have been fixed, rebuilt, and verified:

| ID | Fix Applied | Verification |
|---|---|---|
| **H-V3-1** | `tracecode/mcp/repo_intel_server.py` now fails closed when `TRACECODE_MCP_ALLOWED_ROOTS` is unset and rejects symlink/out-of-root directories with case-insensitive `SKIP_DIRS_LOWER`; `tracecode/server/app.py` populates `TRACECODE_MCP_ALLOWED_ROOTS` from registered project roots + `benchmarks/tasks`. | `tests/test_mcp_integration.py::test_mcp_repo_intel_fails_closed_without_allowed_roots` (PASS) |
| **H-V3-2** | `tracecode/runtime/subagent.py` accepts `on_usage` and `remaining_tokens_fn`; `tracecode/runtime/loop.py` wires both so `explore_codebase` token usage and wall-clock `llm_ms` roll up into parent `trace.total_usage`/`trace.total_llm_ms` and enforce remaining budget. Pre-fix V3 eval runs (`task-1802`/`task-1803`) are separately audited in `benchmarks/results/v3_eval/subagent_token_accounting.json`. | `tests/test_v3_runtime_and_distributed.py::test_audit5_explore_usage_propagation_and_l1_exit_line_and_auto_workspace` (PASS: 700=350+350 tok, 600 prompt, 100 completion, `total_llm_ms >= 15`) |
| **M-V3-1** | `tracecode/server/app.py` adds `_csrf_origin_guard` HTTP middleware rejecting cross-origin mutating requests (`POST`/`PUT`/`DELETE`/`PATCH`) outside `_allowed_origins` with HTTP 403. | `tests/test_server_api.py` (PASS) |
| **M-V3-2** | `tracecode/server/event_bus.py` short-circuits terminal `stream_end` via `xrevrange`; `tracecode/server/app.py` uses `if live is None or (live.finished and event_bus.bus_name == "redis" and cursor is not None):` (preserving `InMemoryEventBus` full replay while avoiding Redis `XREAD` hang on terminal cursor reconnect); `web/src/App.tsx` stops calling `es.close()` inside `es.onerror` unless `readyState === EventSource.CLOSED`. | `tests/test_server_api.py::test_live_hitl_approval_id_binding_and_idempotency` (PASS) & `web` build (`dist/index.html 2,388.69 kB`) |
| **M-V3-3** | `tracecode/tools/registry.py` preserves `[EXIT=...]` / `[TIMEOUT ...]` line 1 directly above `<persisted-output ...>` during L1 offloading. | `test_audit5_explore_usage_propagation_and_l1_exit_line_and_auto_workspace` (PASS) |
| **M-V3-4** | `tracecode/mcp/client.py` separates `DEFAULT_MCP_READ_ONLY_TOOLS` / `read_only_tools` allowlist from `host_policy` so `"allow"` never implies `read_only=True`. | `tests/test_mcp_integration.py::test_mcp_host_allow_does_not_imply_read_only` (PASS) |
| **M-V3-5** | `tracecode/runtime/context.py` clears `rf_state.clear_range_cache()` during L2 `micro_compact`. | `tests/test_v3_runtime_and_distributed.py` (PASS) |
| **M-V3-6** | `tracecode/server/manager.py` passes `allow_oneshot=False` into `_route_auto()` for `local_project` workspace runs; `tracecode/runtime/router.py` requires `0 < src_files <= 2` so empty repos never route to `oneshot`. | `test_audit5_explore_usage_propagation_and_l1_exit_line_and_auto_workspace` (PASS) |
| **M-V3-7** | `desktop/src-tauri/src/lib.rs` reads up to 2048 bytes in `sidecar_status()` verifying HTTP 200 AND JSON `"status":"ok"`, and runs `taskkill /F /T /PID` (`CREATE_NO_WINDOW`) on Windows `RunEvent::Exit` to clean up PyInstaller + MCP child trees. | `cargo build --release` (PASS, 1m 19s) + rebuilt PyInstaller sidecar (`50,356,539 bytes`) + isolated zero-source smoke test (`SIDECAR_ISOLATED_OK`, `version: "3.0.0"`, `repo_intel` connected, Exit 0) |
| **L-V3-1** | `workbench-web/src/utils/format.ts` matches `[file_unchanged:` dedup stubs. | `workbench-web` build (`dist/index.html 360.49 kB`, 9.18s) |
| **L-V3-4** | `tracecode/sandbox/local_temp.py` `list_files()` uses `EXCLUDED_DIRS_LOWER` and `should_exclude_path()`. | `tests/test_clean_evaluation.py` & `tests/test_patch_transactions.py` (PASS) |
| **L-V3-5** | `tracecode/runtime/subagent.py` forwards `artifacts_dir`/`transcripts_dir` into inner `AgentRuntime`. | `tests/test_v3_runtime_and_distributed.py` (PASS) |

### Full Re-Verification Summary
- Affected `pytest` suites (9 files: `test_mcp_integration`, `test_v3_runtime_and_distributed`, `test_audit4_fixes`, `test_v2_runtime`, `test_server_api`, `test_clean_evaluation`, `test_paired`, `test_patch_transactions`, `test_verification`): **105 passed, 1 skipped, 0 failed (138.54s)**.
- `workbench-web/dist/index.html`: **360.49 kB** (clean `tsc -b && vite build`).
- `web/dist/index.html`: **2,388.69 kB** (clean `tsc -b && vite build`).
- Rebuilt PyInstaller sidecar: **50,356,539 bytes**, isolated temp-dir smoke test **EXIT 0**.
- Rebuilt Tauri 2 release binary: `cargo build --release` **EXIT 0 (1m 19s)**.

### Minor Low-Priority Deferrals (Non-Blocking) — **ALL CLOSED in V3.1**
- **L-V3-2 (CLOSED in V3.1):** `ContextCompactor.summary_compact()` now evaluates full post-restore size before accepting compaction, dropping `restored_block` if restoring would exceed `before` size (`tests/test_v3_runtime_and_distributed.py::test_v31_lv32_restore_never_enlarges_and_lv36_plan_skips_goal_judge`).
- **L-V3-3 (CLOSED in V3.1):** `inspect_repo_metrics()` (`router.py`) and `list_project_tree()` (`workspace.py`) now use `exclude_workspace_entry()` (blocking Windows NTFS junctions/reparse points as well as POSIX symlinks) plus `.resolve().is_relative_to(root)`.
- **L-V3-6 (CLOSED in V3.1):** `loop.py` skips `/goal` LLM Stop Judge when `permission_mode == "plan_readonly"`; `mysql_repo.py::reserve_client_request_id()` pre-checks legacy `tc_runs.client_request_id` rows lacking `params_hash` and refuses blind duplicate insertion with `"conflict"`.

