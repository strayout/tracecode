# TraceCode v3.0 — 面向真实软件工程任务的高可靠、低成本、可验证编程 Agent 运行时与评测平台

TraceCode 是一个**纯 Python 从零手写**（不依赖 LangChain/LangGraph）的编程 Agent 运行时、生产级控制面、双阶段防作弊评测平台与双前端桌面工作台。完整打通：**Agent 核心循环 → L1–L4 上下文压缩 → 只读并发批处理 → 先读后改哈希校验 → 复杂度路由与子代理 → stdio MCP 扩展 → 断网只读 Docker 沙箱 → 事务级补丁应用/回滚 → MySQL 8 + Redis 7 Streams 控制面 → Claude 风格工作台 (`/`) + 评测控制台 (`/console`) → Tauri 2 桌面客户端**。

## 核心架构

```mermaid
flowchart LR
    WB["Claude 风格工作台 (/) & Tauri 2"]
    CON["评测与回放控制台 (/console)"]
    CLI["CLI (scripts/run_cli.py)"]
    API["FastAPI v3 控制面 (HTTP / SSE / CSRF Origin Guard)"]
    Redis[("Redis 7 Streams\nSSE 无损补发 / Lua 原子 HITL")]
    MySQL[("MySQL 8.0 (InnoDB)\n轨迹 / 审批审计 / 检查点 / 幂等")]
    RT["AgentRuntime v3 (纯 Python)\nL1-L4 压缩 · 并发只读 · 路由 · 子代理 · Hooks"]
    MCP["stdio MCP Client\n(repo_intel · fail-closed 白名单)"]
    SB["WSL2 硬隔离 Docker\n--network=none --read-only --cap-drop=ALL"]
    EV["Stage A/B 防作弊评测 + 配对回归门禁\n独立工作树隐藏测试 · 零 LLM 补丁复验"]

    WB <-->|"HTTP / SSE (Last-Event-ID)"| API
    CON <-->|"HTTP / SSE"| API
    CLI --> RT
    API <--> Redis
    API <--> MySQL
    API <--> RT
    RT <--> MCP
    RT <--> SB
    RT --> EV
```

## 关键实测成果（全部可溯源）

### 1. 多套件真实 Docker 评测（`gpt-6.3-astra`，`--network=none --read-only`）

| 套件 | 规模 | 关键结果 | 证据 |
|---|---|---|---|
| **V3 Real-World Multi-Trial** | 8 题 × 2 模式 × 3 轮 = **48 次** | **TraceCode `text`：24/24 Pass@1 (100.0%)**，22,135 avg tok，**¥0.3628/题** vs `miniswe`：20/24 Pass@1 (83.3%)，23,908 avg tok，¥0.4996/题（**+16.7 pp Pass@1、-27.4% 单题成功成本**） | [`benchmarks/results/v3_eval/summary.json`](benchmarks/results/v3_eval/summary.json) |
| **V3 Long-Horizon 大仓库**（612–1,002 LOC） | 6 题 × 3 模式 = **18 次** | `text` **6/6**（310,358 tok, ¥5.16） · `explore` 5/6（主 437,825 + 子 63,904 = 501,729 tok, `paired_gate: FAIL`） · `auto` 5/6（主 352,524 + 子 35,149 = 387,673 tok） | [`benchmarks/results/v3_eval/subagent_token_accounting.json`](benchmarks/results/v3_eval/subagent_token_accounting.json) |
| **V3 Recovery 恢复陷阱集** | 6 题 × 3 模式 = **18 次** | `text` **6/6**（¥2.62） · `auto` **6/6**（¥2.79） · `goal`（LLM Stop 裁判）**6/6**（¥5.85 = `2.23×` 成本） | [`benchmarks/results/v3_eval/paired_gates.json`](benchmarks/results/v3_eval/paired_gates.json) |
| **V2.0 → V2.1 压力与真实缺陷** | `v2_stress` 6 题 + `realworld` 8 题 = **28 次** | `v2_stress`：V2.0 `5/6` (229k tok) → **V2.1 `6/6` (162k tok, `-29.1%`, 省 12.1s)**；`realworld`：V2.1 **`8/8`**（省 **47.4s**）vs `miniswe` `6/8` | [`benchmarks/results/v2_eval/report.md`](benchmarks/results/v2_eval/report.md) |
| **Slice 2 三模式消融** | 12 题 × 3 模式 = **36 次** | `oneshot` 11/12 (4,788 tok) · `text` **12/12** (26,238 tok) · `ast` **12/12** (29,107 tok, 小仓 `+10.93%`) | [`benchmarks/results/slice2/report.md`](benchmarks/results/slice2/report.md) |
| **真实上游开源 Bug `mahmoud/boltons #513`** | 2 轮预算，零 LLM 复验 | Round 2：`text` 14 步 113,645 tok (¥1.80) vs **`ast` 7 步 55,256 tok (`-51.4%`, ¥0.91)**；**4/4 `patch_sha256` 与判定零模型复验一致** | [`benchmarks/upstream/evidence/runs.json`](benchmarks/upstream/evidence/runs.json) |

