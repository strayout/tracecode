# TraceCode v3.1 简历项目实战手册（Playbook）

> 面向 **AI 应用 / Agent 研发 / 后端工程 / 测试开发与基础设施（SWE-Infra）** 岗位的全量化、可溯源、防穿帮项目拆解手册。  
> 所有数字均直接来自 `D:\tracecode` 仓库内可复现的 JSON/Markdown 证据文件，绝无编造或挑拣。

---

## 一、从 `D:\cc-code` 迁移了什么？（V2 + V3.1 完整账本）

| 优先级 | 迁移机制 | 参考来源（`D:\cc-code`） | TraceCode 落地模块 | 实测效果 / 诚实结论 |
|---|---|---|---|---|
| **P0** | L1–L4 多级上下文压缩（落盘 → 微压缩 → 结构化摘要 → 413 响应式恢复） | `learn-claude-code/s08_context_compact/code.py` | [`tracecode/runtime/context.py`](../tracecode/runtime/context.py) | `v2_stress`（6 题）：V2.0 `5/6` (229,034 tok) → **V2.1 `6/6` (162,393 tok, `-29.1%`)**；比 `v1_legacy` 省 **`-12.9%`**；V3.1 闭合 `L-V3-2`（恢复块超限自动丢弃） |
| **P0** | 先读后改 + SHA-256 文件版本校验 + 模糊编辑/差异提示恢复 | `how-claude-code-works/docs/05-code-editing-strategy.md` | [`tracecode/tools/filesystem.py`](../tracecode/tools/filesystem.py) | 消除盲改与脏写；`realworld_multitrial`（24 次）**0 次 `no_patch`**（对比 `miniswe` 3 次） |
| **P0** | 同轮连续只读工具并发批处理（读写屏障保序） | `claude-code-from-scratch/python/mini_claude/tools.py` | [`tracecode/runtime/loop.py`](../tracecode/runtime/loop.py) | `v2_stress` 省 **`12.1s`**；`realworld` 省 **`47.4s`**（`96.0s` → **`50.4s`**）；`bottle #1449` 上 TraceCode `text`/`ast` **`39.5–44.7s`** vs `miniswe` `124.1s`（**`2.8–3.1×` 提速**） |
| **P1** | Hooks 解耦护栏（`PreToolUse` / `PostToolUse` / `Stop`）+ 循环熔断 | `learn-claude-code/s04_hooks/code.py` | [`tracecode/runtime/hooks.py`](../tracecode/runtime/hooks.py) | 3 次同参熔断 + `A→B→A→B` 乒乓检测；确定性测试 Stop Hook 零额外模型费用 |
| **P1** | 三级权限引擎（`deny > ask > allow`：`default` / `accept_edits` / `plan_readonly`） | `learn-claude-code/s03_permission/code.py` | [`tracecode/runtime/permissions.py`](../tracecode/runtime/permissions.py) | 覆盖内建工具与外部 MCP 工具（宿主权限表 + 独立只读白名单强制覆盖服务端自述） |
| **P1** | 轨迹与成本细粒度拆账（`llm_ms` / `tool_exec_ms` / `approval_wait_ms`） | `how-claude-code-works/docs/16-observability.md` | [`tracecode/models.py`](../tracecode/models.py) | 拆分 `cached_prompt_tokens`、`failure_category`、`cache_break_events` 与配置指纹 |
| **V3.1** | **数据驱动校准 `ComplexityRouter`（4 档动态路由）** | 基于 V3.0 + 4 仓上游开源实测闭环校准 | [`tracecode/runtime/router.py`](../tracecode/runtime/router.py) | `longhorizon::auto`：**V3.0 `5/6`（端到端 `4/6`，387,673 真实 tok）→ V3.1 `6/6`（端到端 `6/6`，285,746 tok，`-26.29%` Token / `-28.08%` 成本，零回退）** |
| **V3.1** | 隔离只读探索子代理（`explore_codebase`） | 参考 Subagent 上下文隔离思路 | [`tracecode/runtime/subagent.py`](../tracecode/runtime/subagent.py) | `<1k LOC` 仓库实测冷启动开销 9.3k–22.8k tok/次，V3.1 已将阈值上调至 `≥15 文件 / ≥2,500 LOC` 并补齐 `cached` 统计与父代理用量回卷 |
| **V3.1** | `read_file` 未变更去重 + 无工具 `/goal` Stop 裁判 | 参考生产 Agent 优化模式 | [`filesystem.py`](../tracecode/tools/filesystem.py) / [`hooks.py`](../tracecode/runtime/hooks.py) | 确定性单测下 `/goal` 成本为 `2.23×`，仅作无测试开放任务可选；V3.1 在 `plan_readonly` 下强制跳过裁判（`L-V3-6`） |
| **V3.1** | 跨平台原生 Docker 沙箱（`docker_local`） | 补齐 Linux/macOS/CI 可移植性 | [`tracecode/sandbox/docker_local.py`](../tracecode/sandbox/docker_local.py) | 复用同等 `--network=none --read-only --cap-drop=ALL --pids-limit` 硬化参数，无 WSL 依赖 |

