# TraceCode v2.1 — Audit #4

## Verdict — `FAIL`

**评测数据的核心数值可信，但权限、回滚安全、评测可复现性和桌面端集成仍有阻断性问题。**

| 审计模块 | 结论 | 主要问题 |
|---|---|---|
| Runtime v2.1 | `PASS_WITH_FINDINGS` | Stop Hook、取消执行、权限记录 |
| Storage & Event Bus | `FAIL` | 跨进程审批、恢复权限、SSE 重连 |
| Workspace & Sandbox | `FAIL` | 路径边界、回滚覆盖、秘密文件排除 |
| Evaluation Integrity | `FAIL` | 缓存指纹不完整、基线漂移、归因证据不足 |
| Web Console & Desktop | `FAIL` | 桌面端 API 路由、测试结果误报 |
| 原始数据与汇总数值 | `PASS_WITH_FINDINGS` | v2.0 备份汇总不完整 |

**审计方式**：只读检查当前工作树，包括已有未提交修改。独立解析 112 个评测 JSON 文件（56 对 trace/eval），重算指纹、汇总和版本差值。未修改文件，未读取 `.env` 内容，未启动服务、运行测试或重新构建。

---

# HIGH

### H1. Checkpoint 恢复直接提升权限

`tracecode/server/manager.py:410-454`

**证据**

```python
require_approval=False,
permission_mode="accept_edits",
backend=self.settings.sandbox_backend,
```

原运行即使采用 `plan_readonly` 或强制人工审批，恢复后也会自动允许源码编辑，并可能切换沙箱后端。

**修复**：持久化原始权限模式、审批要求和沙箱配置。恢复时继承原策略，禁止隐式提权。

### H2. MCP 主机策略存在放行漏洞

`tracecode/runtime/permissions.py:120-145`  
`tracecode/mcp/client.py:334-364`  
`tracecode/mcp/repo_intel_server.py:43-62,82-92`

**证据**

- MCP 默认策略为 `ask`，无审批回调时直接转为 `allow`。
- 显式 `allow` 在 `plan_readonly` 检查之前返回。
- MCP 注册使用原始名称查询策略，运行时使用规范化后的名称查询，策略身份可能不一致。
- 内置 `repo_intel` 接受模型提供的绝对 `repo_dir`，未绑定当前项目根目录。

因此，忽略外部 `readOnlyHint` 的实现虽然正确，实际授权边界仍不完整。

**修复**：统一使用注册时确定的工具身份；无审批能力时将 `ask` 转为拒绝；独立声明可信只读能力；由宿主注入并验证项目根目录。

### H3. 工作区路径边界检查不可靠

`tracecode/runtime/workspace.py:63-70,257-285,301-314`  
`tracecode/runtime/context.py:130-133`

**证据**

```python
if not str(src).startswith(str(root.resolve())):
```

字符串前缀无法证明目录包含关系。备份、最终写入和回滚阶段也没有统一执行解析后的路径检查。

此外，回滚直接信任项目内的 `manifest.json`，仅重新执行词法路径检查，未重新检查秘密路径和物理目录边界。

**修复**：统一使用解析后的 `Path.is_relative_to()` 或 `relative_to()`；对 staging、备份、写入、删除、回滚分别验证；拒绝链接和 Windows junction。

### H4. 回滚可能覆盖用户后续修改，并错误报告成功

`tracecode/runtime/workspace.py:249-288,290-325`  
`web/src/views/WorkbenchTab.tsx:549-566,1480-1486`

**证据**

- 重复应用时直接删除已有备份目录。
- 完成实际写入前，manifest 已标记 `applied=True`。
- 文件写入中途失败，没有自动恢复。
- 回滚不检查应用后文件是否再次被修改。
- 缺失备份文件时跳过恢复，最终仍设置 `rolled_back=True`。
- 已回滚的 manifest 可以再次执行回滚。

**修复**：记录应用前后 SHA-256；回滚前完整校验备份及当前文件；检测冲突时拒绝覆盖；使用事务状态和失败补偿，保留独立备份版本。

### H5. 秘密文件排除范围与声明不符

`tracecode/sandbox/base.py:40-55`  
`tracecode/runtime/permissions.py:12-14`  
`tracecode/sandbox/local_temp.py:40-53,91,110`  
`tracecode/tools/filesystem.py:225-235`

**证据**

现有正则只匹配 `.env` 和 `.env.<suffix>`，没有覆盖完整的 `.env*`。

