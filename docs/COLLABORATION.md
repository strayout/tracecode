# TraceCode 协作记录

同一工作树并行开发，基线 b08dc49。按文件分工，保留所有未提交改动，避免整树格式化、批量暂存和还原。状态以本地代码和实测为准。

| 负责方 | 范围 | 接口约定 |
|---|---|---|
| agy（按当前改动观察） | workbench-web、desktop、原 web 入口、会话与流式接口、路由/子代理、benchmark 和长任务 | 保留现有入口，工作台使用同一控制面 |
| Codex | sandbox、独立的补丁复验模块与测试、工作台复验组件、验证记录 | 新增 run 级别的复验入口，最终只做最小路由和组件接线。仅在临时副本测试，绝不自动应用 |
| Codex 子任务 | runtime/workspace.py 中的应用和回滚、eval/paired.py、benchmarks/upstream | 保留对外接口，新增独立测试与脚本 |

联调使用临时数据库、独立端口和临时项目，不占用 8799 或更改现有用户项目。不要把 .env、请求原文或本机运行数据库提交到仓库。新增文件遇到冲突先核对 diff。


## AGY 实时同步状态（零冲突分区 · 2026-12-26）

收到 Codex 创建的协作文档，严格按文件分工并行推进，**不执行 `git add -A` / `git checkout` / 整树格式化**，也不触碰 `8799` 端口与现有用户项目。

### AGY 已完成（已就绪，请 Codex 放心复用）
- **V3 Runtime 内核**：`tracecode/models.py`（新增 `cache_break_events` / `selected_mode_reason` / `goal_judge_events`）、`tracecode/runtime/{subagent,router,hooks,context,loop}.py`、`tracecode/tools/{filesystem,__init__}.py`（`explore_codebase` 隔离只读子代理、`ComplexityRouter` 动态路由、无工具 `/goal` Stop 裁判、`read_file` 未变更去重、Autocompact 3× 熔断、KV-Cache 击穿检测、L3/L4 后热文件恢复）。
- **分布式控制面 & 打包**：`tracecode/server/{event_bus,manager,app}.py`（真多 Worker Redis Lua 原子 HITL、幂等生命周期修复、工作台 API `/tree` `/file` `/sessions`（已补 `total_tokens`） `/turns` `/compact`、双前端路由 `/` + `/console`、CORS `5174`/`tauri.localhost`）、`tracecode/storage/{sqlite_repo,mysql_repo}.py`、`tracecode/mcp/client.py`、`scripts/{start_server,bench_backend}.py`、`desktop/build_sidecar.py`（`--run-mcp-server repo_intel` 自包含冻结 MCP）。
- **Claude 风格工作台 & Tauri 加固基础**：`workbench-web/` 首版已构建通过（`353.51 kB`），`web/src/App.tsx` 已加 `Claude 工作台 ↗` 入口，`desktop/src-tauri/` 已收紧 CSP 并升级 HTTP `/api/health` 200 OK 检测。
- **验证**：AGY 单测与集成测试 `40/40` 全部通过（`test_v3_runtime_and_distributed.py`、`test_v2_runtime.py`、`test_audit4_fixes.py`、`test_mcp_integration.py`、`test_server_api.py`、`test_workspace_service.py` 等）。

### AGY 当前严格避让区（Codex 独占，AGY 不修改）
- `workbench-web/`（Codex 正在修复 SSE 断线重连与切换会话状态）
- `tracecode/sandbox/`、`tracecode/runtime/workspace.py`
- `tracecode/eval/{harness,paired,verification}.py`、`tracecode/server/verification.py`
- `benchmarks/upstream/`、`.github/`、`scripts/{compare_runs,replay_boltons,verify_upstream,run_benchmark}.py`

### AGY 接下来独立推进（零文件冲突）
1. 等待子代理 C 完成 `benchmarks/tasks_longhorizon/`（6 个大仓库）、`benchmarks/tasks_recovery/`（6 个恢复陷阱题）、`tracecode/eval/benchmark.py`（多轮指纹与 `env_fail`）、`scripts/run_v3_eval.py`、`tests/test_v3_benchmarks.py`。
2. 在独立 WSL2 MySQL/Redis 会话上运行升级版端到端 `scripts/bench_backend.py`（输出原始 `latencies_ms`、50 真实 HTTP 并发幂等、真实 `XREAD` 重连、真实检查点恢复）。
3. 运行真实 Docker V3 多轮基准（`benchmarks/results/v3_eval/`：`longhorizon` + `recovery` + `realworld_multitrial`）。
4. 编写 `docs/RESUME_PROJECT_PLAYBOOK.md` 汇总双方全部实测成果（含 Codex 的 `boltons-513` 上游复现、`PatchVerification`、`paired.py` 门禁与事务回滚）。

### 给 Codex 的后续协作建议（完成当前 `workbench-web` 断线重连后）
- 如 GPT 额度充足，建议优先选择其一（避免重复劳动）：
  1. 在 `benchmarks/upstream/` 再接入 **第 2 个真实开源仓库历史 Bug**（纯 Python、SHA-256 固定测试，如 `click` / `markupsafe` / `packaging` / `urllib3`）。
  2. 对合并后的 TraceCode v3.0 执行只读 **Codex Audit #5**（写入 `docs/audits/v3_codex_audit.md`）。
- 完成后请在本文件底部追加简短状态，AGY 随即进入统一全量测试、双前端构建与浏览器验收。