---

## 二、TraceCode v3.1 全部实测成果总表（可溯源）

### 1. 主线评测矩阵（真实 `gpt-6.3-astra` + 断网只读 WSL2 Docker）

| 实验套件 | 规模与配置 | 核心结果 | 证据文件 |
|---|---|---|---|
| **Slice 2 三模式消融** | 12 题 × 3 模式 = **36 次** | `oneshot` 11/12 (4,788 tok, ¥0.12) · `text` **12/12** (26,238 tok, ¥0.45) · `ast` **12/12** (29,107 tok, 小仓 `+10.93%`) | [`benchmarks/results/slice2/report.md`](../benchmarks/results/slice2/report.md) |
| **V2.0 → V2.1 压力与真实缺陷** | 6+8 题 = **28 次** | `v2_stress`：`v1_legacy` 6/6 (31,062 avg tok) → **V2.1 `6/6` (27,065.5 avg tok, `-12.9%`, 省 12.1s)**；`realworld`：V2.1 **`8/8`**（省 **47.4s**）vs `miniswe` `6/8` | [`benchmarks/results/v2_eval/report.md`](../benchmarks/results/v2_eval/report.md) |
| **V3 Real-World 多轮稳定性（Multi-Trial）** | 8 题 × 2 模式 × 3 轮 = **48 次** | **TraceCode `text`：24/24 Pass@1（100.0%）**，22,135 avg tok，**¥8.71（¥0.3628/题）** vs `miniswe`：20/24 Pass@1（83.3%），23,908 avg tok，¥9.99（¥0.4996/题，失败：`no_patch×3, incorrect_patch×1`）→ **+16.7 pp Pass@1、-27.4% 单题成功成本** | [`benchmarks/results/v3_eval/summary.json`](../benchmarks/results/v3_eval/summary.json) |
| **V3.0 → V3.1 路由器闭环校准**（`longhorizon` 612–1,002 LOC） | 6 题 × 3 模式（V3.0）+ **6 题 `auto` 校准重跑（V3.1）** = **24 次** | V3.0：`text` 6/6（310,358 tok, ¥5.16）· `explore` 5/6（真实 501,729 tok, `paired_gate: FAIL`）· `auto` 5/6（端到端 `4/6`，真实 387,673 tok, ≤¥6.61） → **V3.1 校准 `auto`：`6/6` 回归通过 + `6/6` 端到端正常完成，285,746 tok（`-26.29%`）、¥4.76（`-28.08%`），`paired_gate: PASS`** | [`router_v30_to_v31_gate.json`](../benchmarks/results/v3_eval/router_v30_to_v31_gate.json) |
| **V3 Recovery 恢复陷阱集** | 6 题 × 3 模式 = **18 次** | `text` **6/6**（¥2.62）· `auto` **6/6**（¥2.79）· `goal`（LLM Stop 裁判）**6/6**（¥5.85 = **`2.23×` 成本**） | [`paired_gates.json`](../benchmarks/results/v3_eval/paired_gates.json) |

