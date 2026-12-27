# TraceCode · 编程 Agent 研发岗项目手册

优先解释三个工程问题。工具何时值得增加？模型编辑后怎样看到最新代码？为什么通过测试的补丁仍可能算作任务失败？

## 面试开场

我实现了一个 Python 编程 Agent 运行时，把仓库检索、编辑、测试与独立验收分开。模型只拿到隔离副本和可见测试。运行时先按仓库规模提供工具，遇到持续检索失败或修改后测试失败，再根据预算决定是否升级。评测端会审计补丁，分别在干净工作树跑可见和隐藏测试。我用 15 个新仓库的历史 PR 做了双模型、三策略配对实验，同时记录补丁通过率、端到端成功率和失败尝试的成本。

**现场演示顺序**

1. 从 [router.py](../tracecode/runtime/router.py) 看检索失败计数、修改状态和 35% 预算边界。打开 [loop.py](../tracecode/runtime/loop.py) 解释工具如何热挂载，为什么不会自动发起子代理请求。
2. 跑 `python -m pytest -q tests/test_v34_upgrades.py`。解释为何要在沙箱里修改代码再调 MCP，如何避免模型传入宿主绝对路径，怎样让升级记录经过数据库回读仍然可见。
3. 打开 [逐题报告](../benchmarks/holdout_v34/report.md) 和 [distro 步骤摘录](../benchmarks/holdout_v34/distro_trace.json)。先看第 4 步三项测试全过，再看第 5、6 步扩大范围后的失败。最后对比[未修改基础版](../benchmarks/holdout_v34/scope_check.json)，解释为何测试失败不一定来自新补丁。
4. 跑 `python scripts/audit_v34.py`，核对冻结摘要与 90 条记录。需要实际执行补丁时，使用[独立 Docker 重放](../benchmarks/holdout_v34/README.md)。原始模型转录和密钥留在本地。

**容易说错的地方**。15 题使用历史 PR 的可运行切片，不能称为 SWE-bench Verified。极简组是自研基线。静态与动态组同时改变了初始分流和检索能力。成本按统一参考费率核算，不能当成服务商账单。样本小、每格一次，配对检验不能证明两种方法等价。

## 一、参考项目与实现