### 2. 后端工程压力与安全闭环

- **MySQL 8.0 + Redis 7 Streams 端到端压测**（[`benchmarks/results/backend_stress.json`](benchmarks/results/backend_stress.json)）：10 线程写 40 条轨迹达 **42.7 QPS**（P50 62 ms / P95 703 ms / P99 750 ms，0 死锁）；**50 并发 HTTP 幂等风暴** `1×201 / 49×200 / 0 重复执行 / 冲突 409`；Redis Streams `XREAD` **250.9 eps**（P95/P99 16 ms），断线后 **125/125 无损补发 + 50 live tail**；检查点恢复 **20/20** + 真实 Agent 崩溃续跑通过。
- **OpenHarmony RAG 事务级 Git 应用/回滚验证**（[`benchmarks/results/real_project_demo/git_apply_rollback_proof.json`](benchmarks/results/real_project_demo/git_apply_rollback_proof.json)）：跨进程锁、fsync 备份清单、外部改动冲突拒绝、字节级 SHA-256 精确回滚、二次回滚拒绝。
- **独立对抗性审计**：5 轮审计全部闭合（最新 [Audit #5](docs/audits/v3_audit.md)：`PASS (Post-Fix Verified)`），`repo_intel` MCP fail-closed 根目录白名单 + 子代理用量回卷 + CSRF Origin 守卫 + Windows Sidecar 进程树回收。

## 文档索引

- **简历与面试实战手册（`D:\cc-code` 迁移账本 + 成果总表 + 3 套 STAR 模板 + 15 题问答）**：[`docs/RESUME_PROJECT_PLAYBOOK.md`](docs/RESUME_PROJECT_PLAYBOOK.md)
- **跨 Agent 协作记录**：[`docs/COLLABORATION.md`](docs/COLLABORATION.md)
- **Audit #5 对抗性审计与结项报告**：[`docs/audits/v3_audit.md`](docs/audits/v3_audit.md)

## 快速启动

```powershell
# 1. 启动实时控制面 + 双前端（/ Claude 风格工作台，/console 评测控制台）
.\start_console.bat
# http://127.0.0.1:8799/         -> Claude 风格本地编程工作台 (workbench-web/dist)
# http://127.0.0.1:8799/console  -> 评测与回放审计控制台 (web/dist)

# 2. 单文件离线浏览（零依赖，无需后端）
# 双击 web\dist\index.html 或 workbench-web\dist\index.html

# 3. 启用生产级 MySQL 8 + Redis 7 Streams（WSL2 Ubuntu-E）
wsl -d Ubuntu-E -e sh -c "sed 's/\r$//' /mnt/d/tracecode/docker/infra_up.sh | bash"
$env:TRACECODE_STORAGE_BACKEND="mysql"
$env:TRACECODE_MYSQL_URL="mysql+pymysql://tracecode:tracecode_dev@127.0.0.1:3306/tracecode"
$env:TRACECODE_EVENT_BUS="redis"
$env:TRACECODE_REDIS_URL="redis://127.0.0.1:6379/0"
.\.venv\Scripts\python.exe scripts\start_server.py --enable-mcp

# 4. 离线复验与配对回归门禁（0 LLM 调用）
.\.venv\Scripts\python.exe scripts\replay_boltons.py
.\.venv\Scripts\python.exe scripts\compare_runs.py benchmarks\results\v3_eval\recovery benchmarks\results\v3_eval\recovery --baseline-mode text --candidate-mode auto --allow-config-change

# 5. 运行测试、重建 Sidecar / Tauri 2 桌面端、零密钥审计
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe desktop\build_sidecar.py
.\.venv\Scripts\python.exe scripts\audit_secrets.py
```

## 目录结构

- `tracecode/` — 核心源码（`llm/`、`runtime/`、`tools/`、`mcp/`、`sandbox/`、`storage/`、`server/`、`eval/`）
- `workbench-web/` — Claude 风格 React 19 + TS 5.8 本地编程工作台（`/`，`vite-plugin-singlefile`）
- `web/` — React 19 + TS 评测与回放审计控制台（`/console`，`vite-plugin-singlefile`）
- `desktop/` — Tauri 2 桌面客户端 + PyInstaller 自包含 Sidecar（内置 `repo_intel` MCP）
- `benchmarks/` — 5 套自建套件（`tasks/`、`tasks_v2/`、`tasks_realworld/`、`tasks_longhorizon/`、`tasks_recovery/`）+ 上游真实缺陷 `upstream/boltons-513` + 实测结果 `results/`
- `scripts/` — 启动、评测、配对门禁、上游复验、压测与零密钥审计脚本
- `tests/` — 全量单测、集成测试、事务回滚、配对门禁与分布式恢复测试
- `docs/` — 简历手册、协作记录、对抗性审计报告与双前端实测截图