### 2. 四仓真实上游开源历史 PR 基准（SHA-256 锁定 + **13/13 零 LLM 独立 Docker 复验**）

| 开源任务（Repo / PR / License） | 目标模块规模 / 难度 | `text` | `ast` | `miniswe` | 关键诚实结论 |
|---|---|---|---|---|---|
| **`mahmoud/boltons #513`** (BSD-3-Clause) | `ioutils.py`（R2: 16/120k） | PASS · 14 步 · 113,645 tok · ¥1.80 · 194.7s | **PASS · 7 步 · 55,256 tok (`-51.4%`) · ¥0.91 · 89.4s** | *(R2 未跑)* | 跨多方法类行为修复，AST 步数与成本直接减半 |
| **`bottlepy/bottle #1449`** (MIT) | `bottle.py` (**4,674 LOC**, medium) | **PASS** · 5 步 · 15,576 tok · **¥0.24 · 44.7s** | PASS · 5 步 · 19,260 tok (`+23.7%`) · ¥0.29 · **39.5s** | PASS · 5 步 · **13,584 tok** · ¥0.26 · 124.1s | 关键字定位明确时 `text` 优于 `ast`；TraceCode 耗时比 `miniswe` 快 **`2.8–3.1×`** |
| **`mahmoud/boltons #475`** (BSD-3-Clause) | `strutils.py` (**1,388 LOC**, easy) | PASS · 6 步 · 27,734 tok · ¥0.42 · 49.6s | PASS · 6 步 · 43,727 tok (`+57.7%`) · ¥0.65 · 47.2s | **PASS · 4 步 · 11,219 tok · ¥0.18 · 40.1s** | 单行正则 bug 上极简提示 `miniswe` 最便宜，`ast` Schema 反增耗 |
| **`pypa/packaging #1504`** (Apache/BSD) | `ranges.py` (**2,342 LOC**, hard, **362 条隐藏测试**) | FAIL (`hidden_failed`) · 13 步 · 85,535 tok · ¥1.29 | FAIL (`hidden_failed`) · 14 步 · 127,622 tok · ¥2.04 | FAIL (`hidden_failed`) · 16 步 · 85,995 tok · ¥1.41 | 真实高难度 PR 击败全部 3 种 Agent（**`0/3`**），证明基准未饱和、有真实区分度 |

- 零 LLM 独立 Docker 复验：`boltons #513` **`4/4`**（[`evidence/runs.json`](../benchmarks/upstream/evidence/runs.json)）+ V3.1 三仓套件 **`9/9`**（[`evidence/suite_runs.json`](../benchmarks/upstream/evidence/suite_runs.json)）= **`13/13` 100% 字节级一致复现**。
- **反挑拣工程洞察**：即使在 `>1,300 LOC` 的真实大文件里，**AST 也并非无条件更省**！当目标函数名明确（`static_file`、`_line_ending_re`）时 `text` 更省；仅当跨方法推理复杂（`boltons #513`）时 AST 才能省一半。同时 `miniswe` 在简单单行修复更便宜，但 TraceCode 在多轮可靠性（`24/24` vs `20/24`）和耗时（`bottle #1449` 快 `3×`）上明显占优。

### 3. 后端工程、真实项目闭环与产品交付

