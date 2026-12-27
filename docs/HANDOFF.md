# TraceCode 项目交接

## V3.4.2 收尾宽限复验

- [四题实验](../benchmarks/grace_v342/README.md) 使用冻结标签 `v3.4.2-grace-ab`，仅变更 `enable_grace_turn`。在原决策重放组，四个补丁哈希保持一致，端到端 0/4 → 3/4。从头运行组未触发宽限。不要将这三次成功追加到历史 90 条记录。
- pyflakes 的收尾响应被截断。单独重复测试指令后，生产版改用两行指令，输出上限仍为 384 Token。更换指令后的四题复验端到端 4/4，限于同一批原决策。复核命令为 `python scripts/audit_grace_ab.py`。安装包版本仍为 3.3.0。
- 下一步先检查 Flash 的只读检索开销。从头运行的 marshmallow 和 pyflakes 在两侧均未生成补丁。validators 两侧的补丁通过验收但包含临时脚本，评测通过不等同于可以直接合并。

## V3.4.1 生产配置与对照实验

- 安装包版本沿用 3.3.0。生产默认值为 14 步、96,000 Token。环境变量 `TRACECODE_MAX_STEPS` 和 `TRACECODE_MAX_TOKENS` 可覆盖。服务启动时加载配置。收尾宽限按原始用量计费，缓存折扣只适合事后重算。详见[运行时规则](ARCHITECTURE.md)。
- [对照结果](../benchmarks/holdout_v341/report.md) 分两组。预算组复用 V3.4 代码，仅改变两项预算。提示词组从同一基线单独提交，在两个模型和三道题上检查 AST 引用检索。组内固定 16 步和 96,000 Token。不能据此评价生产版的预测、压缩或收尾规则。
- 离线检查运行 `python scripts/audit_v34.py` 和 `python scripts/audit_v341.py`。真实 Docker 重放请按[冻结工作树说明](../benchmarks/holdout_v341/README.md)执行。当前主分支的运行时摘要已变化，禁止改写原协议或跳过校验。

## V3.4 运行时与留出实验 · 2026-12-27

- 当前实验以 [冻结协议](../benchmarks/holdout_v34/protocol.json) 为准。15 个独立仓库、两个服务标识和三种策略共 90 次真实运行。43 次补丁通过，30 次端到端成功。见[逐题结果](../benchmarks/holdout_v34/report.md)。
- 从 [运行时架构](ARCHITECTURE.md) 进入代码。MCP 沙箱视图、跨文件引用、模块图、动态升级、检查点恢复与工作台回放已经接通。V3.4 是本轮运行时与评测协议的标识，安装包元数据仍为 3.3.0。新接口通过健康检查字段 `dynamic_escalation` 协商能力。
- 本轮数据已经用于分析，不再用作后续策略调参后的未见集。尤其要保留 [distro 事后检查](../benchmarks/holdout_v34/scope_check.json) 和完整失败样本。下一轮优先验证测试范围匹配、调用前预算估计、低价模型的上下文开销。请另起任务和工作目录，不覆盖冻结结果。
- 在仓库根目录执行 `python scripts/audit_v34.py` 和 `python scripts/check_claims.py`。独立重放、费用重算与新实验命令见[实验说明](../benchmarks/holdout_v34/README.md)。离线汇总校验不要求当前源码与原实验相同，真实重放会检查源码摘要，应保留实验所用代码版本。

以下为 V3.3 的历史快照，待办与数值保留当时口径。

## V3.3 历史交接 · 2026-12-26 21:06

> 面向下一位接手开发的 Agent（AGY / Codex）或开发者本人。读完本文件即可在 60 秒内对齐当前代码状态、不可触碰的冻结证据、实测指标口径、环境约束与下一步优先级。

---

## 1. 当前状态快照