| 优先级 | 迁移机制 | 参考来源（`D:\cc-code`） | TraceCode 落地模块 | 验证结果 |
|---|---|---|---|---|
| **P0** | L1–L4 多级上下文压缩（落盘 → 微压缩 → 结构化摘要 → 413 响应式恢复） | `learn-claude-code/s08_context_compact/code.py` | [`tracecode/runtime/context.py`](../tracecode/runtime/context.py) | `v2_stress`（6 题）：V2.0 `5/6` (229,034 tok) → **V2.1 `6/6` (162,393 tok, `-29.1%`)**；比 `v1_legacy` 少用 **12.9%** Token；V3.1 闭合 `L-V3-2`（恢复块超限自动丢弃） |
| **P0** | 先读后改 + SHA-256 文件版本校验 + 模糊编辑/差异提示恢复 | `how-claude-code-works/docs/05-code-editing-strategy.md` | [`tracecode/tools/filesystem.py`](../tracecode/tools/filesystem.py) | 修改前核对文件版本。`realworld_multitrial`（24 次）**0 次 `no_patch`**（对比 `miniswe` 3 次） |
| **P0** | 同轮连续只读工具并发批处理（读写屏障保序） | `claude-code-from-scratch/python/mini_claude/tools.py` | [`tracecode/runtime/loop.py`](../tracecode/runtime/loop.py) | 并行批处理累计节省时间估算为 `v2_stress` 12.1 秒、`realworld` 47.4 秒。按任务平均，`realworld` 的 `miniswe` 和 `text` 分别耗时 96.04 秒和 50.43 秒，两者相差 45.61 秒 |
| **P1** | Hooks 解耦护栏（`PreToolUse` / `PostToolUse` / `Stop`）+ 循环熔断 | `learn-claude-code/s04_hooks/code.py` | [`tracecode/runtime/hooks.py`](../tracecode/runtime/hooks.py) | 3 次同参熔断 + `A→B→A→B` 乒乓检测；确定性测试 Stop Hook 零额外模型费用 |
| **P1** | 三级权限引擎（`deny > ask > allow`：`default` / `accept_edits` / `plan_readonly`） | `learn-claude-code/s03_permission/code.py` | [`tracecode/runtime/permissions.py`](../tracecode/runtime/permissions.py) | 覆盖内建工具与外部 MCP 工具（宿主权限表 + 独立只读白名单强制覆盖服务端自述） |
| **P1** | 轨迹与成本细粒度拆账（`llm_ms` / `tool_exec_ms` / `approval_wait_ms`） | `how-claude-code-works/docs/16-observability.md` | [`tracecode/models.py`](../tracecode/models.py) | 拆分 `cached_prompt_tokens`、`failure_category`、`cache_break_events` 与配置指纹 |
| **V3.1** | `ComplexityRouter` 四档路由 | 结合 V3.0 评测和上游案例调整阈值 | [`tracecode/runtime/router.py`](../tracecode/runtime/router.py) | `longhorizon::auto` 同 6 题重测，补丁通过 5/6 → 6/6，端到端 4/6 → 6/6。含子代理的总 Token 降 26.29% |
| **V3.1** | 隔离只读探索子代理（`explore_codebase`） | 参考 Subagent 上下文隔离思路 | [`tracecode/runtime/subagent.py`](../tracecode/runtime/subagent.py) | V3.0 记录的 6 次子代理调用各耗 9,313–22,769 Token。V3.1 将用量计入父代理预算，按文件数、行数和跨模块需求决定是否启用 |
| **V3.1** | `read_file` 未变更去重 + 无工具 `/goal` Stop 裁判 | 参考生产 Agent 优化模式 | [`filesystem.py`](../tracecode/tools/filesystem.py) / [`hooks.py`](../tracecode/runtime/hooks.py) | 在 `recovery` 中，`goal` 组总估算成本为 `text` 的 2.23 倍。V3.1 在 `plan_readonly` 下强制跳过裁判（`L-V3-6`） |
| **V3.1** | 跨平台原生 Docker 沙箱（`docker_local`） | 补齐 Linux/macOS/CI 可移植性 | [`tracecode/sandbox/docker_local.py`](../tracecode/sandbox/docker_local.py) | 复用同等 `--network=none --read-only --cap-drop=ALL --pids-limit` 硬化参数，无 WSL 依赖 |

---

## 二、评测口径与实测结果

### 1. 主线评测（`gpt-6.3-astra`，断网 WSL2 Docker）

**补丁通过**表示可见测试与隐藏测试均通过且未检测到篡改。**端到端成功**还要求运行正常结束（`status == completed`）。正文中的成本按归档费率估算，含失败尝试，未扣提示词缓存折扣。

| 实验套件 | 规模与配置 | 核心结果 | 证据文件 |
|---|---|---|---|
| **Slice 2 三模式消融** | 12 题 × 3 模式 = **36 次** | `oneshot` 11/12 (4,788 tok, ¥0.12) · `text` **12/12** (26,238 tok, ¥0.45) · `ast` **12/12** (29,107 tok, 小仓 `+10.93%`) | [`benchmarks/results/slice2/report.md`](../benchmarks/results/slice2/report.md) |
| **V2 压力与缺陷题** | 6 + 8 题，两组对照共 28 条记录 | `v2_stress` 中 `v1_legacy` 和 V2.1 `text` 均通过 6/6，平均 Token 从 31,062 降到 27,065.5（下降 12.9%）。`realworld` 中 `text` 通过 8/8，`miniswe` 通过 6/8 | [V2 对照](../benchmarks/results/v2_eval/report.md) · [版本差异](../benchmarks/results/v2_eval/v20_vs_v21_delta.json) |
| **V3 多轮评测** | 8 道自建任务 × 2 模式 × 3 轮 = 48 次 | `text` 与 `miniswe` 补丁通过 **24/24 与 20/24**，端到端 **24/24 与 19/24**。每次平均 22,135 与 23,908 Token，估算总成本 ¥8.71 与 ¥9.99 | [V3 汇总](../benchmarks/results/v3_eval/summary.json) |
| **V3.0 → V3.1 路由校准** | `longhorizon` 6 题 × 3 模式，另重测 6 次 `auto` | V3.0 `text`、`explore`、`auto` 的补丁通过分别为 6/6、5/6、5/6，端到端分别为 6/6、3/6、4/6。V3.1 `auto` 两种口径均为 6/6 | [校准门禁](../benchmarks/results/v3_eval/router_v30_to_v31_gate.json) |
| **V3 Recovery** | 6 题 × 3 模式 = 18 次 | `text`、`auto`、`goal` 补丁均通过 6/6，端到端分别为 **6/6、6/6、4/6**，估算总成本分别为 ¥2.62、¥2.79、¥5.85 | [配对结果](../benchmarks/results/v3_eval/paired_gates.json) |

