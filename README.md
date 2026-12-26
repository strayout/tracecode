# TraceCode v3.1 — 高可靠、低成本、可验证编程 Agent 运行时与多仓评测平台

TraceCode 是一个**纯 Python 从零手写**（不依赖 LangChain/LangGraph）的编程 Agent 运行时、生产级控制面、双阶段防作弊评测平台与双前端桌面工作台。完整打通：**Agent 核心循环 → L1–L4 上下文压缩 → 只读并发批处理 → 先读后改哈希校验 → 数据驱动 4 档复杂度路由与隔离只读子代理 → stdio MCP 扩展 → 跨平台断网只读 Docker 沙箱（WSL2 & 原生 `docker_local`）→ 事务级补丁应用/回滚 → MySQL 8 + Redis 7 Streams 控制面 → Claude 风格工作台 (`/`) + 评测控制台 (`/console`) → Tauri 2 桌面客户端**。

## 核心架构

```mermaid
flowchart LR
    WB["Claude 风格工作台 (/) & Tauri 2"]
    CON["评测与回放控制台 (/console)"]
    CLI["CLI (scripts/run_cli.py)"]
    API["FastAPI 控制面 (HTTP / SSE / CSRF Origin Guard)"]
    Redis[("Redis 7 Streams\nSSE 无损补发 / Lua 原子 HITL")]
    MySQL[("MySQL 8.0 (InnoDB)\n轨迹 / 审批审计 / 检查点 / 幂等")]
    RT["AgentRuntime v3.1 (纯 Python)\nL1-L4 压缩 · 并发只读 · 4 档路由 · 子代理 · Hooks"]
    MCP["stdio MCP Client\n(repo_intel · fail-closed 白名单)"]
    SB["硬化 Docker 沙箱 (docker_wsl / docker_local)\n--network=none --read-only --cap-drop=ALL"]
    EV["Stage A/B 防作弊评测 + 配对回归门禁\n4 仓真实开源 PR · 13/13 零 LLM 复验"]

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
| **V3 Real-World Multi-Trial** | 8 题 × 2 模式 × 3 轮 = **48 次** | **TraceCode `text`：24/24 Pass@1（100.0%）**，22,135 avg tok，**¥0.3628/题** vs `miniswe`：20/24 Pass@1（83.3%），23,908 avg tok，¥0.4996/题（**+16.7 pp Pass@1、-27.4% 单题成功成本**） | [`benchmarks/results/v3_eval/summary.json`](benchmarks/results/v3_eval/summary.json) |
| **V3.0 → V3.1 路由闭环校准** | `longhorizon`（612–1,002 LOC）**6 题** | V3.0 `auto`：5/6（端到端 `4/6`，真实 387,673 tok）→ **V3.1 校准 `auto`：`6/6`（端到端 `6/6`，285,746 tok，`-26.29%` Token / `-28.08%` 成本，`paired_gate: PASS`）** | [`router_v30_to_v31_gate.json`](benchmarks/results/v3_eval/router_v30_to_v31_gate.json) |
| **V3 Recovery 恢复陷阱集** | 6 题 × 3 模式 = **18 次** | `text` **6/6**（¥2.62）· `auto` **6/6**（¥2.79）· `goal`（LLM Stop 裁判）**6/6**（¥5.85 = `2.23×` 成本） | [`paired_gates.json`](benchmarks/results/v3_eval/paired_gates.json) |
| **V2.0 → V2.1 压力与真实缺陷** | `v2_stress` 6 题 + `realworld` 8 题 = **28 次** | `v2_stress`：V2.0 `5/6` (229k tok) → **V2.1 `6/6` (162k tok, `-29.1%`, 省 12.1s)**；`realworld`：V2.1 **`8/8`**（省 **47.4s**）vs `miniswe` `6/8` | [`benchmarks/results/v2_eval/report.md`](benchmarks/results/v2_eval/report.md) |
| **Slice 2 三模式消融** | 12 题 × 3 模式 = **36 次** | `oneshot` 11/12 (4,788 tok) · `text` **12/12** (26,238 tok) · `ast` **12/12** (29,107 tok, 小仓 `+10.93%`) | [`benchmarks/results/slice2/report.md`](benchmarks/results/slice2/report.md) |

### 2. 四仓真实上游开源历史 PR 基准（SHA-256 锁定 + **13/13 零 LLM 复验一致**）

| 任务（License / 模块规模） | `text` | `ast` | `miniswe` | 结论 |
|---|---|---|---|---|
| **`boltons #513`** (BSD-3, `ioutils.py`, R2) | PASS · 113,645 tok · ¥1.80 | **PASS · 55,256 tok (`-51.4%`) · ¥0.91** | — | 跨多方法类修复，AST 减半 |
| **`bottle #1449`** (MIT, `bottle.py` **4,674 LOC**) | **PASS · 15,576 tok · ¥0.24 · 44.7s** | PASS · 19,260 tok · ¥0.29 · **39.5s** | PASS · 13,584 tok · ¥0.26 · 124.1s | TraceCode 提速 **`2.8–3.1×`** |
| **`boltons #475`** (BSD-3, `strutils.py` **1,388 LOC**) | PASS · 27,734 tok · ¥0.42 | PASS · 43,727 tok · ¥0.65 | **PASS · 11,219 tok · ¥0.18** | 单行正则修复，`text`/极简更省 |
| **`packaging #1504`** (Apache/BSD, `ranges.py` **2,342 LOC**) | FAIL (`hidden_failed`) | FAIL (`hidden_failed`) | FAIL (`hidden_failed`) | 362 条隐藏断言击败全部 Agent（**基准未饱和**） |