- **MySQL 8.0 + Redis 7 Streams 压测**（[`backend_stress.json`](../benchmarks/results/backend_stress.json)）：10 线程并发写 **42.7 QPS**（P50 62 ms / P95 703 ms / P99 750 ms，0 死锁）；50 并发 HTTP 幂等 `1×201 / 49×200 / 0 重复执行 / 冲突 409`；Redis Streams `XREAD` **250.9 eps**（P95/P99 16 ms），断线 **125/125 无损补发 + 50 live tail**；检查点恢复 **20/20** + 真实 Agent 崩溃续跑通过。
- **OpenHarmony RAG 事务级 Git 应用与回滚**（[`git_apply_rollback_proof.json`](../benchmarks/results/real_project_demo/git_apply_rollback_proof.json)）：跨进程锁、fsync 清单、冲突拒绝、SHA-256 精确回滚、二次回滚拒绝。
- **双前端 + Tauri 2 桌面端**：`/` Claude 风格工作台（361.36 kB，含 V3.1 实时遥测芯片）+ `/console` 评测大盘（2,440.76 kB，含 4 仓上游开源与 V3.0→V3.1 校准视图）+ PyInstaller 自包含 Sidecar（内置 `repo_intel` MCP）+ Windows `taskkill /F /T /PID` 进程树回收。
- **审计与质量**：**5 轮独立对抗性审计全项闭合**（含 `L-V3-2`、`L-V3-3`、`L-V3-6`，见 [v3_audit.md](audits/v3_audit.md)），跨平台 `LocalDockerSandbox` 与 Portable CI，零密钥审计 `ZERO_SECRET_AUDIT_PASSED`。

---

## 三、三套可直接粘贴的中文简历模板（按岗位侧重）

### 版本 A：AI 应用 / Coding Agent 研发岗（首选）
**TraceCode v3.1｜高可靠、低成本、可验证编程 Agent 运行时与多仓评测平台**  
`Python · FastAPI · React 19 · TypeScript · Tauri 2 · Docker · MySQL · Redis · MCP`
- **自研 Agent 运行时（不依赖 LangChain/LangGraph）**：纯 Python 实现核心决策循环、Hooks 护栏、三级权限引擎（`deny > ask > allow`）、循环熔断、先读后改 SHA-256 校验与只读工具并发批处理，在 `realworld`（8 题）累计节省 `47.4s`，在 `bottle #1449`（4,674 LOC）比 `mini-SWE-agent` 风格基线提速 **`2.8–3.1×`**（`39.5–44.7s` vs `124.1s`）。
- **多级上下文工程与数据驱动路由校准**：落地 L1–L4 压缩、未变更读去重与 `explore_codebase` 隔离只读子代理（补齐用量回卷父代理与预算）。通过闭环消融识别出 `<1k LOC` 仓冷启动子代理开销及确定性测试下 `/goal` LLM 裁判 `2.23×` 溢价，据此校准 4 档 `ComplexityRouter`，使 `longhorizon::auto` 回归通过率从 **`5/6` 升至 `6/6`**、端到端正常完成率从 **`4/6` 升至 `6/6`**，真实总 Token 降 **`26.3%`**、成本降 **`28.1%`**。
- **防作弊双阶段 Docker 评测与 4 仓真实开源基准**：构建断网只读容器（支持 WSL2 与原生 `docker_local`）+ 独立工作树隐藏测试；在 8 题 × 3 轮 Multi-Trial 实现 **`24/24` Pass@1（100%）**（vs `miniswe` `20/24`，单题成本降 **`27.4%`**），并接入 **`boltons #513/#475`、`bottle #1449`、`packaging #1504`** 4 个 SHA-256 锁定真实历史 PR（**13/13 零 LLM 独立复验一致**）。
- **控制面与跨平台产品交付**：基于 FastAPI + MySQL 8 + Redis 7 Streams 实现 50 并发幂等、无损 SSE 补发（`125/125`）、崩溃续跑（`20/20`）与事务级 Git 补丁应用/回滚，封装 Claude 风格 React 工作台与 Tauri 2 桌面端（内置自包含 Sidecar 与 fail-closed stdio MCP）。