另外：

- `local_temp` 使用 `copytree(..., symlinks=False)`，会跟随符号链接复制目标内容。
- `search_text` 遍历文件时没有再次执行秘密文件排除检查。
- `.git`、`.venv` 等目录判断区分大小写，与 Windows 文件系统语义不完全一致。

**修复**：集中定义排除策略，在打包、枚举、搜索、读取、编辑、应用补丁时复用。明确拒绝链接、junction 和秘密文件别名。

### H6. 控制平面缺少独立授权边界

`tracecode/server/app.py:125-139,192-201,345-379,468-478`  
`tracecode/runtime/workspace.py:204-215`  
`tracecode/sandbox/base.py:58-84`

**证据**

CORS 使用了明确的来源白名单，但敏感接口没有身份认证或操作授权。`apply` 和 `rollback` 允许覆盖 `target_root`，目标检查只排除少量系统目录，并未要求目标属于该运行绑定的项目。

**修复**：保留 loopback 默认绑定，引入本机会话凭证，限制允许的 Host/Origin；敏感操作绑定已注册项目及原运行，单独授权跨项目操作。

### H7. `local_temp` 不具备执行隔离能力

`tracecode/sandbox/local_temp.py:112-133,151-167`  
`tracecode/eval/miniswe_baseline.py:155-168`  
`scripts/run_v2_eval.py:121-128`

**证据**

本地后端继承宿主完整环境，使用宿主进程执行 Python、pytest 和 shell 命令。临时目录只能隔离工作副本，无法限制宿主文件系统、网络和进程权限。

`miniswe` 允许直接执行模型生成的 shell 命令，因此本地后端尤其需要限制。

**修复**：真实模型运行默认强制 Docker；禁止 `miniswe` 使用非隔离后端；本地模式仅允许明确可信的任务，并使用最小环境变量白名单。

---

# MEDIUM

### M1. 分布式 HITL 仅实现了 Redis 层的单赢家

`tracecode/server/manager.py:801-829`  
`tracecode/server/event_bus.py:236-257`  
`tracecode/server/app.py:53-57`

**证据**

- 审批 API 首先检查进程内 `_live_runs`。请求落到另一 worker 时直接返回 404。
- `SET NX EX` 与 `RPUSH` 分开执行，中间失败会留下已决标记，却没有可消费的审批决定。
- `approval_id` 可省略，无法严格绑定当前审批。

**修复**：将 pending approval 状态存入 Redis；通过 Lua 原子完成状态校验、抢占、投递和 TTL 设置；强制提交 `approval_id`。

### M2. Redis SSE 在终止游标处可能永久等待

`tracecode/server/app.py:412-425`  
`tracecode/server/event_bus.py:200-222`  
`web/src/App.tsx:244-249`

**证据**

当 `Last-Event-ID` 已经是 `stream_end` 时：

1. `XRANGE` 返回空列表。
2. 服务器检查到历史 Stream 存在。
3. 进入 `XREAD`。
4. 已结束运行没有后续事件，只持续产生 heartbeat。

同时前端 `onerror` 主动关闭 EventSource，禁用了浏览器自动重连机制，且没有实现手动恢复。

**修复**：保存终止状态和最后事件 ID；检测已消费的终止事件；前端保留游标并实现有限重连、状态重同步。

### M3. 幂等键未覆盖完整请求语义

`tracecode/server/manager.py:376-390,496-539`  
`tracecode/storage/sqlite_repo.py:229-249`  
`tracecode/storage/mysql_repo.py:215-237`

**证据**

- Workspace 请求哈希遗漏 `session_id`，不同会话可能被错误去重。
- 先预留幂等键，后启动 worker；启动失败没有释放预留。
- SQLite 旧记录缺少 reservation 时直接返回 duplicate，无法验证参数冲突。
- MySQL 捕获 `IntegrityError` 后若查不到 reservation，仍返回候选 ID 的 duplicate。

**修复**：补齐请求指纹，增加 reservation 生命周期；未知冲突直接报错；为失败启动提供可恢复状态。

### M4. 取消或审批中止后，已规划工具仍可能执行

`tracecode/runtime/loop.py:452-456,560-564,587-624,671-704`

**证据**

第一阶段遇到取消或 `abort_run` 时只退出规划循环。第二阶段仍然遍历之前生成的 `planned`，没有在批次启动和串行写入前重新检查取消状态。

