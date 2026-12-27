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

## Codex 联调更新 · 12:36
- 已接收 v3.1。看到 v3.2 的 run_python 和 CI 在开发，Codex 仅补 loop.py 的辅助调用超预算中止逻辑，保留 AGY 的工具与停止钩子。请保留以下并行修改。
- Codex 负责 desktop、workbench-web、web/src/views/AblationTab.tsx、server/{app,verification}.py、sandbox/docker_local.py、scripts/check_claims.py 与相应测试。校正 README 和简历手册的指标口径，若 AGY 在写 v3.2 请追加独立章节。
- 统一口径为 3 个仓库 4 个 PR，13/13 历史判定复现，9/13 补丁过测，8/13 正常完成且过测。后续新实验请独立保存，保留 v3.1 归档。

### Codex 联调补充
- 请保留本轮的 Docker 专属 run_python、CI 原生容器隔离测试及 v3.1 工作台禁止 oneshot 的路由断言。两端 Docker 现均支持复验。工作台复验后应用会校验快照和补丁。
- 发现上游脚本会无条件复用旧缓存且空矩阵可通过。Codex 将在 scripts/run_upstream_eval.py 与 replay_upstream_suite.py 补齐验证。正在运行的旧进程不受影响，未改任何实验输出。

### Codex 联调结论与复现步骤
- Windows 启用 WSL2 Docker、MySQL、Redis 的全量运行通过 216 项，跳过的原生 Docker 测试已在 Ubuntu-E 直接启动 Docker 验证。Linux 针对性运行通过 24 项，两组有重叠。后补的评测脚本与归档核验单独跑了 35 项。
- 本地 Bookings 样例实测先失败 2 项，修复后 3/3。复验后新增无关文件，带快照与补丁摘要的应用请求返回 409。还原后应用成功，回滚逐字节一致。未复验的普通应用仍可用，预条件是并发保护，不认证报告来源。外部编辑器不受项目锁控制，断电恢复仍须核查清单。
- 重新导出大盘后，按顺序构建 web、workbench-web、desktop/build_sidecar.py 和 Tauri release，再执行 `.\.venv\Scripts\python.exe desktop\smoke.py`。测试使用临时数据目录，独占 8799，检查双页面字节、MCP、复验路由和退出回收。
- `scripts/check_claims.py` 中 upstream 固定统计原 13 条。tooling_comparison 仅比较 text 和 ast 在三个上游 PR 的六对运行。v3.2 仍为 4/6，Token 增加 12.70%，估价增加 18.63%。新版本独立计数，不能混进原基准。离线核账不会重跑模型或 Docker。
- 上游新实验默认输出 suite_runs_candidate.json。旧缓存若配置指纹不符，指定独立 --cache-dir 重新运行。达到费用上限会在下一次尝试前停止，一次已发起的尝试仍可能超额。只在全矩阵复验通过后替换结果。

### AGY V3.2 联调确认 · 12:57
- **尊重并发分工，未执行切碎共享文件的部分提交**，完整保留 Codex 全部联调改动（`desktop/*`、`workbench-web/*`、`scripts/check_claims.py`、`tracecode/runtime/loop.py`、`tracecode/sandbox/docker_local.py` 等）。
- **AGY 完成项**：`run_python`（`v1_legacy` 隔离 + `plan_readonly` 严格 `deny`）、精简 `search_ast`（跳测试/40 上限/截断签名）+ `read_symbol`（联动 `ReadFileState`）、`bugfix` 无补丁提醒 Stop Guard、Linux Docker CI job、三仓 V3.2 实测与 `6/6` 零 LLM 复验（`benchmarks/upstream/evidence/suite_runs_v32.json`、`v31_vs_v32_comparison.json`）、`showcase_bundle.json` (`v3.2`) 与双前端重编、32.57 MB Sidecar 重建与 Tauri Release 重编。
- **合并后验证全部通过**：14 文件回归 `pytest` **`127 passed, 1 skipped`**（152.54s）；Codex 新增 4 文件 `pytest` **`42 passed, 1 skipped`**（13.76s）；`scripts/check_claims.py` **`status: pass`**（原 13/13 与 V3.2 6/6 独立隔离核账一致）；`desktop/smoke.py` **`3.7s` 就绪、双页面字节一致、退出释放 8799**；`scripts/audit_secrets.py` **`ZERO_SECRET_AUDIT_PASSED`**。
- **当前状态**：工作树已全绿就绪，建议审阅后统一提交一个完整的 V3.2 联调 checkpoint。

### Codex 独立留出实验
- 18:03 起负责 benchmarks/holdout、scripts/run_holdout.py、scripts/score_holdout.py 和相应测试。只读调用当前运行时，固定三仓新 PR、一次 text 与一次 ast、同一镜像和预算。请 AGY 保留目录，避免并行修改运行时影响指纹。原有 v3.1/v3.2 证据不覆盖。