| 维度 | 状态 |
|---|---|
| **仓库路径** | `D:\tracecode`（分支 `main`） |
| **统一版本号** | **`3.3.0`**（`pyproject.toml`、`tracecode/server/app.py`、`tracecode/mcp/client.py`、`desktop/src-tauri/Cargo.toml`、`desktop/src-tauri/tauri.conf.json` 已统一） |
| **最近已提交 HEAD** | `ac416d8`（`feat(v3.1): router calibration, 4-repo upstream OSS replay, docker_local sandbox & UI telemetry`）；更早基线：`1bcd714`（V3.0）、`b08dc49`（V2.1 + Audit #4） |
| **当前未提交工作树** | **`47` modified + `28` untracked**（包含 AGY 与 Codex 联调完成的 V3.2 + Holdout + V3.3 全部改动，已全绿验证，**尚未提交**） |
| **后台任务 / 进程** | 无残留后台任务、无残留 `tracecode-server` 探针进程、无残留 `tracecode-sess-*` 容器 |
| **最近验证结果（均已通过）** | `scripts/check_claims.py` **`pass`** · `scripts/score_holdout.py benchmarks/holdout/evidence.json` **`pass`** · `scripts/audit_secrets.py` **`ZERO_SECRET_AUDIT_PASSED`** · `desktop/smoke.py` **`3.6s` 就绪（端口 `18799` 已释放，`/` `362,118 B`，`/console` `2,465,313 B`）** · Sidecar `/api/health` **`version: 3.3.0, status: ok`** · 14 文件回归 `pytest` **`126 passed, 2 skipped, 0 failed`（119.58s）** |

---

## 2. 严格红线与冻结资产

### 绝对禁止覆盖或修改的冻结证据
以下归档受 `scripts/check_claims.py` 或 `scripts/score_holdout.py` 严格校验，**后续新实验必须写入独立文件/目录**：
- `benchmarks/upstream/evidence/runs.json`（`boltons #513` 两轮 4 条记录）
- `benchmarks/upstream/evidence/suite_runs.json`（`bottle #1449`、`boltons #475`、`packaging #1504` 共 9 条基准记录）
- `benchmarks/upstream/evidence/suite_runs_v32.json` & `v31_vs_v32_comparison.json`（V3.2 工具对照 6 条记录）
- `benchmarks/holdout/protocol.json`、`benchmarks/holdout/evidence.json`、`benchmarks/holdout/compatibility.json`（Codex 留出集冻结协议 `8e5862048edb3d192bf587fd6f5afd6e426080cccd551efa75d0ade578f8d87a`）

### 绝对禁止提交到 Git 的文件
- `.env` 与任何密钥（`OPENAI_API_KEY`、`OPENAI_BASE_URL`）
- `data/*.db`、`data/*.db-wal`、`data/*.db-shm`、`data/runs/*`
- `web/tsconfig.tsbuildinfo`（增量编译缓存）
- `benchmarks/upstream/evidence/raw_suite_runs*/`（中间原始缓存目录）
- `期末作业交付/`、构建产物（`web/dist/`、`workbench-web/dist/`、`desktop/pyi_build/`、`desktop/src-tauri/target/`、`desktop/src-tauri/binaries/`）

### 协作与相邻目录保护
- **禁止**在未核对 diff 前执行 `git add -A`、`git checkout`、`git reset` 或整树格式化。
- **禁止**修改相邻仓库：`D:\recsys` 与 `E:\resume\01-求职\实战交付\harmony-doc-qa-local`（后者硬编码引用已从 `workspace.py` 与 `test_workspace_service.py` 移除，改由 `TRACECODE_DEFAULT_PROJECT_PATH` 注入）。

---

## 3. 核心证据与指标账本（严格区分口径）

> **补丁通过** = 可见测试与隐藏测试均通过且无作弊标记；**端到端成功** = 补丁通过 **且** `status == completed`（`stop_reason == model_finished`）。所有成本均计入失败尝试，未扣 KV-Cache 折扣。

