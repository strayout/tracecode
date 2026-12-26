# TraceCode v3.0 简历项目实战手册（Playbook）

> 面向 **AI 应用 / Agent 研发 / 后端工程 / 测试开发与基础设施（SWE-Infra）** 岗位的全量化、可溯源、防穿帮项目拆解手册。  
> 所有数字均直接来自 `D:\tracecode` 仓库内可复现的 JSON/Markdown 证据文件，绝无编造或挑拣。

---

## 一、从 `D:\cc-code` 迁移了什么？（V2 + V3 完整账本）

| 优先级 | 迁移机制 | 参考来源（`D:\cc-code`） | TraceCode 落地模块 | 实测效果 / 诚实结论 |
|---|---|---|---|---|
| **P0** | L1–L4 多级上下文压缩（落盘 → 微压缩 → 结构化摘要 → 413 响应式恢复） | `learn-claude-code/s08_context_compact/code.py` | [`tracecode/runtime/context.py`](../tracecode/runtime/context.py) | `v2_stress`（6 题）：V2.0 `5/6` (229,034 tok) → **V2.1 `6/6` (162,393 tok, `-29.1%`)**；比 `v1_legacy` (186,372 tok) 省 **`-12.9%`**；`realworld`（8 题）V2.0 → V2.1 降 **`-23.9%`** 且 L1 卸载归零 |
| **P0** | 先读后改 + SHA-256 文件版本校验 + 模糊编辑/差异提示恢复 | `how-claude-code-works/docs/05-code-editing-strategy.md` | [`tracecode/tools/filesystem.py`](../tracecode/tools/filesystem.py) | 消除盲改与过期脏写；支持弯引号/尾空白容错与行号 Diff 反馈；`realworld_multitrial`（24 次）**0 次 `no_patch`**（对比 `miniswe` 3 次） |
| **P0** | 同轮连续只读工具并发批处理（读写屏障保序） | `claude-code-from-scratch/python/mini_claude/tools.py` | [`tracecode/runtime/loop.py`](../tracecode/runtime/loop.py) | `v2_stress` 并行节省 **`12,051 ms`**；`realworld`（8 题）节省 **`47,369 ms`**，均耗时从 `96.04s`（`miniswe`）降至 **`50.43s`** |
| **P1** | Hooks 解耦护栏（`PreToolUse` / `PostToolUse` / `Stop`）+ 循环熔断 | `learn-claude-code/s04_hooks/code.py` | [`tracecode/runtime/hooks.py`](../tracecode/runtime/hooks.py) | 3 次同参熔断 + `A→B→A→B` 乒乓检测；独立 `edit_nudges`/`narration_nudges` 预算；Stop 确定性测试校验零额外模型费用 |
| **P1** | 三级权限引擎（`deny > ask > allow`：`default` / `accept_edits` / `plan_readonly`） | `learn-claude-code/s03_permission/code.py` | [`tracecode/runtime/permissions.py`](../tracecode/runtime/permissions.py) | 覆盖内建工具与外部 MCP 工具（宿主权限表强制覆盖服务端 `readOnlyHint` 自述） |
| **P1** | 轨迹与成本细粒度拆账（`llm_ms` / `tool_exec_ms` / `approval_wait_ms`） | `how-claude-code-works/docs/16-observability.md` | [`tracecode/models.py`](../tracecode/models.py) | 拆分 `cached_prompt_tokens`、`failure_category`、`cache_break_events` 与配置指纹 |
| **V3** | 隔离只读探索子代理（`explore_codebase`） | 参考 Subagent 上下文隔离思路 | [`tracecode/runtime/subagent.py`](../tracecode/runtime/subagent.py) | **诚实反直觉发现**：在 612–1,002 LOC 的 `longhorizon` 6 题中，每调用 1 次子代理产生 9.3k–22.8k 冷启动 Token 开销，在 90k 预算帽下 `explore` 仅 `5/6`（真实总耗 501,729 tok）vs `text` **`6/6`**（310,358 tok）；仅在 `lh_05` 主代理省近半 Token（42.5k vs 81.3k）。**结论：小/中型仓库（<1k LOC）不应默认开启子代理** |
| **V3** | `read_file` 未变更 SHA-256 去重缓存 | 参考 Read Deduplication | [`tracecode/tools/filesystem.py`](../tracecode/tools/filesystem.py) | 同一区间文件未修改时返回 `[file_unchanged: ...]` 存根；编辑或 L2/L3/L4 压缩时自动失效 |
| **V3** | 无工具 `/goal` LLM Stop 裁判 | 参考 Goal Judge | [`tracecode/runtime/hooks.py`](../tracecode/runtime/hooks.py) | **诚实反直觉发现**：`recovery` 6 题中 `text` 已 `6/6`（¥2.62），开启 `/goal` LLM 裁判虽仍 `6/6` 但成本升至 **¥5.85（`2.23×`）**。**结论：有确定性单测的任务应优先用免费测试 Stop Hook，LLM 裁判仅作无测试开放任务的可选项** |
| **V3** | 动态复杂度路由（`ComplexityRouter`）+ KV-Cache 击穿检测 + 3× Autocompact 熔断 | 参考生产 Agent 稳定性模式 | [`tracecode/runtime/router.py`](../tracecode/runtime/router.py) / [`context.py`](../tracecode/runtime/context.py) | `recovery::auto` 零子代理调用稳拿 **`6/6`**（¥2.79）；工作台运行强制禁 `oneshot`（Audit #5 M-V3-6）；`cache_break_events` 检测命中陡降 |