**修复**：每个批次及有副作用的调用前检查取消状态；中止后跳过剩余执行并补齐 synthetic tool responses。

### M5. 权限决策审计记录实际为空

`tracecode/runtime/loop.py:271,354-365,478-487,525-534,566-575`

**原始数据实证**

| v2.1 text | 数量 |
|---|---:|
| 运行 | 14 |
| 步骤 | 73 |
| 工具调用 | 160 |
| 持久化 `permission_decisions` | **0** |

示例：

`benchmarks/results/v2_eval/realworld/runs/rw_01_url_header_parser__text.json:58-94,114`

存在四条带 `permission_source` 的工具结果，但该步骤的 `permission_decisions` 为空。

原因是构造 `StepRecord` 后继续修改外部列表，没有将最终列表重新赋给模型字段。

**修复**：直接追加到 `step.permission_decisions`，并增加持久化后的数量一致性断言。

### M6. 测试失败被 Workbench 显示为 PASS

`tracecode/tools/execution.py:23-30`  
`tracecode/tools/registry.py:148-156`  
`tracecode/runtime/loop.py:699-700`  
`web/src/views/WorkbenchTab.tsx:389-395,1228-1229`

**原始数据实证**

| 文件 | 工具状态 | 实际 pytest |
|---|---|---|
| `v2_eval_v20_backup/v2_stress/runs/v2_03_whitespace_indent_trap__text.json:298-300` | `ok=true` | `EXIT=1` |
| `v2_eval_v20_backup/realworld/runs/rw_01_url_header_parser__text.json:517-519` | `ok=true` | `EXIT=2` |

注册器将 handler 正常返回解释为成功，界面直接把这个状态显示为测试通过。超时也存在相同问题。

独立评测器检查了实际退出码，因此本次回归通过率没有因此虚增。

**修复**：将 `exit_code`、`timed_out`、`tests_passed` 结构化存储，区分工具执行成功与测试通过。

### M7. Stop Hook 的触发范围过窄

`tracecode/runtime/hooks.py:73-80,240-266`  
`tracecode/runtime/loop.py:215-216,400-417,696-700`

**证据**

- 叙述提醒与测试提醒共享一次 `nudges_used`。
- 运行过测试后，后续纯计划式回答不再触发叙述提醒。
- 包含完成词的任意文本会跳过检测。
- 测试失败、超时也能令 `ran_tests_after_edit=True`。
- 最后一个允许步骤无法执行提醒。

**修复**：独立维护两类提醒预算；记录最近编辑、测试执行和测试结果；无法继续验证时明确标记未验证状态。

### M8. ReadFileState 未处理删除和空范围读取

`tracecode/tools/filesystem.py:241-258,267-275,341-351`

**证据**

- `start_line` 超过文件总行数时，仍记录完整 SHA-256，实际返回的正文可以为空。
- 已读取文件后来被删除时，`write_file` 将其视为新文件，跳过已有快照的过期检查。
- SHA-256 检查与最终写入之间不具备原子性。

**修复**：拒绝无效读取范围；将不存在状态纳入快照；已有快照对应文件消失时返回 `ERR_STALE_FILE`。

### M9. 评测缓存指纹遗漏关键实验条件

`tracecode/eval/benchmark.py:58-104,301-305,394-395`

**证据**

当前指纹覆盖版本、模型、模式、预算、系统提示和 `repo` 内容，但缺少：

- hidden tests 内容和任务评测配置；
- sandbox backend、镜像、命令超时；
- Stop Hook 开关、工具输出上限；
- evaluator 版本。

缓存命中时仅比较 `trace.config_fingerprint`，没有检查配套 eval 的指纹及运行身份。两个文件也只实现了各自的原子替换。

**修复**：分别计算运行指纹和评测指纹，验证完整 trace/eval 对；使用提交清单保证缓存整体一致性。

### M10. `v1_legacy` 基线存在实际配置漂移

`tracecode/eval/benchmark.py:89-93,338-347`  
`tracecode/runtime/loop.py:181-195`  
`tracecode/tools/filesystem.py:403`  
`tracecode/tools/registry.py:131-147`

**证据**

当前 `read_file` 无条件设置 `output_limit=18000`。关闭 `enable_v2_features` 只关闭 offload 等特性，没有恢复旧的 6000 字符上限。

原始 `v1_legacy` 记录中有 **7 次** `read_file` 在约 6000 字符处截断。

例如：