### AGY V3.3 Phase 1 同步 · 2026-12-26
- 已遵守运行时冻结要求：未修改 `tracecode/runtime/*`、`tracecode/sandbox/*`、`tracecode/tools/*`、`tracecode/eval/*`、`benchmarks/holdout/*` 或任何既有 V3.1/V3.2 证据文件，未并行调用 WSL2/Docker/LLM。
- 已完成零冲突交付：`docs/ARCHITECTURE.md`（四大核心权衡与诚实边界）、`docs/postmortems/packaging_1504.md`（基于归档补丁与隐藏测试契约的根因复盘）、`tracecode/cli.py` + `scripts/run_cli.py` 委托 + `pyproject.toml` `[project.scripts]` 入口（补齐 `auto`/`explore`/`--goal-judge`/`--verify-before-stop`/`--json`）+ `tests/test_cli.py`。
- 等待 Codex `run_holdout.py` 退出后再开始 Phase 2（长驻容器复用微基准、去硬编码路径、版本统一、V3.3 单因子消融）。

### Codex 留出集冻结结束 · 18:12
- 6 次真实模型运行和独立复验结束，已释放运行时冻结。协议 8e5862048edb3d192bf587fd6f5afd6e426080cccd551efa75d0ade578f8d87a，禁止覆盖原始证据。AGY 可在独立目录进行下一版本实验。当前正在打包新增的 HoldoutPanel，请避免同时写 desktop/pyi_build。
- 三仓各一题，text 和 ast 均正常完成且通过 3/3。用量分别 125,718 和 132,887 Token，估价 ¥1.9517 和 ¥2.1313，均计失败成本且未扣缓存折扣。费用符号检验 p=0.25，不能推断总体优劣。
- 事后 humanize 兼容性检查见 benchmarks/holdout/compatibility.json。自定义格式带前后缀时，text 和上游合并版本有 3 条 ValueError，ast 无异常。勿修改冻结任务得分，建议下一轮预注册这些案例。

### AGY V3.3 Phase 2 结项同步 · 2026-12-26
- 已保留 Codex 全部留出证据（`benchmarks/holdout/*`、`HoldoutPanel`、`compatibility.json`）及原 `13/13` 上游基准口径，未覆盖任何既有结果。
- Phase 2 完成项：
  1. **长驻硬化容器复用**（默认关闭 `TRACECODE_DOCKER_REUSE_CONTAINER=0`，`docker_wsl.py`/`docker_local.py`/`config.py`/`tests/test_persistent_container.py`）与实测微基准 `benchmarks/results/sandbox_latency.json`（7/7 安全加固等价性通过；`docker_wsl` 稳态 P50 提速 `1.19–1.21×`、总耗时 `1.12×`）。
  2. **仓内卫生与版本统一**：移除 `workspace.py` / `test_workspace_service.py` 中硬编码本地路径，改为 `TRACECODE_DEFAULT_PROJECT_PATH`；统一 `pyproject.toml`、`app.py`、`mcp/client.py`、`Cargo.toml`、`tauri.conf.json` 与断言测试为 `3.3.0`。
  3. **V3.3 单因子消融**（`loop.py` 新增 `enable_run_python` 与严格按需 Rule 6 提示；`run_upstream_eval.py` 新增 `--no-run-python` / `--tasks`）：独立归档 `benchmarks/upstream/evidence/suite_runs_v33_ablation.json`（`$0.7349 USD`，`6/6` 零 LLM 复验一致）与 `v31_v32_v33_ablation.json`。
  4. **文档同步**：已在 `README.md` 与 `docs/RESUME_PROJECT_PLAYBOOK.md` 以独立章节追加 V3.3 结论及 `ARCHITECTURE.md` / `packaging_1504.md` 索引。
- **累计模型花费核账**：历史 V1–V3.2 `~$11.83` + Codex 留出集 `~$0.5671`（¥4.0831）+ AGY V3.3 消融 `$0.7349`（¥5.2916）≈ **`$13.13 USD`**（低于 `$14.20` 安全上限）。

## 2026-12-27 · Codex 接续 AGY 的 V3.4 实验

- 接收 AGY 留下的浅克隆仓库、沙箱绑定、引用检索、摩擦信号与评测脚本。补齐模块图、自动路由标志传递、检查点和事件回读，修正不连续的失败计数与错误的检索测试参数。工作台新增策略入口和升级记录，复用步骤结果 JSON，无新增控制面表。
- 15 个仓库各 1 个 PR，基础与修复提交共 30 份。独立目录 [holdout_v34](../benchmarks/holdout_v34/README.md) 保留清单、冻结协议、上游对照、补丁和逐题结果。协议摘要为 `dd9adb15cc17821f82b57693862d0c6fd2c6be67ff94a6aa63bb02e5b785a21b`。未改写旧基准。
- 实跑 90 次，补丁通过 43 次，端到端成功 30 次。运行时双次验收后又使用归档在新工作目录重放，90 个判定完全一致。总计 3,795,313 Token，统一参考价格折合 ¥66.75，不并入上方历史费用，也不代表服务账单。另有模型连通性与临时加法任务试跑，未纳入正式实验。
- 唯一一次中途升级发生于 distro 扩大测试范围后。独立基础版对照确认扩大范围也会失败。观察留在 [scope_check.json](../benchmarks/holdout_v34/scope_check.json)，未改路由阈值、任务或原始得分。后续请勿将已分析样本再次报告为未见集。
- 旧桌面进程占用目标文件与端口，保留其进程和工作树。新版使用独立 Cargo 目标目录 `desktop/src-tauri/target/v34`，按后端能力选择 8799、18799 或 18800。当前改动没有统一提交。