### 版本 B：后端工程 / 中间件岗
**TraceCode v3.1｜异步编程 Agent 控制面与高可靠沙箱执行平台**  
`Python · FastAPI · MySQL 8 · Redis 7 Streams · Docker · Lua · SQLAlchemy · React · Tauri 2`
- **并发幂等与分布式审批**：基于 MySQL 唯一键 + 参数哈希 + 失败释放实现 50 并发 `POST /api/runs` 幂等风暴（`1×201 / 49×200 / 0 重复执行 / 冲突 409`），补齐遗留 `tc_runs` 查重防护；基于 Redis Lua 脚本实现多 Worker 原子化 HITL 审批状态机。
- **流式推送与故障恢复**：基于 Redis 7 Streams 与 `Last-Event-ID` 实现 SSE 断线补发（`250.9 eps`，P95/P99 `16 ms`，`125/125` 严格保序 + 终态 `xrevrange` 短路防挂起）；MySQL 8.0 10 线程并发写达 `42.7 QPS`（0 死锁）；检查点恢复 `20/20`，真实 Agent 崩溃续跑通过。
- **安全隔离与事务交付**：实现 `WSL2DockerSandbox` 与跨平台原生 `LocalDockerSandbox`（均配置 `--network=none --read-only --cap-drop=ALL`）；重构本地项目补丁应用/回滚事务（跨进程锁、fsync 清单、冲突拒绝与字节级 SHA-256 回滚）；MCP 实施 `TRACECODE_MCP_ALLOWED_ROOTS` fail-closed 白名单与独立只读清单分离。

### 版本 C：测试开发 / AI Infra（评测平台）岗
**TraceCode v3.1｜Coding Agent 自动化评测基准与离线回归门禁平台**  
`Python · Docker · pytest · FastAPI · Git · React · GitHub Actions`
- **防作弊双阶段评测与 4 仓真实开源基准**：分离可见/隐藏测试与干净复验工作树，覆盖 5 套自建/真实缺陷套件 + **4 个 SHA-256 锁定真实开源 PR**（`boltons #513/#475`、`bottle #1449`、`packaging #1504`，其中 `packaging #1504` 362 条隐藏断言击败全部 3 种 Agent，验证基准未饱和），**13/13 补丁判定经零 LLM 独立 Docker 复验一致**。
- **强指纹缓存与离线配对回归门禁**：设计涵盖隐藏测试哈希、镜像 ID、预算与特性开关的指纹体系，自研离线成对门禁 `scripts/compare_runs.py`（已实测放行 V3.0→V3.1 路由校准 `PASS`，并拦截 `longhorizon` 子代理回归 `FAIL`）。
- **对抗性审计闭环**：经历 5 轮独立对抗性审计，全量闭合 HIGH/MEDIUM/LOW 缺陷（含子代理 Token 漏算、L1 吞掉 `[EXIT=...]` 状态行、CSRF Origin 守卫、NTFS junction 过滤等），配合 Portable CI 与零密钥审计脚本。

---

## 四、15 个高频面试深挖题与落地回答