`benchmarks/results/v2_eval/v2_stress/runs/v2_04_stateful_cache_lru__v1_legacy.json:45-48`

该文件完整输出约 7387 字符，当前代码重新运行不会产生相同截断。

**修复**：显式冻结 legacy 工具配置，将实际输出上限纳入指纹。保留现有历史数据，重新运行时另存实验版本。

### M11. Stop Hook 改善通过率的因果证据不足

`benchmarks/results/v2_eval/v20_vs_v21_delta.json:168-179,282`

说明声称启用 Stop Hook 后，`rw_01` 从叙述式失败恢复为通过。

独立检查结果：

| 项目 | 证据 |
|---|---|
| 初次失败 | 说明记录 997 tokens，原始 trace 未保留 |
| 最终成功 | 5 步、26,172 tokens，确认 |
| 最终运行首步 | 4 次工具调用 |
| 最终运行 Stop Hook 触发 | **0 次** |
| 全部 14 个 v2.1 text 运行触发 | **0 次** |

成功运行的 `guardrail_event` 见 `rw_01_url_header_parser__text.json:112,179,309,370,393`。

因此 **8/8 的最终结果成立，Stop Hook 直接挽救该次运行的归因无法证实**。说明中的 `-64.2%` 对应单题，整个 realworld 套件为 `-23.89%`。

**修复**：归档首次失败运行，记录 Hook 实际触发事件，采用固定配置的重复实验或响应回放验证机制。

### M12. `miniswe` 比较条件存在未披露的差异

`tracecode/eval/miniswe_baseline.py:82-97,122-132`  
`tracecode/eval/benchmark.py:326-337,360-371`  
`web/src/views/AblationTab.tsx:570-575`

**确认一致**：模型、Docker 后端、12 步、80,000 tokens、32,000 字符配置，以及相同的 Stage A/B 评测器。

**差异**：

- `miniswe` 只统计消息正文字符，TraceCode 也统计工具调用参数。
- `miniswe` 超预算后直接失败，TraceCode 可以压缩并继续请求。
- `miniswe` 未使用叙述提醒。
- 当前实现是自建单 shell 工具基线。

两次失败均没有产生补丁：

| 任务 | 运行证据 | 当前分类 |
|---|---|---|
| `rw_02_cli_env_precedence__miniswe.json:98-123` | 3 步后停止，未编辑 | `model_fail` |
| `rw_07_wsgi_route_cookie__miniswe.json:10-35` | 首步纯叙述，无工具调用 | `model_fail` |

现有分类符合代码，但不足以说明工具本身导致失败。

**修复**：明确标注 `mini-SWE-agent-style`；统一预算计量；细分 `premature_stop`、`no_patch`、`incorrect_patch`，保留原始分类。

### M13. 评测异常会静默缩小分母

`scripts/run_v2_eval.py:147-180,187-196`  
`tracecode/eval/benchmark.py:107-125`

异常运行只打印错误，没有生成失败结果。选择性运行还会覆盖综合汇总。

已观察到 v2.0 备份目录包含 28 对运行记录，但 `summary.json` 只报告 16 次。

**修复**：保存预期任务矩阵，明确记录失败、缺失和跳过；综合报告从完整运行目录重建。

### M14. Tauri 打包后无法可靠连接 Sidecar

`desktop/src-tauri/tauri.conf.json:6-8,33-35`  
`desktop/src-tauri/src/lib.rs:18-39,49-54`  
`web/src/App.tsx:95-125,167-170`  
`web/vite.config.ts:8-16`

**证据**

- Tauri 加载本地 `frontendDist`。
- 后端监听 `127.0.0.1:8799`。
- 前端使用相对地址 `/api/health`、`/api/runs/...`。
- `/api` 代理只配置在 Vite 开发服务器。
- 已构建的 `web/dist/index.html` 中没有 `8799` 地址。
- 启动健康检查只执行一次，无法可靠覆盖 sidecar 冷启动。

**修复**：统一 API/SSE 地址解析，在 Tauri 环境使用明确的 sidecar 地址；等待 `/api/health` 就绪并提供重试。

### M15. Sidecar 打包缺少必要运行资源

`desktop/build_sidecar.py:21-67`  
`tracecode/config.py:12-25`  
`tracecode/mcp/client.py:76-82,261-266`  
`tracecode_mcp.json:4-5`

PyInstaller 仅收集 Python 模块，没有显式打包 benchmarks、评测数据、MCP 配置及独立 MCP 运行入口。