### 明确未迁移（控制范围、避免过度设计）
- Multi-Agent Swarm、长期跨会话记忆、Skills 插件市场、定时任务——在单仓库代码修复与评测平台里没有刚性收益，面试时可以直接解释取舍。

---

## 二、TraceCode v3.0 全部实测成果总表（可溯源）

### 1. 主线评测矩阵（真实 `gpt-6.3-astra` + 断网只读 WSL2 Docker）

| 实验套件 | 规模与配置 | 核心结果 | 证据文件 |
|---|---|---|---|
| **Slice 2 三模式消融** | 12 题 × 3 模式 = **36 次运行** | `oneshot` 11/12 (4,788 tok, ¥0.1219/题) · `text` **12/12** (26,238 tok, ¥0.4502/题) · `ast` **12/12** (29,107 tok, **`+10.93%`**, ¥0.4917/题) | [`benchmarks/results/slice2/report.md`](../benchmarks/results/slice2/report.md) |
| **V2.0 → V2.1 压力与真实缺陷** | `v2_stress` 6 题 + `realworld` 8 题 = **28 次运行** | `v2_stress`：`v1_legacy` 6/6 (31,062 avg tok, ¥3.1174) → **V2.1 `text` 6/6 (27,065.5 avg tok, `-12.9%`, 2 次压缩, 省 12.1s, ¥2.7613)**；`realworld`：`miniswe` 6/8 (75.0%, 96.04s) vs **V2.1 `text` 8/8 (100.0%, 省 47.4s, 50.43s)** | [`benchmarks/results/v2_eval/report.md`](../benchmarks/results/v2_eval/report.md) |
| **V3 Real-World 多轮稳定性（Multi-Trial）** | 8 题 × 2 模式 × 3 轮 = **48 次运行** | `miniswe`：**20/24 Pass@1 (83.3%)**，Pass@3 8/8，23,908 avg tok，¥9.9923（**¥0.4996/题**），失败：`no_patch×3, incorrect_patch×1` · **TraceCode `text`：24/24 Pass@1 (100.0%)**，Pass@3 8/8，22,135 avg tok，**¥8.7073（¥0.3628/题，省 `-27.4%`）** | [`benchmarks/results/v3_eval/summary.json`](../benchmarks/results/v3_eval/summary.json) |
| **V3 Long-Horizon 大仓库**（612–1,002 LOC） | 6 题 × 3 模式 = **18 次运行**（含 H-V3-2 子代理账本补算） | `text`：**6/6 (100%)**，310,358 tok（¥5.1601） · `explore`：**5/6**，主代理 437,825 + 子代理 63,904 = **501,729 tok**（≤¥8.3814，`paired_gate: FAIL`） · `auto`：**5/6**，主代理 352,524 + 子代理 35,149 = **387,673 tok**（≤¥6.6145，`paired_gate: FAIL`） | [`benchmarks/results/v3_eval/subagent_token_accounting.json`](../benchmarks/results/v3_eval/subagent_token_accounting.json) |
| **V3 Recovery 恢复陷阱集** | 6 题 × 3 模式 = **18 次运行** | `text`：**6/6**（153,663 tok, ¥2.6226） · `auto`：**6/6**（164,310 tok, ¥2.7895，`paired_gate: PASS`） · `goal`：**6/6**（354,593 tok, ¥5.8531 = `2.23×`，`paired_gate: PASS`） | [`benchmarks/results/v3_eval/paired_gates.json`](../benchmarks/results/v3_eval/paired_gates.json) |
| **真实上游开源 Bug `mahmoud/boltons #513`**（Codex 协作接入，BSD-3-Clause） | 2 轮预算，4 次补丁零 LLM Docker 独立工作树复验 | Round 2（16 步 / 120k 帽）：`text` 14 步 **113,645 tok**（¥1.8013, 194.7s） vs **`ast` 7 步 55,256 tok（`-51.4%`, ¥0.9136, 89.4s）**；**4/4 `patch_sha256` 与判定零模型复验一致** | [`benchmarks/upstream/evidence/runs.json`](../benchmarks/upstream/evidence/runs.json) |