证据：[`benchmarks/upstream/evidence/runs.json`](benchmarks/upstream/evidence/runs.json)（`4/4` 零 LLM 复验）· [`benchmarks/upstream/evidence/suite_runs.json`](benchmarks/upstream/evidence/suite_runs.json)（`9/9` 零 LLM 复验）

### 3. 后端压测、安全闭环与审计

- **MySQL 8.0 + Redis 7 Streams**（[`backend_stress.json`](benchmarks/results/backend_stress.json)）：10 线程写 **42.7 QPS**（0 死锁）；50 并发幂等 `1×201 / 49×200 / 0 重复 / 冲突 409`；Redis Streams `XREAD` **250.9 eps**（P95/P99 16 ms，**125/125 无损补发**）；检查点恢复 **20/20** + 真实 Agent 崩溃续跑通过。
- **OpenHarmony RAG 事务级 Git 应用/回滚**（[`git_apply_rollback_proof.json`](benchmarks/results/real_project_demo/git_apply_rollback_proof.json)）：冲突拒绝、字节级 SHA-256 精确回滚、二次回滚拒绝。
- **5 轮对抗性审计全项闭合**（含 `L-V3-2`、`L-V3-3`、`L-V3-6`，见 [`docs/audits/v3_audit.md`](docs/audits/v3_audit.md)）。

## 文档索引

- **简历与面试实战手册**：[`docs/RESUME_PROJECT_PLAYBOOK.md`](docs/RESUME_PROJECT_PLAYBOOK.md)
- **跨 Agent 协作记录**：[`docs/COLLABORATION.md`](docs/COLLABORATION.md)
- **Audit #5 结项报告**：[`docs/audits/v3_audit.md`](docs/audits/v3_audit.md)

## 快速启动

```powershell
# 1. 启动实时控制面 + 双前端（/ Claude 风格工作台，/console 评测控制台）
.\start_console.bat

# 2. 零花费离线复验 4 仓真实开源基准（0 LLM 调用）
.\.venv\Scripts\python.exe scripts\replay_boltons.py
.\.venv\Scripts\python.exe scripts\replay_upstream_suite.py

# 3. 运行 V3.0 → V3.1 路由校准离线配对门禁
.\.venv\Scripts\python.exe scripts\compare_runs.py benchmarks\results\v3_eval\longhorizon benchmarks\results\v3_eval\longhorizon_v31_auto\longhorizon --baseline-mode auto --candidate-mode auto --allow-config-change

# 4. 跨平台原生 Docker 后端（Linux / macOS / Windows Docker Desktop，无需 WSL）
$env:TRACECODE_SANDBOX_BACKEND="docker_local"

# 5. 运行全量测试与零密钥审计
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts\audit_secrets.py
```

## 目录结构

- `tracecode/` — 核心源码（`llm/`、`runtime/`、`tools/`、`mcp/`、`sandbox/{base,local_temp,docker_wsl,docker_local}.py`、`storage/`、`server/`、`eval/`）
- `workbench-web/` — Claude 风格 React 19 + TS 5.8 工作台（`/`，含 V3.1 遥测芯片）
- `web/` — React 19 + TS 评测与回放审计控制台（`/console`，含 4 仓真实开源与路由校准大盘）
- `desktop/` — Tauri 2 桌面客户端 + PyInstaller 自包含 Sidecar（内置 `repo_intel` MCP）
- `benchmarks/` — 5 套自建套件 + 4 个真实上游开源 PR（`boltons #513/#475`、`bottle #1449`、`packaging #1504`）+ 实测结果
- `scripts/` — 启动、评测、配对门禁、上游验证与零 LLM 复验、压测与零密钥审计脚本
- `tests/` — 全量单测、集成测试、跨平台沙箱、事务回滚、配对门禁与分布式恢复测试
- `docs/` — 简历手册、协作记录、对抗性审计报告与双前端实测截图