冻结程序中 `${PYTHON}` 回退到 `sys.executable`，此时对应 sidecar 可执行文件，不能保证具有 Python 解释器行为。

**修复**：显式打包必要资源并定位资源目录；将 MCP 实现为独立 sidecar 或后端子命令；在脱离源码目录的干净环境验证。

---

# LOW

| ID | 位置 | 证据及建议 |
|---|---|---|
| L1 | `runtime/loop.py:354-373,702-704` | Token 超限时 trace 记录了调用但没有结果。v2.0 `v2_03_whitespace_indent_trap__text.json:705,720` 已出现。补充未执行结果；当前路径未将该 assistant 消息加入后续上下文。 |
| L2 | `runtime/context.py:22-24,112-118` | Artifact ID 规范化并截断至 100 字符，可能产生碰撞。增加稳定哈希后缀。 |
| L3 | `runtime/loop.py:132,138-142`、`tools/__init__.py:31-35` | 自定义 `max_output_chars` 没有传入 ToolRegistry，默认工具仍使用 6000。统一配置来源。 |
| L4 | `mcp/client.py:81-95,115-125,377-394` | stderr 管道没有持续消费，运行中掉线不会同步更新 connected 状态。增加 stderr drain 和退出监控。 |
| L5 | `server/event_bus.py:34-42,115-137` | 内存事件、序号、审批对象和已完成集合没有整体淘汰机制。增加 TTL 或有界缓存。 |
| L6 | `desktop/src-tauri/tauri.conf.json:20-22`、`capabilities/default.json:6-10` | CSP 为 null，并授予 `shell:allow-open`。收紧 CSP，移除未使用能力。 |
| L7 | `desktop/src-tauri/src/lib.rs:18-39,59-66` | 仅通过 TCP 端口判断服务身份，忽略启动失败与子进程事件。验证健康响应，监控退出并确认进程树清理。 |
| L8 | `web/src/views/AblationTab.tsx:518,538,550`、`server/app.py:125,152` | 部分统计文字硬编码，v2.1 数据仍显示 V2.0。版本和统计结论改由数据驱动。 |
| L9 | `web/src/views/WorkbenchTab.tsx:960-976` | 审批卡仅展示 `old_text/new_text`，未展示 `write_file.content` 或一般 MCP 参数。按工具类型展示完整待审批内容。 |
| L10 | `eval/benchmark.py:301-305,375-381`、`scripts/run_v2_eval.py:191` | 缓存命中不计本次预算，汇总显示 `$0`。分开展示本次新增支出与全部运行估算成本。 |

以上路径省略的 Python 项目前缀均为 `tracecode/`。

---

# Data integrity cross-check

以下指标通过独立读取原始 `.json` 和 `.eval.json` 重算，没有调用项目自身的汇总函数。

## 1. v2.1 主评测

| suite | metric | summary.json | raw runs | status |
|---|---|---:|---:|---|
| v2_stress / legacy | Regression | 6/6 | 6/6 | PASS |
| v2_stress / legacy | Tokens | 186,372 | 186,372 | PASS |
| v2_stress / legacy | Cost ¥ | 3.1174 | 3.1174 | PASS |
| v2_stress / text | Regression | 6/6 | 6/6 | PASS |
| v2_stress / text | Tokens | 162,393 | 162,393 | PASS |
| v2_stress / text | Compactions | 2 | 2 | PASS |
| v2_stress / text | Parallel saved | 12,051 ms | 12,051 ms | PASS |
| v2_stress / text | Cost ¥ | 2.7613 | 2.7613 | PASS |
| realworld / miniswe | Regression | 6/8 | 6/8 | PASS |
| realworld / miniswe | Tokens | 153,363 | 153,363 | PASS |
| realworld / miniswe | Model failures | 2 | 2 | PASS |
| realworld / miniswe | Cost ¥ | 2.7674 | 2.7674 | PASS |
| realworld / text | Regression | 8/8 | 8/8 | PASS |
| realworld / text | Tokens | 171,825 | 171,825 | PASS |
| realworld / text | Compactions | 0 | 0 | PASS |
| realworld / text | Parallel saved | 47,369 ms | 47,369 ms | PASS |
| realworld / text | Cost ¥ | 2.8082 | 2.8082 | PASS |
| Combined | Runs | 28 | 28 | PASS |
| Combined | Budget USD | 0.0000 | 1.590864 estimated | 口径不同 |