**面试时要说清楚分母**

- V3.0 的 84 条评测记录中，多轮评测为当次新跑的 48 条，其余 36 条来自已保存的运行缓存。另有 6 条 V3.1 校准重测。
- 多轮评测的 24 次尝试来自 8 题，每题 3 轮。按尝试统计，`text` 的补丁通过率高 16.7 个百分点。按任务统计，两个模式在三轮内均至少通过一次的任务数为 8/8。比较每题的通过次数，`text` 领先 4 题、持平 4 题，双侧符号检验 p = 0.125。样本不足以证明稳定优势。
- **平均每次尝试成本**用总成本除以 24。`text` 为 ¥0.3628，`miniswe` 为 ¥0.4163，下降 12.86%。**每次补丁通过成本**分别除以 24 和 20，得到 ¥0.3628 和 ¥0.4996，下降 27.38%。
- **校准效果**来自同 6 题调参后的重测。V3.0 `auto` 的 352,524 Token 加上[子代理补记](../benchmarks/results/v3_eval/subagent_token_accounting.json)的 35,149 Token，共 387,673；V3.1 为 285,746，降 26.29%。旧版子代理缺少缓存明细，按未折扣费率补算的总成本上界为 ¥6.6145，新版估算 ¥4.7575，相对该上界降 28.08%。上述比例均用未舍入的金额计算。

### 2. 上游历史 PR 复验（3 个仓库，4 个 PR）

| 开源任务（Repo / PR / License） | 目标模块规模 / 难度 | `text` | `ast` | `miniswe` | 本次观察 |
|---|---|---|---|---|---|
| **`mahmoud/boltons #513`** (BSD-3-Clause) | `ioutils.py`（第二轮，16 步、12 万 Token） | PASS · 14 步 · 113,645 tok · ¥1.80 · 194.7s | **PASS · 7 步 · 55,256 tok (`-51.4%`) · ¥0.91 · 89.4s** | *(R2 未跑)* | `ast` 步数减半，成本接近减半 |
| **`bottlepy/bottle #1449`** (MIT) | `bottle.py` (**4,674 LOC**, medium) | **PASS** · 5 步 · 15,576 tok · **¥0.24 · 44.7s** | PASS · 5 步 · 19,260 tok (`+23.7%`) · ¥0.29 · **39.5s** | PASS · 5 步 · **13,584 tok** · ¥0.26 · 124.1s | 三种模式各跑一次，得到相同补丁。`ast` 耗时最短，`miniswe` Token 最少 |
| **`mahmoud/boltons #475`** (BSD-3-Clause) | `strutils.py` (**1,388 LOC**, easy) | PASS · 6 步 · 27,734 tok · ¥0.42 · 49.6s | PASS · 6 步 · 43,727 tok (`+57.7%`) · ¥0.65 · 47.2s | **PASS · 4 步 · 11,219 tok · ¥0.18 · 40.1s** | 三种模式得到相同补丁，`miniswe` 估算成本最低 |
| **`pypa/packaging #1504`** (Apache/BSD) | `ranges.py`（2,342 LOC） | 正常结束，空补丁 · 13 步 · 85,535 tok · ¥1.29 | 超出 Token 预算 · 14 步 · 127,622 tok · ¥2.04 | 达到步数上限，空补丁 · 16 步 · 85,995 tok · ¥1.41 | 3 条均未通过隐藏测试。[任务清单](../benchmarks/upstream/packaging-1504.json)预期参考修复通过 362 个隐藏用例 |

