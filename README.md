# TraceCode · 可验证的编程 Agent 运行时与评测平台

一次修复任务里，模型可能找错调用方、在改完代码后耗尽预算，或者只通过自己见过的测试。TraceCode 将这些情况分开记录。运行时在隔离工作树里修改代码，评测器拿到补丁后从干净副本重新执行测试。

**V3.4 留出实验**覆盖 15 个独立 Python 仓库的 15 个历史修复 PR。每个模型分别运行极简循环、静态路由和动态路由，共 90 次尝试。每题独立检查基础版本能否复现缺陷，以及上游修复能否消除缺陷。

**V3.4.1** 将生产默认值调整为 14 步、96,000 Token，新增调用前预测、测试基线比较和受限收尾。[预算与提示词对照](benchmarks/holdout_v341/README.md) 单独保留 16 步实验，使用 `v3.4-eval` 和 `v3.4.1-prompt` 两个冻结版本重放。新运行时机制未纳入这两组对照。

**V3.4.2** 的 [Grace Turn 单因子对照](benchmarks/grace_v342/report.md) 针对四份已通过验收但超预算的补丁。重新执行原模型决策，再用真实模型收尾，端到端从 0/4 变为 3/4。从头独立运行时四题均未触发宽限，尚未观察到可归因的整体提升。

[逐题结果](benchmarks/holdout_v34/report.md) · [冻结协议与复现](benchmarks/holdout_v34/README.md) · [运行时架构](docs/ARCHITECTURE.md) · [失败复盘](docs/postmortems/packaging_1504.md)

## 从一次运行读懂系统

```mermaid
flowchart LR
    A["任务和仓库切片"] --> B["选择初始工具集"]
    B --> C["整理上下文 · 请求模型"]
    C --> D["检查预算与权限"]
    D --> E["在沙箱中检索、编辑、测试"]
    E --> F["记录结果 · 判断是否升级"]
    F --> C
    D --> G["停止并导出补丁"]
    G --> H["审计改动路径"]
    H --> I["全新工作树 A · 可见测试"]
    H --> J["全新工作树 B · 隐藏测试"]
    I --> K["独立重放与成本核算"]
    J --> K
```

| 工程问题 | 实现 | 可观察证据 |
|---|---|---|
| 何时增加工具 | [初始路由和升级条件](tracecode/runtime/router.py)结合仓库规模、检索结果、编辑失败与剩余预算 | [决策循环](tracecode/runtime/loop.py)记录触发步骤、原因、前后工具集，检查点保留状态 |
| 修改后怎样查到最新的跨文件引用 | [AST 工具](tracecode/tools/ast_tools.py)和 [MCP 绑定](tracecode/mcp/client.py)共享沙箱源码视图 | [集成测试](tests/test_v34_upgrades.py)仅修改沙箱副本，比较两条检索路径并检查伪造输入 |
| 费用如何归集 | [上下文管理](tracecode/runtime/context.py)保留近期消息和工具配对，摘要、探索子代理及可选裁判回计父任务 | [成本审计](scripts/audit_v34.py)支持按模型输入、缓存和输出单价重算，失败尝试也计费 |
| 如何防止改测试得分 | [评测器](tracecode/eval/harness.py)先检查测试路径，再在可见和隐藏工作树分别应用源码补丁 | [归档](benchmarks/holdout_v34/evidence.json)保存补丁摘要、判定、停止原因与工具序列 |

## 评测结果与证据

### V3.4 · 两个模型和三种运行策略

基础版本合计通过 861 个可见测试，隐藏测试 36 失败、19 通过。应用上游修复后 55 个隐藏测试全部通过。每题使用锁定提交的可运行切片，未用留出结果调整阈值。极简基线是自研单工具循环，静态组在当前代码上重建旧分流，动态组同时引入新的初始策略、引用工具及运行中升级。

**43 次补丁通过，30 次端到端成功。** 其余 13 次中有 12 次耗尽 Token，1 次用完步数。90 条判定全部经独立 Docker 重放一致，包含无补丁的运行。共生成 48 份非空补丁，按 SHA-256 去重后为 41 份。