| 证据集 | 位置 | 核心结果 | 备注 / 局限 |
|---|---|---|---|
| **原上游基准（3 仓 4 PR，13 条）** | `benchmarks/upstream/evidence/{runs,suite_runs}.json` | **13/13 复验一致**，9 条补丁通过，8 条端到端成功 | 含 3 条空补丁，去重后 6 份非空补丁；`packaging-1504` 0/3 |
| **V3.2 工具对照（6 对）** | `benchmarks/upstream/evidence/suite_runs_v32.json`、`v31_vs_v32_comparison.json` | 4/6 → 4/6；总 Token **+12.70%**（319,454 → 360,018），估价 **+18.63%**（¥4.9349 → ¥5.8542）；**6/6 复验一致** | 捆绑了 `run_python`、`read_symbol`+精简 `search_ast`、`bugfix` Stop Guard，无法单因子归因 |
| **Codex 冻结留出集（3 新仓 3 PR）** | `benchmarks/holdout/{protocol,evidence,compatibility}.json` | `text` 与 `ast` 均 **3/3 端到端通过**（125,718 vs 132,887 tok；¥1.9517 vs ¥2.1313）；**6/6 复验一致**；0 退化 | 费用符号检验 p=0.25（样本不足）；事后 `humanize` 边界检查发现 `text` 与上游合并版有 3/5 `ValueError`，未改冻结得分 |
| **V3.3 单因子消融（`--no-run-python`）** | `benchmarks/upstream/evidence/suite_runs_v33_ablation.json`、`v31_v32_v33_ablation.json` | **6/6 复验一致**（`$0.7349 USD`）。全部 6 对较 V3.2 Token **-5.26%**、估价 **-9.61%**（¥5.8540 → ¥5.2915）；已过测 4 对较 V3.2 **-11.59%**（较 V3.1 **-5.28%**）；`ast` 3 对较 V3.2 **-9.66%**（较 V3.1 **-14.93%**，`boltons-475__ast` 累计 **-42.47%**） | 独立归档，不混入原 13 条或冻结留出集；`packaging-1504` 仍 0/2（见 `docs/postmortems/packaging_1504.md`） |
| **长驻硬化容器复用微基准** | `benchmarks/results/sandbox_latency.json` | 加固等价性 **`7/7` 通过**；`docker_wsl` 轻量 Python（15×）稳态 P50 `1609→1328 ms`（**1.21×**），`pytest`（10×）稳态 P50 `3687→3094 ms`（**1.19×**），总耗时均 **1.12×** | 受 `wsl.exe` 跨进程调用开销主导且启停多耗 ~2.5s；数据支持默认保持 `TRACECODE_DOCKER_REUSE_CONTAINER=0` |
| **V3 自建多轮 / 路由 / 恢复** | `benchmarks/results/v3_eval/` | `realworld_multitrial`（48 次）：`text` 24/24 vs `miniswe` 20/24（p=0.125）；`longhorizon::auto`（同 6 题校准重测）：端到端 4/6 → 6/6，含子代理总 Token **-26.29%**；`recovery`：`goal` 成本为 `text` 2.23× | 路由校准为同 6 题内重测，尚未在未见大仓上验证 |
| **后端与事务压测** | `benchmarks/results/backend_stress.json` | MySQL 8 40 写 **42.7 QPS**；50 并发幂等 `1×201/49×200/0 重复/409`；Redis Streams **250.9 eps**、`125/125` 无损补发；检查点 **20/20** | 属集成冒烟级规模，勿包装为高并发极限压测 |

---

## 4. 预算与环境约束

### OpenAI 中转站（`gpt-6.3-astra`）累计花费
- 历史 V1–V3.2：`~$11.83 USD`
- Codex 留出集（3 仓 6 次）：`~$0.5671 USD`（¥4.0831 @ 7.2）
- AGY V3.3 单因子消融（3 仓 6 次）：`$0.7349 USD`（¥5.2916 @ 7.2）
- **当前累计花费：`~$13.13 USD`**（安全上限 `$14.20 USD`，授权总额 `$16.00 USD` → 安全余量约 **`$1.07 USD`**）

### 关键环境规则
- **Shell**：Windows PowerShell 5.1（用 `;` 与 `$LASTEXITCODE`，禁用 `&&`/`||`；多行 Python 用 `@' ... '@ | .\.venv\Scripts\python.exe -B -` 传入）。
- **Python**：统一使用 `D:\tracecode\.venv\Scripts\python.exe`。
- **WSL2 保活**：执行真实 `docker_wsl` / MySQL / Redis 操作前需先挂一个后台 `wsl -d Ubuntu-E -e sleep 600` 防止 WSL2 空闲休眠，结束后立即取消。
- **固定镜像 ID**：`tracecode-sandbox:py311` → `sha256:26100a989b5efedf111e71a0ffd11f566f1f2ff21240b61e0430d135422f378e`。
- **桌面冒烟端口**：`desktop/smoke.py` 默认使用独立端口 **`18799`** 与临时 `TRACECODE_HOME`，不干扰常驻 `8799`。
- **可选环境变量**：
  - `TRACECODE_SANDBOX_BACKEND=docker_wsl|docker_local|local_temp`
  - `TRACECODE_DOCKER_REUSE_CONTAINER=0|1`（默认 `0`）
  - `TRACECODE_DEFAULT_PROJECT_PATH=<可选本地项目路径>`（默认空）