- [两轮 `boltons #513`](../benchmarks/upstream/evidence/runs.json) 共 4 条。首轮为 12 步、65,000 Token，`text` 与 `ast` 都超出预算，`text` 的补丁通过，`ast` 留下空补丁。第二轮更改了预算和原评测工作树隔离方式，两轮不能视为同配置重复试验。
- 加上[其余三个 PR](../benchmarks/upstream/evidence/suite_runs.json) 的 9 条，归档记录 **13 条判定复验一致**，其中 **9 条补丁通过、8 条端到端成功**。含 3 个空补丁，按 SHA-256 去重后有 6 份非空补丁。独立 Docker 复验比对可见测试、隐藏测试、综合判定、作弊标记与失败原因五个字段，不调用模型。
- **V3.2 工具对照**。对同三个 PR 的 `text` 和 `ast` 做[六对比较](../benchmarks/upstream/evidence/v31_vs_v32_comparison.json)。两版均有 4/6 正常完成且通过，总 Token 从 319,454 增至 360,018（+12.70%），估价从 ¥4.93 增至 ¥5.85（+18.63%，按未舍入数据计算）。[新版 6 条判定](../benchmarks/upstream/evidence/suite_runs_v32.json)均独立复现。加上前述 13 条，累计复现 19/19 条历史判定。
- `boltons-475__ast` 单次用量从 43,727 降至 31,658 Token，`packaging-1504` 仍为 0/2。多项工具和提示词同时变化，无法归因到单个工具。后续 V3.3 对 `run_python` 做了单独消融，见文末记录。

### 3. 后端工程、真实项目闭环与产品交付

- **MySQL 8.0 + Redis 7 Streams 压测**（[`backend_stress.json`](../benchmarks/results/backend_stress.json)）：10 线程并发写 40 条轨迹，吞吐量 **42.7 QPS**（P50 62 ms / P95 703 ms / P99 750 ms）；50 并发 HTTP 幂等 `1×201 / 49×200 / 0 重复执行 / 冲突 409`；Redis Streams `XREAD` **250.9 eps**（P95/P99 16 ms），断线 **125/125 无损补发 + 50 live tail**；检查点恢复 **20/20**。另用模拟模型在 Agent 第 3 步注入故障，恢复第 2 步检查点后续跑通过。
- **OpenHarmony RAG 事务级 Git 应用与回滚**（[`git_apply_rollback_proof.json`](../benchmarks/results/real_project_demo/git_apply_rollback_proof.json)）：跨进程锁、fsync 清单、冲突拒绝、SHA-256 精确回滚、二次回滚拒绝。
- **双前端与桌面端**。`/` 工作台查看运行轨迹，`/console` 查看 3 仓 4 PR 与路由校准结果。Tauri 2 打包 PyInstaller Sidecar 并内置 `repo_intel` MCP。
- **审计与质量**。[第 5 轮审计](audits/v3_audit.md)记录了子代理用量、路径过滤和审批等修复。可查看[持续集成配置](../.github/workflows/quality.yml)与[密钥扫描范围](../scripts/audit_secrets.py)。

---

## 三、分岗位简历示例

### 版本 A · 编程 Agent 研发岗

**TraceCode｜可验证编程 Agent 运行时与多仓评测平台**

`Python · AST · MCP · Docker · FastAPI · Redis`

- 实现工具调用状态机与四级上下文管理，连续只读调用并发、修改和测试串行，摘要与探索子代理的 Token 用量计入父任务预算。
- 将仓库分析工具绑定到隔离工作树，支持 Python 模块图、跨文件引用和序列化契约检索。结合检索失败、编辑状态和剩余预算按需升级工具，支持事件回放与检查点恢复。
- 构建 15 个独立开源仓库的历史 PR 留出集，冻结源码和隐藏测试，实跑 2 个模型 × 3 种策略 × 15 题。90 条判定经 Docker 独立重放全部一致，识别出 13 次补丁过测但任务超限的情况。

**如果追问新架构有没有省钱**。在 Astra 上，极简组端到端 8/15，静态和动态组均为 9/15。静态到动态有一胜一负，双侧配对检验 p=1，总 Token 增加 2.32%。Flash 动态组只有 1/15 正常完成且通过，14 次耗尽 Token。即使输入、输出单价同比例下降，忽略缓存时，两项单价也都需要低于 Astra 的约 5.9%，每次成功才比 Astra 极简组更便宜。这个价格条件来自本次样本，不能当成实际采购价。建议把“能复核地发现失败与预算浪费”作为项目贡献。