1. **为什么手写 Agent 循环而不是用 LangGraph/LangChain？** 精确掌控 `tool_call/tool` 配对不变量、L1–L4 压缩时机、中止占位符、KV-Cache 前缀稳定性与分段耗时拆账。
2. **TraceCode 怎么防止 Agent“改测试作弊”？** 工具层拦截测试与启动钩子写入；评测层将纯净 Diff 应用至全新容器工作树跑隐藏测试（Stage A/B 分离）。
3. **AST 符号检索到底有没有用？（杀手锏回答）** 绝不盲吹！用 4 仓数据正面回答：在 12 道小仓题 `+10.9%`；在关键字明确的 `bottle #1449`（`+23.7%`）和 `boltons #475`（`+57.7%`）上 `text` 仍更省；**仅在跨多方法推理复杂的 `boltons #513` 上 AST 省了 `-51.4%`**。因此工程策略必须是按需路由而非无脑全局开启。
4. **L1–L4 压缩踩过什么真实坑？** ① 摘要劈开 `tool_call/tool` 导致 400；② L1 包裹 `[EXIT=0]` 破坏测试通过正则（M-V3-3）；③ L2 微压缩未清去重缓存（M-V3-5）；④ 恢复热文件使压缩后反变大（L-V3-2，V3.1 已闭合）。
5. **怎么证明你的路由校准不是拍脑袋？** V3.0 `longhorizon::auto` 实测 `5/6`（端到端 `4/6`，真实总耗 387,673 tok）；据此上调 `explore` 阈值后重跑 V3.1，经 `compare_runs.py` 配对门禁验证为 **`6/6`（端到端 `6/6`，285,746 tok，`-26.29%`）**，`regressions: []`。
6. **为什么 `packaging #1504` 全军覆没（0/3）反而加分？** 证明基准集有真实区分度而不是“刷满分玩具题”，为后续迭代留出可度量优化空间。
7. **什么时候用 LLM Stop Judge（`/goal`）？** `recovery` 实测有确定性单测时免费 Stop Hook 已 `6/6`，LLM 裁判贵 `2.23×`；仅作无测试开放任务可选项，且 `plan_readonly` 下跳过（L-V3-6）。
8. **只读并发怎么保序防竞争？** 同轮连续 `read_only && concurrency_safe` 入池，写/测试设串行屏障并按下标回填；MCP 另设独立 `read_only_tools` 白名单（M-V3-4）。
9. **50 并发怎么保证零重复执行？** MySQL 唯一键 + 参数 SHA-256 哈希 + 线程启动失败释放占位 + 遗留 `tc_runs` 查重（L-V3-6），实测 `1×201 / 49×200 / 0 重复 / 409 冲突`。
10. **SSE 断线补发怎么防丢事件与防挂起？** Redis Stream 单调 ID + `Last-Event-ID` 先 `XRANGE` 再 `XREAD`；终态游标经 `xrevrange` 短路返回 `stream_end`（M-V3-2）。
11. **多 Worker HITL 怎么防并发串单？** 唯一 `approval_id` + Redis Lua 原子核验与状态流转，重放/错单返回 `409`。
12. **Docker 沙箱安全边界在哪？** `--network=none --read-only --cap-drop=ALL` + 非特权用户 + 资源限额 + 超时强杀（含跨平台 `LocalDockerSandbox`）；面对强敌意不可信代码需升级到 microVM（Firecracker/gVisor）。
13. **本地项目补丁应用/回滚怎么做才安全？** 隔离副本执行 → 跨进程锁 + Git 基线 + fsync 备份清单 + 失败逆向补偿 → 回滚校验 SHA-256 冲突拒绝 + 禁二次回滚。
14. **MCP 接入怎么防越权？** 宿主策略表强制覆盖 `readOnlyHint`；`repo_intel_server.py` 默认 fail-closed，拒绝未配置或越界/软链目录（H-V3-1）。
15. **PyInstaller + Tauri 2 打包坑？** 冻结后重写 MCP 调用为 `--run-mcp-server repo_intel` 防递归拉起自身；Windows 退出用 `taskkill /F /T /PID` 清理子进程树（M-V3-7）。

---

## 五、你接下来花 3–4 小时就能吃透面试的 4 步

1. **通读 3 个骨架文件**：[`loop.py`](../tracecode/runtime/loop.py)、[`context.py`](../tracecode/runtime/context.py)、[`event_bus.py`](../tracecode/server/event_bus.py)（再花 5 分钟看一眼 [`router.py`](../tracecode/runtime/router.py) 的 4 档阈值）。
2. **启动双前端各演一遍**：运行 `.\start_console.bat`，在 `/` 工作台跑一次 `Mock Honest` 审批与 `PatchVerification`，再去 `/console` 的「消融实验大盘」看 **V3.1 校准 + 4 仓真实开源矩阵**。
3. **亲手跑一次 0 LLM 离线复验**：`.\.venv\Scripts\python.exe scripts\replay_upstream_suite.py`，亲眼看 **`9/9`** 补丁判定在独立 Docker 里字节级复现。
4. **背熟 4 个反直觉实测结论**：AST 并非大文件通吃（`bottle #1449`/`boltons #475` 输给 `text`，`boltons #513` 省一半）、子代理 `<1k LOC` 反增耗且经校准闭环降 `-26.3%`、`/goal` 有单测时贵 `2.23×`、`packaging #1504` `0/3` 证明基准未饱和。