**完整核对结果**：四组 `by_mode` 的全部 20 项指标均与原始记录一致，包括缓存命中率、平均耗时、编辑失败和恢复次数。

28 次运行累计估算成本为 **¥11.454218**。`budget_spent_usd=0` 可以由全缓存汇总解释。

## 2. v2.0 备份与版本差值

| suite | metric | summary.json / delta | raw runs | status |
|---|---|---:|---:|---|
| v2.0 backup | Total runs | 16 | 28 | **FAIL** |
| v2.0 stress / legacy | Regression | 未收录 | 6/6 | 缺失 |
| v2.0 stress / text | Regression | 未收录 | 5/6 | 缺失 |
| v2.0 stress / text | Tokens | 未收录 | 229,034 | 缺失 |
| v2.0 realworld / miniswe | Regression | 6/8 | 6/8 | PASS |
| v2.0 realworld / text | Regression | 8/8 | 8/8 | PASS |
| v2.0 realworld / text | Tokens | 225,752 | 225,752 | PASS |
| Stress Δ | Pass | +1 | +1 | PASS |
| Stress Δ | Tokens | −66,641 | −66,641 | PASS |
| Stress Δ | Tokens % | −29.10% | −29.10% | PASS |
| Stress Δ | Compactions | −10 | −10 | PASS |
| Stress Δ | L1 offloads | −5 | −5 | PASS |
| Stress Δ | Cost ¥ | −1.0053 | −1.0053 | PASS |
| Realworld Δ | Pass | 0 | 0 | PASS |
| Realworld Δ | Tokens | −53,927 | −53,927 | PASS |
| Realworld Δ | Tokens % | −23.89% | −23.89% | PASS |
| Realworld Δ | Compactions | −7 | −7 | PASS |
| Realworld Δ | L1 offloads | −5 | −5 | PASS |
| Realworld Δ | Cost ¥ | −0.8228 | −0.8228 | PASS |

`v20_vs_v21_delta.json` 的 **14 个逐题记录及两套聚合差值均通过复算**。

v2.0 备份汇总缺失位置为 `benchmarks/results/v2_eval_v20_backup/summary.json:8-70`。

## 3. Fingerprint 独立重算

从源码提示词、实际任务描述及 93 个任务源码文件重新计算。

| 数据集 | 期望版本 | 匹配 |
|---|---|---:|
| v2.0 backup / text | v2.0 | 14/14 |
| v2.0 backup / legacy | v2.0 | 6/6 |
| v2.0 backup / miniswe | v2.0 | 8/8 |
| v2.1 / text | v2.1 | 14/14 |
| v2.1 / legacy | v2.0 | 6/6 |
| v2.1 / miniswe | v2.0 | 8/8 |
| **合计** | | **56/56 PASS** |

另外确认：

- 全部 trace/eval 的 ID、任务、模式、指纹、Token 和步数一致。
- 全部 Token 总量与逐步骤用量及摘要用量一致。
- 两版的 14 组 legacy/miniswe 基线 trace/eval 均逐字节相同，属于缓存复用。
- v2.1 的 14 组 text 工作流均有实际成功的 pytest 运行记录。

指纹计算本身正确，覆盖范围问题见 M9、M10。

## 4. Backend stress 与真实项目证明

| suite | metric | reported | raw evidence | status |
|---|---|---:|---|---|
| MySQL | Concurrent writes | 40 | 对应批次 40 个完整 trace，编号连续 | PASS |
| MySQL | Throughput | 42.7 QPS | 40 / 0.937 ≈ 42.7 | PASS |
| MySQL | P95 | 734 ms | 未保留逐请求延迟 | 未独立验证 |
| Idempotency | Created / dedup | 1 / 49 | 计数自洽，原始请求记录未保留 | 部分验证 |
| Redis | Replay | 125/125 | 200 − 75 = 125 | 部分验证 |
| Checkpoint | Recovery | 20/20 | 压测只验证存取，记录已清理 | 部分验证 |
| OpenHarmony | Steps | 6 | 6 | PASS |
| OpenHarmony | Tokens | 33,684 | 33,684 | PASS |
| OpenHarmony | Cached tokens | 21,888 | 21,888 | PASS |
| OpenHarmony | Cost ¥ | 0.5405 | 0.5405 | PASS |
| OpenHarmony | Visible / contract | PASS / PASS | eval 一致 | PASS |
| OpenHarmony | Rollback | Byte-exact | 两个恢复文件与现存备份逐字节相同 | PASS |
| Git workspace | Rollback | 未提供 | 现有证明使用非 Git 副本 | 未验证 |