**如果追问怎样判断动态升级有用**。30 次动态运行里只有 1 次触发升级。该轮只解锁了探索工具，模型没有调用。父模型在动态组请求模块图 7 次、引用检索 0 次。功能测试证明可以找出跨文件引用，不能据此说模型已经利用这些引用解决了真实任务。下一批应冻结新的跨文件任务，并单独控制初始路由、引用工具、升级开关。

可选的历史量化结果仅适用于对应套件。在同 6 道 `longhorizon` 开发题校准路由后，端到端成功数由 4/6 提高到 6/6，含子代理的总 Token 下降 26.3%。应明确这是开发集重测，不能推广为新仓库收益。

### 版本 B：后端工程 / 中间件岗
**TraceCode v3.1｜异步编程 Agent 控制面与高可靠沙箱执行平台**  
`Python · FastAPI · MySQL 8 · Redis 7 Streams · Docker · Lua · SQLAlchemy · React · Tauri 2`
- **并发幂等与分布式审批**：基于 MySQL 唯一键 + 参数哈希 + 失败释放实现 50 并发 `POST /api/runs` 幂等风暴（`1×201 / 49×200 / 0 重复执行 / 冲突 409`），补齐遗留 `tc_runs` 查重防护；基于 Redis Lua 脚本实现多 Worker 原子化 HITL 审批状态机。
- **流式推送与故障恢复**。基于 Redis Streams 与 `Last-Event-ID` 实现断线补发，按序恢复 125/125 个事件。MySQL 8 在 10 线程写入 40 条轨迹的测试中达到 42.7 QPS。验证了 20 个检查点的恢复，并在模拟模型异常后续跑任务。
- **安全隔离与事务交付**：实现 `WSL2DockerSandbox` 与跨平台原生 `LocalDockerSandbox`（均配置 `--network=none --read-only --cap-drop=ALL`）；重构本地项目补丁应用/回滚事务（跨进程锁、fsync 清单、冲突拒绝与字节级 SHA-256 回滚）；MCP 实施 `TRACECODE_MCP_ALLOWED_ROOTS` fail-closed 白名单与独立只读清单分离。

### 版本 C：测试开发 / AI Infra（评测平台）岗
**TraceCode v3.1｜Coding Agent 自动化评测基准与离线回归门禁平台**  
`Python · Docker · pytest · FastAPI · Git · React · GitHub Actions`
- **隔离评测**。在两棵干净工作树中分别应用同一份审计后补丁并运行可见与隐藏测试。接入 3 个仓库的 4 个历史 PR，以 SHA-256 校验输入和补丁。13 条历史运行复验判定一致，9 条补丁通过测试，8 条端到端成功。
- **缓存校验与离线回归门禁**。将隐藏测试、镜像、预算和功能开关纳入配置指纹。按任务配对检查退化和每次成功成本，识别 `longhorizon` 上 `explore` 相对 `text` 的一次补丁回退。用 [check_claims.py](../scripts/check_claims.py) 核对轨迹、CSV、汇总和门禁数字。
- **回归验证**。针对子代理用量漏计、压缩后测试退出码丢失和目录联接过滤等问题补充验证，结合跨平台 CI 和密钥扫描检查交付物。

---

## 四、15 个高频面试深挖题与落地回答