> **关键方法论声明（防面试官质疑样本量与挑拣）**：
> - `AST` 在 **12 道小型合成题**上均耗 `+10.93%`（输入侧工具 Schema 膨胀），但在 **真实上游大文件库 `boltons #513`** Round 2 上省 **`-51.4%` Token** 与 **`-54.1%` 耗时**。不过 `boltons` 仅 1 道题，不能外推到所有仓库，因此正确的工程结论是：**按仓库规模与任务复杂度动态启用 AST，而非盲目全量开启**。
> - `longhorizon`（`task-1802`）与 `recovery`（`task-1803`）在 Audit #5 H-V3-2 修复前启动，故子代理 Token 从 `ToolResult.output` 逐条解析补算（因未打印 `cached_prompt_tokens`，子代理费用按无折扣上界 `¥14.4/¥57.6 per 1M` 估算）。修复后所有新运行均由父代理实时累加并受 `BudgetGuard` 约束。

### 2. 后端工程、真实项目闭环与跨平台产品交付

- **MySQL 8.0 + Redis 7 Streams 端到端压测**（[`benchmarks/results/backend_stress.json`](../benchmarks/results/backend_stress.json)）：
  - MySQL 8.0 并发写（10 线程，40 条轨迹）：**42.7 QPS**，P50 **62 ms**，P95 **703 ms**，P99 **750 ms**，40/40 原始 `latencies_ms` 落盘，**0 死锁**。
  - **50 真实并发 HTTP `POST /api/runs` 幂等风暴**：**1× 201 Created、49× 200 Deduplicated、1 次真实 Worker 执行、0 重复执行、参数冲突 HTTP 409**。
  - Redis 7 Streams 实时 `XREAD` SSE：**250.9 eps**，P95/P99 **16 ms**，第 75 条断线后 **125/125 无损补发 + 50 条 live tail，严格保序**。
  - 检查点崩溃恢复：**20/20**；真实 Agent 第 2 步崩溃 → 第 3 步恢复 → **`completed` + `tests_passed: true`**。
- **真实项目 OpenHarmony RAG 事务级应用与回滚闭环**（[`benchmarks/results/real_project_demo/git_apply_rollback_proof.json`](../benchmarks/results/real_project_demo/git_apply_rollback_proof.json)）：
  - 在隔离 Git 副本上验证：`is_git_repo: true`、`preview_applicable: true`、跨进程锁 + fsync 清单 + 外部篡改冲突拒绝（`conflict_refused: true`）、字节级 SHA-256 精确回滚（`rollback_byte_exact: true`）、二次回滚拒绝（`double_rollback_refused: true`）、回滚后 `git diff` 为空。
