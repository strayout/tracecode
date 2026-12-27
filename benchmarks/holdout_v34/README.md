# V3.4 多仓库留出实验

本实验选取 15 个独立 Python 仓库各一个历史修复 PR。每题使用能独立复现缺陷的源码与测试切片，保留上游许可信息、基础提交、修复提交、文件哈希和测试提取行号。未使用留出结果调整路由阈值。原三题留出集和早期上游开发集未混入本轮。

[冻结协议](protocol.json) · [基础版与上游修复验证](ground_truth.json) · [逐题报告](report.md) · [统计汇总](summary.json) · [补丁与判定](evidence.json)

## 先看证据的边界

- **输入**。每题的题面、可见测试提示和基础快照对六组一致。上游修复及隐藏测试留在评测端。每份清单可在 [manifests](manifests/) 中核查。切片不等价于在上游全仓执行完整 CI。公开 PR 也可能存在于模型训练数据中。
- **验证**。每个基础版和修复版分别在两份全新的工作树中执行可见、隐藏测试。基础版可见测试合计 861 通过、68 跳过，另有子测试。隐藏测试共 55 项，其中基础版 36 失败、19 通过，上游修复全部通过。15 题各自至少有一个失败用例恢复。bidict 用固定输入取代 Hypothesis 生成器，tenacity 的新增隐藏断言只覆盖同步场景。部分任务使用本地可见冒烟测试，具体以清单的 `extra_files` 和说明为准。
- **模型**。Flash 对应 `deepseek-v4.1-flash-1214`，Astra 对应 `gpt-6.3-astra`。名称是配置的服务标识，无法据此独立验证上游权重。协议只保存接口模式与配置摘要。实际 URL 和密钥留在本地。
- **策略**。`miniswe` 是自研单一 shell 工具循环，未运行官方 mini-SWE-agent。`static` 在当前运行时复现 V3.3 的静态分流，禁用新增引用工具与运行时升级，极小任务保持完整 text 循环。`dynamic` 用 V3.4 先验、AST 引用检索、模块图与按需升级。两组运行时均关闭 `run_python` 和目标裁判，开启结束前检查。极简组的 shell 仍可执行 Python。各策略比较整体效果，不分离单个改动的因果作用。
- **预算**。每组每题一次，12 步、48,000 Token 停止阈值、32,000 字符上下文预算。Token 在服务返回后检查，末轮可能越界。输入、输出、辅助调用和失败尝试均计入统计，模型缓存按输入全价。默认每百万输入和输出分别按 ¥14.4、¥57.6 计算，用来比较工作量。若两家价格比例不同，请使用真实费率重算。
- **判定**。模型在沙箱中跑测试的自述不计分。先排除测试路径篡改，再让候选补丁在独立可见和隐藏工作树中各执行一次，换新工作树再验一轮。端到端成功还要求正常结束。每个 PR 是一个配对单位，不能把 90 次尝试当成 90 个独立样本。统计结果为描述性比较。

## 已归档结果的复核

在仓库根目录执行。第一组只读取文件，无需 Docker、密钥或网络。校验脚本对比独立冻结协议、15 份清单、题目哈希、工具记录、费用、配对统计和报告。它不能证明补丁正确，复验补丁需要下一组命令。

```powershell
.\.venv\Scripts\python.exe -B scripts/audit_v34.py
.\.venv\Scripts\python.exe -B scripts/run_holdout_v34.py score
```

使用 WSL2 Docker 和同一镜像重放全部判定，无模型调用。缺失的提交归档会从 GitHub codeload 下载至 `%TEMP%\tc34cache\tarballs`，仅提取清单锁定的文件。重放要求冻结版本的运行时与镜像摘要一致。

```powershell
$work = Join-Path $env:TEMP ("tc34-replay-" + [guid]::NewGuid())
.\.venv\Scripts\python.exe -B scripts/run_holdout_v34.py replay --work $work --jobs 4
```

## 测试范围诊断

在 [distro #319 的步骤摘录](distro_trace.json) 中，Astra 动态组第 4 步执行协议指定的三条测试，全部通过。第 5 步直接运行整套 pytest，第 6 步运行 `TestOSRelease` 类，连续失败后解锁只读探索。模型随后没有调用子代理。第 8 步触发结束前验证提醒，第 10 步在 50,102 Token 停止。补丁通过独立验收，端到端计失败。

这份切片只带三个发行版样本。[在未修改基础版上复查](scope_check.json)，全套测试已有 144 失败、61 通过，整个测试类已有 22 失败、3 通过。其余 14 个仓库切片的默认 pytest 均成功。扩大范围后的失败不足以证明出现了新增回归，也不能由此判断子代理改善了结果。后续实验应为候选测试范围建立同范围基线，并分开记录环境失败和新增失败。本次保留全部 15 题和原判定。

复现这项事后检查无需模型。命令在独立目录输出 `scope_check.json`。

```powershell
$scope = Join-Path $env:TEMP ("tc34-scope-" + [guid]::NewGuid())
.\.venv\Scripts\python.exe -B scripts/probe_v34_scope.py --work $scope
```

## 用自己的单价重算

可选 JSON 文件以完整模型 ID 为键，值包含 `input` 和 `output` 两项非负单价，可再提供 `cached_input`。单位均为元人民币每百万 Token。只填费率，不放密钥。`audit_v34.py --rates` 按服务报告的缓存命中量分别计算，未提供缓存价时沿用输入价。重算只输出到终端。

```powershell
.\.venv\Scripts\python.exe -B scripts/audit_v34.py --rates "$env:TEMP\rates.json"
```

## 另起实验

下列命令不会改写已发布归档。先在工作台为每个目标模型配置唯一服务。未在工作台配置的名称会使用环境配置的默认接口，请提前确认该接口支持目标模型。只有 `run` 调用模型、可能产生费用。新运行的轨迹、产物和转录保存在私有工作目录，勿直接发布。

```powershell
$work = Join-Path $env:TEMP ("tc34-" + [guid]::NewGuid())
$python = ".\.venv\Scripts\python.exe"
& $python -B scripts/run_holdout_v34.py verify-gt --work $work
& $python -B scripts/run_holdout_v34.py freeze --work $work --models "deepseek-v4.1-flash-1214,gpt-6.3-astra"
& $python -B scripts/run_holdout_v34.py run --work $work --jobs 4 --output "$work\evidence.json"
& $python -B scripts/run_holdout_v34.py score "$work\evidence.json"
& $python -B scripts/run_holdout_v34.py replay --work $work "$work\evidence.json"
```

只做小规模试验时，在 `verify-gt` 和 `freeze` 两步都加相同的 `--tasks attrs_1513,click_3434`。中断后先确认进程已经退出，再用同一目录执行原 `run` 命令。已完成的单元复用判定，已保存轨迹的单元仅重做评测。协议、工作树、镜像或服务身份变化时拒绝续跑。模型请求与本地轨迹落盘之间发生进程故障仍可能产生额外调用。