1. **为什么手写 Agent 循环而不是用 LangGraph/LangChain？** 精确掌控 `tool_call/tool` 配对不变量、L1–L4 压缩时机、中止占位符、KV-Cache 前缀稳定性与分段耗时拆账。
2. **TraceCode 怎么防止 Agent“改测试作弊”？** 工具层拦截测试与启动钩子写入；评测层将纯净 Diff 应用至全新容器工作树跑隐藏测试（Stage A/B 分离）。
3. **AST 何时省 Token？** 对比 `text`，`ast` 在 `boltons #513` 第二轮少用 51.4%，在 `bottle #1449` 与 `boltons #475` 却分别多用 23.7% 和 57.7%。每个配置仅跑一次。跨方法定位能否抵消检索开销，还需要更多独立任务验证。
4. **L1–L4 压缩踩过什么真实坑？** ① 摘要劈开 `tool_call/tool` 导致 400；② L1 包裹 `[EXIT=0]` 破坏测试通过正则（M-V3-3）；③ L2 微压缩未清去重缓存（M-V3-5）；④ 恢复热文件使压缩后反变大（L-V3-2，V3.1 已闭合）。
5. **路由校准验证了什么？** 同 6 题重测时，`auto` 补丁通过从 5/6 到 6/6，端到端从 4/6 到 6/6。按任务配对的双侧 McNemar 精确检验分别为 p = 1 和 p = 0.5。门禁通过只说明这些任务没有观察到回退，仍需在未参与调参的任务上复测。
6. **如何定位 `packaging #1504` 的失败？** 三种模式均通过可见测试、未通过隐藏测试。`text` 正常结束但没有补丁，`ast` 超出 Token 预算，`miniswe` 用尽步数。这三种失败需要分别分析。
7. **何时使用 LLM 停止裁判？** `recovery` 中 `text` 和 `goal` 的补丁均为 6/6，`goal` 有两次超出 Token 预算，整组成本是 `text` 的 2.23 倍。有确定性测试时优先用测试，缺少测试时再单独评估裁判的收益。
8. **只读并发怎么保序防竞争？** 同轮连续 `read_only && concurrency_safe` 入池，写/测试设串行屏障并按下标回填；MCP 另设独立 `read_only_tools` 白名单（M-V3-4）。
9. **50 并发怎么保证零重复执行？** MySQL 唯一键 + 参数 SHA-256 哈希 + 线程启动失败释放占位 + 遗留 `tc_runs` 查重（L-V3-6），实测 `1×201 / 49×200 / 0 重复 / 409 冲突`。
10. **SSE 断线补发怎么防丢事件与防挂起？** Redis Stream 单调 ID + `Last-Event-ID` 先 `XRANGE` 再 `XREAD`；终态游标经 `xrevrange` 短路返回 `stream_end`（M-V3-2）。
11. **多 Worker HITL 怎么防并发串单？** 唯一 `approval_id` + Redis Lua 原子核验与状态流转，重放/错单返回 `409`。
12. **Docker 沙箱安全边界在哪？** `--network=none --read-only --cap-drop=ALL` + 非特权用户 + 资源限额 + 超时强杀（含跨平台 `LocalDockerSandbox`）；处理不可信代码仍需评估更强的隔离方案，如 Firecracker 微虚拟机或 gVisor。
13. **本地项目补丁应用/回滚怎么做才安全？** 隔离副本执行 → 跨进程锁 + Git 基线 + fsync 备份清单 + 失败逆向补偿 → 回滚校验 SHA-256 冲突拒绝 + 禁二次回滚。
14. **MCP 接入怎么防越权？** 宿主权限表覆盖工具自述，工作台只允许选择沙箱相对路径，调用时通过宿主注入当前源码。对未绑定的宿主机查询，未设置允许目录或请求越界均拒绝。
15. **PyInstaller + Tauri 2 打包坑？** 冻结后重写 MCP 调用为 `--run-mcp-server repo_intel` 防递归拉起自身；Windows 退出用 `taskkill /F /T /PID` 清理子进程树（M-V3-7）。

---

## 五、面试前复核