**压测证据限制**

`scripts/bench_backend.py:72-103,125-146`

- 幂等压测直接调用 repository reservation，没有实际启动 50 次 HTTP 工作流。
- `duplicate_executions` 由创建数量推导，没有统计实际 worker 执行次数。
- Redis 压测验证 `XRANGE` 返回数量，没有验证真实 SSE 断线重连、事件顺序及 `XREAD`。
- Checkpoint 压测验证保存和读取，没有执行完整 Agent 恢复。

---

# 已确认正确的实现

| 检查项 | 结论 | 证据位置 |
|---|---|---|
| L1/L2 保持 tool 消息角色及配对 | PASS | `runtime/context.py:165-199,212-258` |
| L3/L4 避免正常历史的工具组切断 | PASS | `runtime/context.py:61-74,305-329,372-386` |
| L1 工具差异化上限 | PASS | `tools/filesystem.py:403,473`、`tools/registry.py:131-147` |
| SHA-256 已读及内容变化检测 | PASS | `tools/filesystem.py:46-76,261-275` |
| 连续只读并行、按原顺序归并、写入屏障 | PASS | `runtime/loop.py:587-648` |
| 内置工具 deny 优先级 | PASS | `runtime/permissions.py:67-107` |
| 连续三次重复及 ABABAB breaker | PASS | `runtime/hooks.py:167-194` |
| Stop Hook 已接入真实运行和评测 | PASS | `server/manager.py:718`、`eval/benchmark.py:367` |
| MySQL 新增运行免除子表 DELETE | PASS | `storage/mysql_repo.py:285-296` |
| MySQL 1213/1205 有界事务重试 | PASS | `storage/mysql_repo.py:277-332` |
| 标准幂等冲突映射 HTTP 409 | PASS | `server/app.py:299-300,327-328` |
| Redis XADD、独占游标 XRANGE、XREAD | PASS | `server/event_bus.py:166-234` |
| 无 Redis 历史时归档 DB 回放 | PASS | `server/app.py:425-451` |
| Docker 常规排除、5 MiB 限制及链接检查 | PASS | `sandbox/docker_wsl.py:46-71,172-182` |
| Staging `git apply --check` | PASS | `runtime/workspace.py:72-101` |
| MCP 初始连接失败降级 | PASS | `mcp/client.py:298-311` |
| React 源码无 `dangerouslySetInnerHTML` | PASS | 全量扫描 `web/src` |
| 单文件离线兼容 | PASS | `web/vite.config.ts:5-22`、`App.tsx:95-101` |
| SSE 状态提升至 App | PASS | `web/src/App.tsx:82-93,127-142` |
| Sidecar 启动及退出 kill 已实现 | PASS | `desktop/src-tauri/src/lib.rs:26-40,59-69` |

现有 `web/dist` 仅包含 `index.html`，未发现外部脚本、样式或图片资源依赖。内嵌评测、后端压测和 OpenHarmony 数据均与对应 JSON 一致。

---

## 修复优先级

| 优先级 | 必做项 |
|---|---|
| **P0 — 使用真实项目之前** | H1–H7，重点处理权限继承、路径隔离、回滚冲突 |
| **P1 — 发布评测结论之前** | M5–M13，重点冻结 legacy、补全指纹、修正 Hook 因果归因 |
| **P1 — 发布桌面安装包之前** | M14–M15、L6–L7，完成独立安装环境验证 |
| **P2 — 稳定性与可观测性** | 其余 MEDIUM、LOW |

**最终判断**：可以保留 **Stress 6/6、Realworld 8/8、Token 分别下降 29.10% 和 23.89%** 的实测结果。暂不建议宣称分布式 HITL 已完整实现、Stop Hook 已被实验证明提升通过率，或真实项目回滚在所有情况下均安全可靠。


---

# Audit #4 Resolution Log (Post-Fix Verification)

Following Audit #4, all **H1–H7** and high-leverage **MEDIUM** findings were patched surgically without altering historical benchmark JSONs:

| ID | Status | Fix Summary |
|---|---|---|
| **H1** | Fixed | `tracecode/server/manager.py`: checkpoint payload persists `permission_mode`, `require_approval`, and `sandbox_backend`; `resume_run` restores original policy instead of elevating to `accept_edits` / `require_approval=False`. |
| **H2** | Fixed | `tracecode/runtime/permissions.py`, `tracecode/mcp/client.py`, `tracecode/mcp/repo_intel_server.py`: canonicalized MCP policy keys (`normalize_mcp_name`), enforced `plan_readonly` before explicit `allow`, converted headless `ask` (no approval callback) to `deny`, and enforced `TRACECODE_MCP_ALLOWED_ROOTS` on `repo_intel_server`. |
| **H3** | Fixed | `tracecode/runtime/workspace.py`, `tracecode/runtime/context.py`: replaced `str.startswith` with `Path.resolve().is_relative_to(...)`, rejected symlinks/junctions along every path segment, and re-validated secret/excluded paths on staging, backup, write, delete, and rollback. |
| **H4** | Fixed | `tracecode/runtime/workspace.py`: preserved prior backups under `history/`, stored `pre_sha256` & `post_sha256`, wrote `applied=False` before mutating disk with compensation on failure, blocked re-apply/double-rollback, and aborted rollback on user post-apply edits (`Rollback conflict`). |
| **H5** | Fixed | `tracecode/sandbox/base.py`, `tracecode/runtime/permissions.py`, `tracecode/sandbox/local_temp.py`, `tracecode/tools/filesystem.py`: unified `.env*` secret regex (allowing `.env.example/.sample/.template`), case-insensitive `EXCLUDED_DIRS`, skipped symlinks in `local_temp.copytree`, and enforced `should_exclude_path` in `search_text`. |
| **H6** | Fixed | `tracecode/server/app.py`: `apply-preview`, `apply`, and `rollback` reject any `target_root` override that does not match the run's bound `source_repo_dir` (or registered project) with HTTP 403. |
| **H7** | Fixed | `tracecode/eval/miniswe_baseline.py`: refuses to run `miniswe` on non-isolated `local_temp_fallback` unless `allow_unsafe_local=True`. |
| **M2** | Fixed | `tracecode/server/app.py` & `event_bus.py`: short-circuits `stream_run` with immediate `stream_end` when `Last-Event-ID` already passed a terminal run, plus 2s chunked `BLPOP` and `TimeoutError`-safe `XREAD`. |
| **M4/M5** | Fixed | `tracecode/runtime/loop.py`: appends permission decisions directly to `step.permission_decisions`; checks `aborted` / `cancel_event` before Phase 2 batches and serial writes. |
| **M6** | Fixed | `web/src/views/WorkbenchTab.tsx`: parses `testsPassed` from actual `[EXIT=0` (and not `[TIMEOUT`) rather than `res.ok`. |
| **M8** | Fixed | `tracecode/tools/filesystem.py`: rejects `start_line > total` in `read_file`; raises `ERR_STALE_FILE` in `write_file` if a previously read file disappeared. |
| **M10** | Fixed | `tracecode/runtime/loop.py`, `tools/__init__.py`, `tools/filesystem.py`: passes `max_output_chars` to `ToolRegistry` and disables per-tool `18000` bump when `enable_v2_features=False`. |
| **M11/M12/Backend** | Calibrated | `v20_vs_v21_delta.json` & course docs explicitly state: (a) final passing `rw_01` run had 0 Stop Hook triggers (Stop Hook verified by unit test; `-29.10%` / `-23.89%` token drops come from Tool-Aware L1 Offload); (b) `miniswe` is a `mini-SWE-agent-style` single-bash baseline with disclosed budget/compaction differences; (c) `bench_backend.py` measures repo-level reservation, `XRANGE` replay, and checkpoint save/load roundtrip; (d) `budget_spent_usd=0` reflects cache-hit merge while cumulative estimated cost for the 28-run matrix is CNY 11.4542 (~$1.59 USD). |
| **M14** | Fixed | `web/src/utils/api.ts`, `App.tsx`, `WorkbenchTab.tsx`: added `apiUrl()` routing Tauri desktop requests to `http://127.0.0.1:8799` with 8× `/api/health` cold-start retries. |
| **UI QA** | Fixed | `web/src/utils/format.ts` (`1m 60s` → `2m 0s`) & `web/src/views/AblationTab.tsx` (scoped `CHART 02` & matrix to Slice 2's 12 `task_*` tasks). |

Regression tests added in `tests/test_audit4_fixes.py` and verified alongside full `pytest -v` (zero skips for MySQL/Redis/Docker).