| 模型 | 策略 | 补丁通过 | 正常完成且通过 | 总 Token | 每次成功参考费用 |
|---|---|---:|---:|---:|---:|
| GPT-6.3 Astra | 极简 | 10/15 | 8/15 | 406,278 | ¥0.8478 |
| GPT-6.3 Astra | 静态 | 11/15 | 9/15 | 549,892 | ¥0.9567 |
| GPT-6.3 Astra | 动态 | 11/15 | 9/15 | 562,641 | ¥0.9663 |
| DeepSeek Flash | 极简 | 6/15 | 2/15 | 694,283 | ¥6.5191 |
| DeepSeek Flash | 静态 | 4/15 | 1/15 | 809,202 | ¥15.2493 |
| DeepSeek Flash | 动态 | 1/15 | 1/15 | 773,017 | ¥14.3728 |

**工程判断**。Astra 动态组相对静态组在 tenacity 上新增一次成功，在 bidict 上损失一次，13 题持平，总 Token 高 2.32%。30 次动态运行仅 1 次触发中途升级。该次运行扩大测试范围后遇到了[基础版本已有的失败](benchmarks/holdout_v34/README.md#测试范围诊断)。这些数据不足以证明动态升级提升了成功率或降低了成本。

**如何算钱**。所有组统一按每百万输入 ¥14.40、输出 ¥57.60 核算，失败尝试计费，缓存不打折。90 次累计 3,795,313 Token，按此标准约 ¥66.75。实际服务费率未知。每次成功参考费用等于组内全部参考费用除以正常完成且通过的次数。[用自己的费率重算](benchmarks/holdout_v34/README.md#用自己的单价重算)无需再次调用模型。

### 早期实验

以下历史实验采用不同题目和配置，结果按批次列出。

**三个新仓库的留出实验**　text 和 ast 均正常完成且通过 3/3，分别估价 ¥1.9517 和 ¥2.1313。六份补丁均已在独立容器中复验。事后追加的 humanize 格式兼容性检查发现 text 与上游修复均有 3/5 抛出异常。原始得分保持冻结。查看[协议与复现命令](benchmarks/holdout/README.md)、[六份补丁](benchmarks/holdout/evidence.json)和[事后检查](benchmarks/holdout/compatibility.json)。

### 1. 自建任务评测（`gpt-6.3-astra`，WSL2 Docker）

**补丁通过**要求可见和隐藏测试均通过，且未检测到篡改测试。**端到端成功**还要求运行状态为 `completed`。超出预算前写入的补丁可能通过测试。成本按归档费率估算，计入失败尝试，未扣提示词缓存折扣。

| 套件 | 规模 | 关键结果 | 证据 |
|---|---|---|---|
| **V3 多轮评测** | 8 题 × 2 模式 × 3 轮 = 48 次 | `text` / `miniswe` 补丁通过 **24/24 与 20/24**，端到端 **24/24 与 19/24**。平均每次尝试 ¥0.3628 与 ¥0.4163，每次补丁通过 ¥0.3628 与 ¥0.4996 | [V3 汇总](benchmarks/results/v3_eval/summary.json) |
| **V3.0 → V3.1 路由校准** | `longhorizon` 同 6 题重测 `auto` | 补丁通过 5/6 → 6/6，端到端 **4/6 → 6/6**。含子代理用量共 387,673 → 285,746 Token（下降 26.29%） | [路由门禁](benchmarks/results/v3_eval/router_v30_to_v31_gate.json) · [用量补记](benchmarks/results/v3_eval/subagent_token_accounting.json) |
| **V3 Recovery** | 6 题 × 3 模式 = 18 次 | 三种模式的补丁均通过 6/6。`text`、`auto`、`goal` 端到端分别为 **6/6、6/6、4/6**，总成本分别为 ¥2.62、¥2.79、¥5.85 | [配对结果](benchmarks/results/v3_eval/paired_gates.json) |
| **V2 对照** | 6 道压力题和 8 道缺陷题 | `v2_stress` 的 `text` 从 V2.0 的 5/6 提高到 V2.1 的 6/6，Token 下降 29.1%。`realworld` 中 `text` 通过 8/8，`miniswe` 通过 6/8 | [版本对照](benchmarks/results/v2_eval/v20_vs_v21_delta.json) · [V2 报告](benchmarks/results/v2_eval/report.md) |
| **Slice 2 三模式消融** | 12 题 × 3 模式 = **36 次** | `oneshot` 11/12 (4,788 tok) · `text` **12/12** (26,238 tok) · `ast` **12/12** (29,107 tok, 小仓 `+10.93%`) | [`benchmarks/results/slice2/report.md`](benchmarks/results/slice2/report.md) |

**如何解读这些数字**

- V3.0 汇总含 84 条运行记录，其中 48 条是当次新跑的多轮评测，另 36 条来自归档缓存。V3.1 另跑了 6 条校准记录。
- 多轮评测中，两种模式都在三次内通过了全部 8 题。按每题三轮的通过次数比较，`text` 在 4 题领先，4 题持平，双侧符号检验 p = 0.125。按尝试计，平均成本下降 12.86%。按补丁通过次数计，成本下降 27.38%。
- 路由校准和重测用了相同的 6 题，尚未验证在新任务上的效果。V3.0 的父代理记录为 352,524 Token，另补记子代理 35,149 Token。旧版估算上界为 ¥6.6145，新版估算为 ¥4.7575，相对该上界下降 28.08%。门禁检查观测到的退化，不能据此判断统计显著性。

### 2. 上游历史 PR 复验（3 个仓库，4 个 PR）

归档中的 **13/13 条判定复验一致**。其中 9 条补丁通过，8 条运行正常完成且通过。13 条记录含 3 条空补丁，非空补丁按 SHA-256 去重后有 6 份。下表展示 `boltons #513` 第二轮及其余三个 PR 的结果。

| 任务（License / 模块规模） | `text` | `ast` | `miniswe` | 结论 |
|---|---|---|---|---|
| **`boltons #513`** (BSD-3, `ioutils.py`, R2) | PASS · 113,645 tok · ¥1.80 | **PASS · 55,256 tok (`-51.4%`) · ¥0.91** | — | 跨多方法类修复，AST 减半 |
| **`bottle #1449`** (MIT, `bottle.py` **4,674 LOC**) | **PASS · 15,576 tok · ¥0.24 · 44.7s** | PASS · 19,260 tok · ¥0.29 · **39.5s** | PASS · 13,584 tok · ¥0.26 · 124.1s | 三个模式各跑一次，生成相同补丁 |
| **`boltons #475`** (BSD-3, `strutils.py` **1,388 LOC**) | PASS · 27,734 tok · ¥0.42 | PASS · 43,727 tok · ¥0.65 | **PASS · 11,219 tok · ¥0.18** | 单行正则修复，`text`/极简更省 |
| **`packaging #1504`** (Apache/BSD, `ranges.py` **2,342 LOC**) | 正常结束，隐藏测试失败 | 超出 Token 预算 | 用完步数 | 三个模式均未通过隐藏测试 |

[`boltons #513` 的两轮记录](benchmarks/upstream/evidence/runs.json)中，首轮 `text` 和 `ast` 都超出 Token 预算，但 `text` 的补丁通过了测试。第二轮提高了预算并改变了原始评测的工作树隔离方式。另见[其余三个 PR 的 9 条记录](benchmarks/upstream/evidence/suite_runs.json)以及 [V3.2 工具升级对照（`run_python` + `read_symbol` + 精简 `search_ast` + `bugfix` 无补丁提醒，6/6 零 LLM 复验一致，累计 **19/19**）](benchmarks/upstream/evidence/v31_vs_v32_comparison.json)：`boltons-475__ast` 降 **`-27.6%`** 且 `ast` 在两道已解大文件题反超 `text`，`packaging-1504__text` 由空补丁改为写出 2,496B 真实补丁（但 `run_python` 在简单题额外复现导致总 Token `+12.7%`，`packaging-1504` 仍未过隐藏私有引用契约）。复验比对可见测试、隐藏测试、综合判定、作弊标记和失败原因五个字段。

### 3. 后端压测、安全闭环与审计

- **MySQL 8.0 + Redis 7 Streams**（[`backend_stress.json`](benchmarks/results/backend_stress.json)）：10 线程写入 40 条轨迹，吞吐量 **42.7 QPS**；50 并发幂等 `1×201 / 49×200 / 0 重复 / 冲突 409`；Redis Streams `XREAD` **250.9 eps**（P95/P99 16 ms，**125/125 无损补发**）；检查点恢复 **20/20**，另用模拟模型向 Agent 运行时注入故障并验证续跑。
- **OpenHarmony RAG 事务级 Git 应用/回滚**（[`git_apply_rollback_proof.json`](benchmarks/results/real_project_demo/git_apply_rollback_proof.json)）：冲突拒绝、字节级 SHA-256 精确回滚、二次回滚拒绝。
- [第 5 轮审计记录](docs/audits/v3_audit.md)列出了子代理用量漏计、压缩恢复和目录过滤等问题及修复验证。

### 4. V3.3 增量验证（单因子消融 · 长驻容器微基准 · CLI 与卫生）

- **V3.3 单因子消融**（[`suite_runs_v33_ablation.json`](benchmarks/upstream/evidence/suite_runs_v33_ablation.json) · [`v31_v32_v33_ablation.json`](benchmarks/upstream/evidence/v31_v32_v33_ablation.json)，6/6 零 LLM 独立复验一致，`$0.7349 USD`）：独立关闭 `run_python`（仅保留精简 `search_ast`、`read_symbol` 与 `bugfix` 无补丁提醒）后，全部 6 对总 Token 较 V3.2 降 **-5.26%**（360,018 → 341,089）、估价降 **-9.61%**（¥5.8540 → ¥5.2915）；4 对已过测题降 **-11.59%**（较 V3.1 降 **-5.28%**，估价降 **-13.58%**）；3 对 `ast` 降 **-9.66%**（较 V3.1 降 **-14.93%**，`boltons-475__ast` 较 V3.1 累计 **-42.47%**）。`packaging-1504` 仍 0/2（详见 [`docs/postmortems/packaging_1504.md`](docs/postmortems/packaging_1504.md)）。上述消融独立归档，不混入原 13 条上游基准或冻结留出集。
- **长驻硬化容器复用微基准**（[`sandbox_latency.json`](benchmarks/results/sandbox_latency.json)，`$0.00` LLM）：`7/7` 安全加固等价性全部通过（`uid=1000`、只读根文件系统、断网、`NoNewPrivs=1`、`CapEff=0`、`/tmp` 与 `/workspace` 可写、退出零残留容器）。在 `docker_wsl` 下，轻量 Python（15×）稳态 P50 `1609 → 1328 ms`（**`1.21×`**，总耗时 `1.12×`），`pytest`（10×）稳态 P50 `3687 → 3094 ms`（**`1.19×`**，总耗时 `1.12×`）。由于 `wsl.exe` 跨进程开销主导，实测支持 `TRACECODE_DOCKER_REUSE_CONTAINER=0` 作为 `docker_wsl` 默认值，同时对原生 Linux Docker 保留可选开启。
- **CLI V3 对齐与仓内卫生**：新增 [`tracecode/cli.py`](tracecode/cli.py) 与 `pyproject.toml` `[project.scripts] tracecode` 入口（支持 `auto`/`explore`/`--goal-judge`/`--verify-before-stop`/`--max-steps`/`--max-tokens`/`--json`，`scripts/run_cli.py` 委托复用）；移除硬编码本地路径改为 `TRACECODE_DEFAULT_PROJECT_PATH` 环境变量注入；包、服务、MCP 客户端与桌面端版本统一为 **`3.3.0`**。

## 文档索引

- **项目交接文档（状态快照 / 冻结红线 / 快速验收 / 下一步）**：[`docs/HANDOFF.md`](docs/HANDOFF.md)
- **运行时架构与验证边界**：[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- **`packaging #1504` 失败根因复盘**：[`docs/postmortems/packaging_1504.md`](docs/postmortems/packaging_1504.md)
- **简历与面试实战手册**：[`docs/RESUME_PROJECT_PLAYBOOK.md`](docs/RESUME_PROJECT_PLAYBOOK.md)
- **跨 Agent 协作记录**：[`docs/COLLABORATION.md`](docs/COLLABORATION.md)
- **Audit #5 结项报告**：[`docs/audits/v3_audit.md`](docs/audits/v3_audit.md)

## 快速启动

在仓库根目录按需执行以下 PowerShell 命令。示例使用已装好项目依赖的 Windows 虚拟环境。启动界面前需构建 `web` 和 `workbench-web`，构建步骤见[持续集成配置](.github/workflows/quality.yml)。两条上游复验命令默认使用 WSL 发行版 `Ubuntu-E` 和镜像 `tracecode-sandbox:py311`，可用 `--distro`、`--image` 指定现有环境。

```powershell
# 1. 只读核对冻结协议、上游归档与成本，无需网络、Docker 或模型密钥
.\.venv\Scripts\python.exe -B scripts\audit_v34.py
.\.venv\Scripts\python.exe -B scripts\check_claims.py

# 2. 启动已构建的工作台和控制台，默认端口 8799
# 可选。若服务需要原生 Docker 后端，先取消下一行注释
# $env:TRACECODE_SANDBOX_BACKEND="docker_local"
.\start_console.bat

# 3. 重跑上游测试，默认从 GitHub 下载锁定版本，需 WSL2 Docker，不调用模型
.\.venv\Scripts\python.exe scripts\replay_boltons.py
.\.venv\Scripts\python.exe scripts\replay_upstream_suite.py

# 4. 离线对比同 6 题的补丁结果。追加 --require-completed 可按端到端成功判定
.\.venv\Scripts\python.exe scripts\compare_runs.py benchmarks\results\v3_eval\longhorizon benchmarks\results\v3_eval\longhorizon_v31_auto\longhorizon --baseline-mode auto --candidate-mode auto --allow-config-change

# 5. 运行全量测试与密钥扫描。集成测试依赖本机服务和测试项目
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts\audit_secrets.py
```

### 添加、对比和切换模型

1. 在本地 Web 或 Windows 桌面工作台点击左侧「多模型对比」→「添加模型」。先填服务地址（如 `https://api.example.com/v1`），再填该地址的 API Key。远程服务要求 HTTPS，本机回环地址支持 HTTP。
2. 点击「从服务读取模型」，或手动输入模型 ID。支持 OpenAI 兼容的 Chat Completions 和 Responses 协议。每次可保存同一服务下的 1 至 32 个模型。「保存并使用」会选中第一个模型，不发起推理。
3. 在「多模型对比」中勾选 1 至 4 个模型，输入同一道题后点击「开始对比」。每个模型请求最多输出 512 Token，只发送题目，不带会话历史和项目文件，也不调用工具。服务商可能收费。填写输入和输出单价后可按用量估算人民币费用，同批添加的模型共用单价，定价不同时请分批添加。
4. 点击结果下的「在工作台使用」，或在输入框的模型菜单切换。选择从下一轮任务生效，正在运行的任务继续使用原模型。新服务可能收到近期对话摘要和项目内容。要隔离历史，请新建会话。执行编程任务还需要服务支持工具调用。

Windows 使用当前账户的 DPAPI 加密保存手动添加的配置，位于 `%LOCALAPPDATA%\TraceCode\models`，按运行数据库路径区分。其他平台只保存在服务内存中。更换地址或密钥时先添加新配置，再删除旧配置。删除后依赖原配置的检查点无法续跑。

### 桌面工作台

本地 Web 的 `/` 是工作台，`/console` 保留原控制台。Windows 桌面端和 `start_console.bat` 优先使用 8799。若旧版服务占用该端口，两者会依次尝试 18799 和 18800。也可以在启动桌面进程前设置 `$env:TRACECODE_DESKTOP_PORT = "18799"`。端口只控制连接地址，数据目录仍由 `TRACECODE_HOME` 决定。下面的冒烟测试会自动使用独立端口与临时目录，不会关闭已有服务。

```powershell
npm.cmd --prefix web run build
npm.cmd --prefix workbench-web run build
.\.venv\Scripts\python.exe desktop/build_sidecar.py
cargo build --locked --release --manifest-path desktop/src-tauri/Cargo.toml
.\.venv\Scripts\python.exe desktop/smoke.py
```

## 目录结构

- `tracecode/` — 核心源码（`llm/`、`runtime/`、`tools/`、`mcp/`、`sandbox/{base,local_temp,docker_wsl,docker_local}.py`、`storage/`、`server/`、`eval/`）
- `workbench-web/` — Claude 风格 React 19 + TS 5.8 工作台（`/`，含模型切换与工具升级记录）
- `web/` — React 19 + TS 评测与回放审计控制台（`/console`，含 3 仓 4 PR 数据和路由校准结果）
- `desktop/` — Tauri 2 桌面客户端 + PyInstaller 自包含 Sidecar（内置 `repo_intel` MCP）
- `benchmarks/` — 5 套自建套件 + 4 个真实上游开源 PR（`boltons #513/#475`、`bottle #1449`、`packaging #1504`）+ 实测结果
- `scripts/` — 启动、评测、配对门禁、上游验证与零 LLM 复验、压测与零密钥审计脚本
- `tests/` — 全量单测、集成测试、跨平台沙箱、事务回滚、配对门禁与分布式恢复测试
- `docs/` — 简历手册、协作记录、对抗性审计报告与双前端实测截图