1. **通读 3 个骨架文件**：[`loop.py`](../tracecode/runtime/loop.py)、[`context.py`](../tracecode/runtime/context.py)、[`event_bus.py`](../tracecode/server/event_bus.py)（再花 5 分钟看一眼 [`router.py`](../tracecode/runtime/router.py) 的 4 档阈值）。
2. **离线复算**。在仓库根目录执行 `.\.venv\Scripts\python.exe -B scripts\check_claims.py`，核对 `status` 为 `pass`、`upstream.patch_pass` 为 9、`upstream.end_to_end` 为 8。这个命令只读归档，无需网络、模型或 Docker。
3. **核对门禁**。按 [README 的命令](../README.md#快速启动)运行 `compare_runs.py`。默认按补丁判定，加 `--require-completed` 可按端到端成功判定。旧版子代理补记单列在 `check_claims.py` 的 `corrected_tokens` 中。
4. **重跑上游测试**。在仓库根目录依次执行 `.\.venv\Scripts\python.exe scripts\replay_boltons.py` 和 `.\.venv\Scripts\python.exe scripts\replay_upstream_suite.py`。默认从 GitHub 获取锁定版本并使用 WSL2 Docker，需预先配置镜像，不调用模型。预期分别复现 4/4 和 9/9 条判定。

## 六、从 cc-code 到可复验的工程任务

| 优先级 | 参考实现 | TraceCode 的验收方式 |
|---|---|---|
| P0 | `learn-claude-code/s03_permission`、`s04_hooks`、`s08_context_compact` | 沿 [Agent 循环](../tracecode/runtime/loop.py) 跟一遍压缩、审批、执行和停止。用 [预算测试](../tests/test_auxiliary_budget.py) 证明超限后不会派发下一批工具，未执行调用有配对结果。 |
| P0 | `s06_subagent`、`s17_goal_loop` 和 `mini_claude/autonomy.py` | 逐项比较子代理和裁判的增量收益。把子任务、重试和失败成本计入分母，分别报告补丁通过和正常结束。 |
| P1 | `s16_workflow_runtime`、`mini_claude/session.py` | 复用工作流日志和恢复思路，验证重启后不会重复写入，验证过期补丁被拒绝。 |

外部参考可按用途拆开。[SWE-bench](https://github.com/SWE-bench/SWE-bench) 参考真实仓库任务及容器化判定。[mini-SWE-agent](https://github.com/SWE-agent/mini-swe-agent) 适合做独立的极简基线，现有 miniswe 是本地实现。[Harbor](https://github.com/harbor-framework/harbor) 可参考任务环境和评分器分离的目录约定。复用代码前核对对应版本许可证，保留来源和必要声明。

**面试演示**。先[复算三个留出仓库](../benchmarks/holdout/README.md)，再展开控制台中的 humanize 补丁。两种模式都通过冻结测试，但 text 将用户格式化后的字符串重新传给 float，遇到前缀就报错。演示如何保留最初得分、独立记录反例、把反例加入下一轮回归测试。三对样本不足以推广成本结论。

**下一轮**。把本批任务转为回归组，另选未参与调参的仓库。在运行前固定判定规则，单独切换一个工具或停止检查。保留失败与空补丁，先比较正常完成且通过的任务数，再比较每次成功的总成本。

---

## 七、V3.3 增量补充（2026-12-26）

- **架构与复盘索引**：[`ARCHITECTURE.md`](ARCHITECTURE.md) 提炼四大核心权衡与诚实边界（启发式路由、单镜像约束、`repo_intel` 沙箱源码快照范围）；[`postmortems/packaging_1504.md`](postmortems/packaging_1504.md) 复盘 V3.1/V3.2 全部非空补丁将私有函数直接写入 `__reduce__`/`__reduce_ex__` 导致隐藏测试失败的根因。
- **V3.3 单因子消融（闭环 V3.2 成本回退）**：在 [`suite_runs_v33_ablation.json`](../benchmarks/upstream/evidence/suite_runs_v33_ablation.json) 与 [`v31_v32_v33_ablation.json`](../benchmarks/upstream/evidence/v31_v32_v33_ablation.json)（6/6 零 LLM 复验一致，`$0.7349 USD`）中，单独关闭 `run_python`（同时将启用时的 Rule 6 提示收敛为严格按需触发），保留精简 `search_ast`、`read_symbol` 与 `bugfix` 无补丁提醒：6 对总 Token 较 V3.2 降 **-5.26%**（估价降 **-9.61%**）；4 对已过测题降 **-11.59%**（较 V3.1 降 **-5.28%**，估价降 **-13.58%**）；`boltons-475__ast` 从 `43,727 → 31,658 → 25,157`（较 V3.1 降 **-42.47%**）。`packaging-1504` 仍为 0/2。
- **长驻容器复用实测取舍**：[`sandbox_latency.json`](../benchmarks/results/sandbox_latency.json) 验证长驻容器（`docker run -d --init` + `docker exec`）达到 7/7 安全等价性，在 `docker_wsl` 下稳态 P50 提速 `1.19–1.21×`（总耗时 `1.12×`）；因 `wsl.exe` 调用开销主导且启停额外消耗 ~2.5s，因此保留 `TRACECODE_DOCKER_REUSE_CONTAINER=0` 为默认值，体现“以实测而非直觉做默认开关决策”。
- **CLI 与工程卫生**：新增 `tracecode/cli.py` 与 `pyproject.toml` `[project.scripts] tracecode`（支持 `auto`/`explore`/`--goal-judge`/`--verify-before-stop`/`--json`），移除硬编码本地路径改为 `TRACECODE_DEFAULT_PROJECT_PATH`，版本统一为 `3.3.0`。