---

## 5. 未提交工作树分布（47 modified + 28 untracked）

| 模块 | 主要改动 / 新增文件 | 负责方 |
|---|---|---|
| **Runtime / Tools / CLI** | `tracecode/cli.py`（新）、`scripts/run_cli.py`、`pyproject.toml`（注册 `tracecode` 脚本）、`tracecode/runtime/{loop,hooks,permissions,subagent,workspace}.py`、`tracecode/tools/{__init__,ast_tools,execution}.py`、`tracecode/config.py`、`tracecode/mcp/client.py` | AGY + Codex（`loop.py` 辅助预算中止由 Codex 补，`enable_run_python`/Rule 6/去硬编码/版本统一由 AGY 补） |
| **Sandbox** | `tracecode/sandbox/{docker_wsl,docker_local}.py`（长驻容器复用 + 本地文件安全防护）、`docker/Dockerfile.sandbox`、`.github/workflows/quality.yml` | AGY + Codex |
| **Control Plane / Verification** | `tracecode/server/{app,verification}.py`、`tracecode/eval/{benchmark,verification}.py`（`ApplyPrecondition` 快照+补丁双 SHA-256 锁） | Codex（`app.py` 版本号 `3.3.0` 由 AGY 统一） |
| **Dual Frontends / Desktop** | `web/src/{App.tsx,types.ts,views/AblationTab.tsx,views/HoldoutPanel.tsx,views/HoldoutPanel.css,data/showcase_bundle.json}`、`workbench-web/src/{App.tsx,types.ts,utils/api.ts,components/{InspectorDrawer,PatchVerification}.tsx}`、`workbench-web/tests/`、`desktop/{build_sidecar.py,smoke.py,src-tauri/{Cargo.toml,Cargo.lock,tauri.conf.json,src/lib.rs}}` | Codex 主导（版本号 `3.3.0` 由 AGY 统一） |
| **Benchmarks & Scripts** | `benchmarks/holdout/`、`benchmarks/results/sandbox_latency.json`、`benchmarks/upstream/evidence/{suite_runs_v32,v31_vs_v32_comparison,suite_runs_v33_ablation,v31_v32_v33_ablation}.json`、`scripts/{check_claims,run_holdout,score_holdout,probe_humanize,bench_sandbox_pool,run_upstream_eval,replay_upstream_suite,verify_upstream_suite,export_showcase_data,audit_secrets}.py` | Codex（holdout / check_claims / audit_secrets）+ AGY（bench_sandbox_pool / v33 ablation） |
| **Tests** | `tests/{test_cli,test_persistent_container,test_v32_upgrades,test_auxiliary_budget,test_claims,test_docker_local_files,test_upstream_publish,test_run_holdout,test_score_holdout}.py` 及更新的 `test_project_followups.py`、`test_v3_runtime_and_distributed.py`、`test_verification.py`、`test_workspace_service.py` | 双方共同覆盖 |
| **Docs** | `README.md`、`docs/{ARCHITECTURE,HANDOFF,COLLABORATION,RESUME_PROJECT_PLAYBOOK}.md`、`docs/postmortems/packaging_1504.md` | 双方同步 |

---

## 6. 快速验收命令（PowerShell 5.1）