- **双前端产品形态 + Tauri 2 桌面客户端**：
  - `/` **Claude 风格本地编程工作台**（`workbench-web/dist/index.html`，360.49 kB 零外链单文件，React 19 + TS 5.8 + 暖羊皮纸 `#FAF9F5` / `#D97757` + 10 个 `/` 斜杠命令 + `Files` 行号浏览器 + HITL 审批 + `PatchVerification` 零 LLM 复验）。
  - `/console` **评测与回放审计控制台**（`web/dist/index.html`，2,388.69 kB 单文件，消融对比图表 + 逐步轨迹回放）。
  - **Tauri 2 桌面端 + PyInstaller 自包含 Sidecar**：`tracecode-server-x86_64-pc-windows-msvc.exe`（50.36 MB，内置 `--run-mcp-server repo_intel`），零源码隔离目录烟测 **EXIT 0**，Windows `RunEvent::Exit` 用 `taskkill /F /T /PID` 回收完整进程树。
- **质量与审计**：**5 轮独立对抗性审计**（最新 [Audit #5](audits/v3_audit.md) Verdict: `PASS (Post-Fix Verified)`），受影响核心测试集 **105 passed, 1 skipped, 0 failed**（完整仓含基准校验共 136+ 用例），GitHub Actions Portable CI（`.github/workflows/quality.yml`），零密钥泄漏校验 `ZERO_SECRET_AUDIT_PASSED`。

---

## 三、三套可直接粘贴的中文简历模板（按岗位侧重）

### 版本 A：AI 应用 / Coding Agent 研发岗（首选）
**TraceCode v3.0｜面向真实软件工程任务的高可靠、低成本编程 Agent 运行时与评测平台**  
`Python · FastAPI · React 19 · TypeScript · Tauri 2 · Docker · MySQL · Redis · MCP`
- **自研 Agent 运行时（不依赖 LangChain/LangGraph）**：纯 Python 实现工具决策循环、Hooks 解耦护栏、三级权限引擎（`deny > ask > allow`）、循环熔断与先读后改 SHA-256 防脏写；引入只读工具并发批处理，在 8 道真实缺陷任务上累计节省 `47.4s` 墙钟耗时，平均耗时由 `96.0s` 降至 `50.4s`。
- **多级上下文工程与反直觉消融实验**：实现 L1–L4 上下文压缩（落盘 Artifact / 微压缩 / 配对安全摘要 / 413 自愈）与 `read_file` 未变更去重，使压力集 V2.0→V2.1 总 Token 降 `29.1%`、通过率从 `5/6` 升至 `6/6`；对照实验验证 AST 检索在 12 道小仓题增耗 `10.9%`，但在真实开源库 `boltons #513` 省 `51.4%` Token，且发现 `<1k LOC` 仓启用子代理与确定性测试下启用 LLM Stop 裁判均会增加 `1.6×–2.2×` 成本，据此落地动态复杂度路由。
- **防作弊双阶段 Docker 评测**：构建断网只读容器（`--network=none --read-only --cap-drop=ALL`）+ 独立工作树隐藏测试与离线配对回归门禁，在 8 题 × 3 轮 Multi-Trial 对决中实现 **`24/24` Pass@1（100%）**，较 `mini-SWE-agent` 风格基线（`20/24`，83.3%）提升 **+16.7 pp**，单题成功成本降低 **`27.4%`**（`¥0.36` vs `¥0.50`）。
- **控制面与产品闭环**：基于 FastAPI + MySQL 8 + Redis 7 Streams 实现 50 并发幂等调度、断线无损 SSE 补发（`125/125`）、崩溃检查点恢复（`20/20`）与事务级 Git 补丁应用/回滚，封装 Claude 风格 React 工作台与 Tauri 2 桌面端（内置自包含 Sidecar 与 stdio MCP）。

### 版本 B：后端工程 / 中间件岗
**TraceCode v3.0｜异步编程 Agent 控制面与高可靠沙箱执行平台**  
`Python · FastAPI · MySQL 8 · Redis 7 Streams · Docker · Lua · SQLAlchemy · React · Tauri 2`
- **并发幂等与分布式审批**：基于 MySQL 唯一键 + 参数哈希 + 失败释放机制实现 `POST /api/runs` 幂等，压测 50 并发请求实现 `1×201 / 49×200 / 0 重复执行` 与参数冲突 `409`；使用 Redis Lua 脚本实现多 Worker 原子化 HITL 人工审批状态机。
- **流式推送与故障恢复**：基于 Redis 7 Streams 与 `Last-Event-ID` 实现 SSE 断线重连（`250.9 eps`，P95/P99 `16 ms`，`125/125` 严格保序补发）；MySQL 8.0 10 线程并发写入达 `42.7 QPS`（0 死锁）；支持检查点中断恢复（`20/20`），真实 Agent 第 2 步崩溃后从第 3 步恢复并通过全部测试。
- **安全沙箱与事务性补丁交付**：基于 WSL2 Docker 实现硬隔离执行环境与双阶段防作弊评测；重构本地项目补丁应用/回滚事务（跨进程锁、fsync 清单、冲突检测与字节级 SHA-256 精确回滚）；支持 stdio MCP 宿主侧权限强制覆盖与 `TRACECODE_MCP_ALLOWED_ROOTS` fail-closed 白名单。

### 版本 C：测试开发 / AI Infra（评测平台）岗
**TraceCode v3.0｜Coding Agent 自动化评测基准与回归门禁平台**  
`Python · Docker · pytest · FastAPI · Git · React · GitHub Actions`
- **双阶段防作弊评测框架**：分离可见/隐藏测试与 Agent 沙箱工作树，通过 Diff 审计拦截测试文件篡改，确保评测不可伪造；覆盖 4 套自建/真实缺陷套件（共 32 题，累计完成 148+ 次真实 Docker 评测）与 1 个真实上游开源 Bug（`mahmoud/boltons #513`，零 LLM 独立复验 `4/4` `patch_sha256` 一致）。
- **实验可复现与离线回归门禁**：设计含隐藏测试哈希、沙箱镜像、超时、预算与特性开关的强指纹缓存，实现离线成对回归门禁（`scripts/compare_runs.py`），自动识别 Pass@1/Pass@k、Token 成本、失败归因（`no_patch` / `incorrect_patch` / `budget_fail` / `env_fail`）与回归项。
- **对抗性工程质量闭环**：经历 5 轮独立对抗性审计，补齐子代理 Token 漏算、L1 卸载吞掉 `[EXIT=...]` 状态行、CSRF Origin 守卫、Windows Sidecar 进程树回收等缺陷；维护 136+ 自动化用例与便携式 CI。

---

## 四、15 个高频面试深挖题与落地回答

1. **为什么手写 Agent 循环而不是用 LangGraph/LangChain？**  
   核心循环不到千行，手写能精确控制消息配对不变量（摘要不劈开 `tool_call/tool`）、L1–L4 压缩触发点、中止时补齐合成 `tool_result`、KV-Cache 前缀稳定性以及 `llm_ms`/`tool_exec_ms`/`approval_wait_ms` 分离计时；框架适合复杂多角色编排，反而会掩盖这些底层成本与一致性问题。
2. **TraceCode 怎么防止 Agent“改测试作弊”？**  
   双层防线：运行时工具层默认禁止编辑测试路径与启动钩子（`conftest.py`、`sitecustomize.py`、`.pth` 等）；评测层把 Agent 产出的纯净 Diff 应用到全新隔离容器的干净工作树里运行隐藏测试（Stage A/B 分离），`demo_anticheat_ledger` 可直接现场演示拦截。
3. **AST 符号检索到底有没有用？**  
   用两份诚实数据回答：在 12 道小型合成题（单文件/小仓）里，AST 工具定义本身的输入 Token 让均耗增加 `+10.93%`（29,107 vs 26,238）；但在真实开源库 `boltons #513` Round 2 里，AST 将步数从 14 步降到 7 步、Token 从 `113,645` 降到 **`55,256`（`-51.4%`）**。因为样本量只有 1 道真实上游题，所以我没吹“AST 一定更好”，而是把它做成按仓库规模按需开启的能力。
4. **L1–L4 上下文压缩最容易踩什么坑？**  
   三个真实踩过的坑：① 把 `tool_call` 和对应 `tool_result` 劈开会导致 OpenAI 接口直接报 400；② L1 超长输出落盘时若把首行 `[EXIT=0]` 包进 `<persisted-output>`，会导致后续正则判定测试是否通过失效（Audit #5 M-V3-3 修复）；③ L2 微压缩清掉旧 `read_file` 输出后，如果不清空去重缓存 `ReadFileState._range_cache`，模型重读会只拿到 `[file_unchanged]` 存根（Audit #5 M-V3-5 修复）。
5. **为什么 `explore_codebase` 子代理在 `longhorizon` 评测反而输给了 `text`？**  
   子代理每次启动都有独立 System Prompt + 文件探测的冷启动成本（实测 9.3k–22.8k Token/次）。在 612–1,002 LOC 的仓库上，主代理用并发只读工具直接看代码只要 ~52k tok，而子代理总耗涨到 ~84k tok 并挤占了 `90k` 预算帽导致 `lh_02` `budget_fail`。另外 Audit #5 H-V3-2 还发现早期子代理没把用量回卷到父代理，我们补算了全部 6 条子代理账本并修复了回卷与剩余预算传导。
6. **什么时候该用 LLM Stop Judge（`/goal`）？**  
   `recovery` 6 题实测表明，有明确 `pytest` 测试门禁时，免费确定性 Stop Hook 已经是 `6/6`（¥2.62），叠加 LLM Judge 虽仍 `6/6` 但成本翻到 `2.23×`（¥5.85）。因此 LLM Judge 只适合没有自动化单测的开放式重构或文档/诊断任务。
7. **只读工具并发怎么保证不乱序、不竞争？**  
   只把同轮连续的 `read_only=True && concurrency_safe=True` 工具放进 `ThreadPoolExecutor` 批处理，遇到写文件、补丁、Shell 或测试工具时强制设置串行屏障，所有结果严格按原 `tool_call` 下标回填消息列表。注意 MCP 工具还单独做了 `read_only_tools` 白名单，防止用户放行某外部工具（`allow`）就误把它当只读并发（Audit #5 M-V3-4）。
8. **MySQL + Redis 怎么实现 50 并发零重复执行？**  
   `client_request_id` 配合请求参数 SHA-256 哈希做原子占位：同 ID 同参数返回 `200 Deduplicated` 和同一 `run_id`，同 ID 不同参数返回 `409 Conflict`；如果线程启动异常会立即释放占位防止死锁；压测实测 `1×201 / 49×200 / 0 重复执行`。
9. **SSE 断线重连怎么做到不丢事件、不卡死？**  
   每条事件写入 Redis 7 Stream 生成单调递增 ID，前端通过 `Last-Event-ID` 重连；断线补发先用 `XRANGE` 追齐历史再切 `XREAD` 阻塞读实时尾流；若重连游标已越过终态 `stream_end`，`xrevrange` 检查后直接短路返回 `stream_end`（Audit #5 M-V3-2），避免客户端永远挂起。
10. **多 Worker 部署时 HITL 人工审批怎么防重复点击/并发串单？**  
    每次审批绑定唯一 `approval_id`，状态流转通过 Redis Lua 脚本原子执行（检查当前 pending ID 匹配后一次性写入决议并删除 pending 键），错误/重放 ID 直接返回 `409`。
11. **Docker 沙箱具体做了哪些隔离？能不能接任意不可信恶意仓库？**  
    配置了 `--network=none`、`--read-only`、`--cap-drop=ALL`、非特权用户、CPU/内存/PID 上限与命令超时强制终止。但坦白说，Docker 仍共享宿主机内核，面对强敌意不可信代码还需要 Firecracker/gVisor 这类 microVM 或内核级隔离。
12. **本地项目补丁应用/回滚怎么做才安全？**  
    绝不直接让 Agent 操作原仓库：先复制隔离工作区跑完，应用前做跨进程文件锁、Git 基线与 SHA-256 预检，写入前落盘 `fsync` 备份清单，失败做逆向补偿；回滚时再次比对当前文件 SHA-256，若用户手动改过则拒绝回滚并抛冲突错误，防止覆盖人工改动，且禁止二次回滚。
13. **MCP 接入有哪些安全风险？你怎么防的？**  
    两层防护：① 宿主策略表强制覆盖外部 MCP 服务端自报的 `readOnlyHint`，未配置一律按 `ask` 审批；② `repo_intel_server.py` 默认 fail-closed，未设置 `TRACECODE_MCP_ALLOWED_ROOTS` 或目标目录超出白名单/为软链时直接拒绝访问（Audit #5 H-V3-1）。
14. **PyInstaller + Tauri 2 打包遇到过什么实际坑？**  
    两个典型坑：① 冻结后 `sys.executable` 是 `tracecode-server.exe` 而不是 Python，直接按 `tracecode_mcp.json` 启动 MCP 会递归拉起自身 → 改写为 `--run-mcp-server repo_intel` 子命令并随包打入配置；② Windows 上 `--onefile` 退出时仅 `child.kill()` 会留下子进程树 → 改为在 `RunEvent::Exit` 调用 `taskkill /F /T /PID`。
15. **如果继续往下做 V4，你最优先做什么？**  
    ① 扩大真实上游开源 Bug 数据集（从 `boltons #513` 扩到 10–20 个覆盖多模块的 SWE-bench Lite 子集），让 AST 与子代理对比具备统计显著性；② 给子代理输出补齐 `cached_prompt_tokens` 统计并用真实多千行仓库验证其收益阈值；③ 补上 Linux/macOS CI 下容器级并发压测。

---

## 五、你接下来最值得花时间补的 4 件事（快速吃透项目）

不用背所有代码，按下面 4 步花 **3–4 小时**就能在面试里对答如流：
1. **通读 3 个核心文件**（总共 ~1,500 行逻辑骨架）：
   - [`tracecode/runtime/loop.py`](../tracecode/runtime/loop.py) — 看清“模型 → 并发工具/屏障 → 上下文压缩 → Stop 校验 → 检查点”的主循环。
   - [`tracecode/runtime/context.py`](../tracecode/runtime/context.py) — 看清 L1/L2/L3/L4 怎么保护 `tool_call/tool` 配对。
   - [`tracecode/server/event_bus.py`](../tracecode/server/event_bus.py) — 看清 Redis Stream ID + Lua 原子审批。
2. **亲手打开双前端各点一遍**：运行 `.\start_console.bat`，在 `/` 工作台选个项目跑一次 `Mock Honest` 审批与 `PatchVerification`，再去 `/console` 看 `v2_eval` / `v3_eval` 回放轨迹。
3. **重跑 1 条零花费离线复验命令**：`.\.venv\Scripts\python.exe scripts\replay_boltons.py`，亲眼看 `4/4` 补丁零模型复验过程，并对照 [`benchmarks/results/v3_eval/subagent_token_accounting.json`](../benchmarks/results/v3_eval/subagent_token_accounting.json) 讲出为什么做诚实披露。
4. **背熟 3 个反直觉结论**：AST 小仓 `+10.9%` vs `boltons #513` `-51.4%`、子代理 `<1k LOC` 反增耗、`/goal` LLM Judge 在有单测时贵 `2.23×` —— 这是区分“调包 demo”和“真做过工程评测”的杀手锏。
