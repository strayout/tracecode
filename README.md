# TraceCode v2.0 — 面向真实软件工程任务的高可靠、低成本、可验证编程 Agent 运行时与评测平台

TraceCode 是一个**纯 Python 从零手写**的编程 Agent 运行时与可信评测平台：不依赖 LangChain/LangGraph 黑盒编排，完整打通了 **Agent 核心执行循环 → 四级上下文压缩 → 只读并发批处理 → 先读后改哈希校验 → stdio MCP 扩展 → 断网只读 Docker 沙箱 → 双阶段防作弊评测 → MySQL 8 + Redis 7 Streams 生产控制面 → React 19 三栏工作台 → Tauri 2 桌面客户端**。

## 核心架构

```mermaid
flowchart LR
    UI["CLI / React 19 三栏工作台 / Tauri 2 桌面端"]
    API["FastAPI 控制面 (无状态 HTTP / SSE)"]
    Redis[("Redis 7 Streams\nSSE 断线补发 / 分布式 HITL")]
    MySQL[("MySQL 8.0 (InnoDB)\n轨迹 / 审批审计 / 检查点 / 幂等")]
    RT["AgentRuntime v2 (纯 Python)\nL1-L4 压缩 · 并发只读 · Hooks · 权限引擎"]
    MCP["stdio MCP Client\n(repo_intel_server · 宿主权限覆盖)"]
    SB["WSL2 硬隔离 Docker\n--network=none --read-only --cap-drop=ALL"]
    EV["Stage A/B 双阶段防作弊评测\nDiff 审计剥离 + 干净容器隐藏测试"]

    UI <-->|"HTTP / SSE (Last-Event-ID)"| API
    API <--> Redis
    API <--> MySQL
    API <--> RT
    RT <--> MCP
    RT <--> SB
    RT --> EV
```

## 六大核心工程机制（沉淀自 `D:\cc-code` 参考架构）

| 机制 | 模块位置 | 解决的工程问题 |
| --- | --- | --- |
| L1–L4 多级上下文压缩 | `tracecode/runtime/context.py` | 超 6K 输出落盘为 Artifact 并提供 `read_artifact`；微压缩旧结果；结构化摘要严守不劈开 `tool_call/tool` 配对；413 响应式压缩自愈 |
| 先读后改 + SHA-256 防脏写 | `tracecode/tools/filesystem.py` | 强制编辑前 `read_file`，写入前比对文件哈希；内置弯引号/尾空白容错、空行清理及差异行号 Diff 提示 |
| 只读工具并发批处理 | `tracecode/runtime/loop.py` | 同轮连续只读工具通过 `ThreadPoolExecutor` 并发执行，写/测试保持串行屏障，严格按原顺序回填并计量节省墙钟耗时 |
| Hooks 与三级权限引擎 | `tracecode/runtime/hooks.py` / `permissions.py` | `PreToolUse`/`PostToolUse`/`Stop` 解耦护栏；权限遵循 `deny > ask > allow`（`default` / `accept_edits` / `plan_readonly`） |
| 循环熔断与编辑自修复 | `tracecode/runtime/hooks.py` | 3 次同参/同批熔断 + `A→B→A→B` 乒乓死循环检测；中止/熔断时补齐占位 `tool_result` 保证历史合法 |
| 精细可观测与指纹缓存 | `tracecode/models.py` / `eval/benchmark.py` | 拆账 `llm_ms` / `tool_exec_ms` / `approval_wait_ms`，追踪 `cached_prompt_tokens` 命中率与结构化 `failure_category`，缓存键含配置+代码哈希 |

## 目录结构

- `tracecode/` — 核心源码（`llm/`、`runtime/`、`tools/`、`mcp/`、`sandbox/`、`storage/`、`server/`、`eval/`）
- `benchmarks/` — 3 套可复现评测集（`tasks/` 12 题、`tasks_v2/` 6 题压力套件、`tasks_realworld/` 8 题真实开源缺陷）及实测结果 `results/`
- `web/` — React 19 + TypeScript 三栏 Studio 控制台（`vite-plugin-singlefile` 产出零外链单文件 `web/dist/index.html`）
- `desktop/` — Tauri 2 原生桌面端 + PyInstaller Sidecar 构建脚本
- `docker/` — 硬化沙箱镜像与 MySQL 8 + Redis 7 部署脚本
- `tests/` — 全量单测、回归测试、Docker 沙箱、MCP、MySQL/Redis 并发与崩溃恢复测试
- `docs/audits/` — 历轮 Codex CLI 独立对抗性审计报告

## 快速启动

```powershell
# 1. 启动单文件离线控制台（零依赖，无需后端）
# 双击 web\dist\index.html 或 期末作业交付\02_项目作品展示网站\index.html

# 2. 启动实时控制面（默认 SQLite/InMemory，自动兼容 MySQL/Redis）
.\start_console.bat
# 访问 http://127.0.0.1:8799/

# 3. 启用生产级 MySQL 8 + Redis 7 Streams（WSL2 Ubuntu-E）
wsl -d Ubuntu-E -e sh -c "sed 's/\r$//' /mnt/d/tracecode/docker/infra_up.sh | bash"
$env:TRACECODE_STORAGE_BACKEND="mysql"
$env:TRACECODE_MYSQL_URL="mysql+pymysql://tracecode:tracecode_dev@127.0.0.1:3306/tracecode"
$env:TRACECODE_EVENT_BUS="redis"
$env:TRACECODE_REDIS_URL="redis://127.0.0.1:6379/0"
.\.venv\Scripts\python.exe scripts\start_server.py --enable-mcp

# 4. CLI 直接运行本地真实项目（安全隔离副本）
.\.venv\Scripts\python.exe scripts\run_cli.py --project <项目目录> --prompt "修复..." --enable-mcp

# 5. 运行全量测试与后端压测
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe scripts\bench_backend.py
```

## 实测数据索引（全部可溯源）

- **MySQL 8 + Redis 7 压测**：[`benchmarks/results/backend_stress.json`](benchmarks/results/backend_stress.json)（42.7 QPS 零死锁、50 并发幂等 1/49/0、Redis Streams 365.6 eps 且 125/125 无损补发、检查点 20/20 恢复）
- **Slice 2 三模式消融（36 次真实运行）**：[`benchmarks/results/slice2/report.md`](benchmarks/results/slice2/report.md)
- **V2 压力套件 & mini-SWE-agent 对决**：[`benchmarks/results/v2_eval/report.md`](benchmarks/results/v2_eval/report.md)
- **OpenHarmony RAG 真实项目实战闭环**：[`benchmarks/results/real_project_demo/apply_rollback_proof.json`](benchmarks/results/real_project_demo/apply_rollback_proof.json)