```powershell
Set-Location D:\tracecode

# 1. 只读离线核账（原 13 条 + V3.2 6 对 + V3.0/V3.1 矩阵）
.\.venv\Scripts\python.exe -B scripts\check_claims.py

# 2. 只读核对 Codex 冻结留出集
.\.venv\Scripts\python.exe -B scripts\score_holdout.py benchmarks\holdout\evidence.json

# 3. 密钥零泄漏扫描（含 holdout）
.\.venv\Scripts\python.exe -B scripts\audit_secrets.py

# 4. 桌面端构建产物冒烟测试（独立端口 18799，退出自动释放）
.\.venv\Scripts\python.exe -B desktop\smoke.py

# 5. 核心回归测试（14 个测试文件，无需联网或 LLM）
.\.venv\Scripts\python.exe -B -m pytest -q tests\test_cli.py tests\test_persistent_container.py tests\test_v32_upgrades.py tests\test_v3_runtime_and_distributed.py tests\test_docker_local_sandbox.py tests\test_docker_local_files.py tests\test_workspace_service.py tests\test_mcp_integration.py tests\test_server_api.py tests\test_claims.py tests\test_auxiliary_budget.py tests\test_upstream_publish.py tests\test_score_holdout.py tests\test_run_holdout.py
```

---

## 7. 推荐下一步（按 ROI 排序）

### P0：收口提交与公开仓卫生（`$0.00` LLM）
1. 人工快速审阅 `git diff`，按明确文件列表提交为单个干净的 **`v3.3.0`** checkpoint（**排除** `web/tsconfig.tsbuildinfo`、`benchmarks/upstream/evidence/raw_suite_runs_v33_ablation/`、`data/*.db*`、`.env`、`期末作业交付/` 与构建产物）。
2. 如准备公开 GitHub 求职仓库：另建精简发布分支或清理 `期末作业交付/`、`docs/COLLABORATION.md` 与 `docs/audits/audit4_prompt.txt`，并将 `web/` 与 `workbench-web/` 的定位在首屏交代清楚。

### P1：把外部基准从“可信”拉到“有压倒性说服力”
1. **扩充冻结留出集**：基于 `benchmarks/holdout/` 的预注册流程，将留出规模扩到 **20–30 题多仓公开任务（如 SWE-bench Verified 子集，支持 per-repo Docker 镜像）**，并将 `humanize` 自定义前后缀边界用例预注册进回归组。
2. **多模型 + 官方基线对照**：增加至少 1 个公认模型（如 DeepSeek / Qwen3-Coder / Claude）与**官方上游 `mini-SWE-agent`** 同条件对照（注意当前 `miniswe` 是自写简化基线）。
3. **补强一个技术深水区**（按主投岗位三选一，避免继续横向堆功能）：
   - **Agent/算法岗**：将 `ast_tools.py` 升级为 Tree-sitter / LSP 符号引用图，把静态 `ComplexityRouter` 升级为失败/复杂度信号触发的动态升级路由。
   - **AI Infra 岗**：在原生 Linux Docker 下实测 `TRACECODE_DOCKER_REUSE_CONTAINER=1` 并做容器预热池（消除 `wsl.exe` 跨进程开销），同时解决 `repo_intel` MCP 读宿主机快照 vs 沙箱工作树的视图割裂。
   - **后端岗**：把单进程 `RunManager` 拆为 API 网关 + 多独立 Worker 进程（Redis Streams Consumer Group + 租约心跳 + `kill -9` 故障接管），用 Locust/k6 补齐像样的并发压测报告。

### P2：个人掌控力闭环
- 亲手通读 4 个核心文件：[loop.py](../tracecode/runtime/loop.py)、[context.py](../tracecode/runtime/context.py)、[event_bus.py](../tracecode/server/event_bus.py)、[workspace.py](../tracecode/runtime/workspace.py)，并结合 [ARCHITECTURE.md](ARCHITECTURE.md)、[packaging_1504.md](postmortems/packaging_1504.md) 和 [RESUME_PROJECT_PLAYBOOK.md](RESUME_PROJECT_PLAYBOOK.md) 演练面试深挖题。

---

## 8. 必读文档索引

- 架构与诚实边界：[`docs/ARCHITECTURE.md`](ARCHITECTURE.md)
- 失败根因复盘：[`docs/postmortems/packaging_1504.md`](postmortems/packaging_1504.md)
- 简历写法与 15 道面试题：[`docs/RESUME_PROJECT_PLAYBOOK.md`](RESUME_PROJECT_PLAYBOOK.md)
- 跨 Agent 协作流水：[`docs/COLLABORATION.md`](COLLABORATION.md)
- 冻结留出集说明：[`benchmarks/holdout/README.md`](../benchmarks/holdout/README.md)
- 项目总入口：[`README.md`](../README.md)
