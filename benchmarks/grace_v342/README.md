# Grace Turn 实验说明

[逐题报告](report.md) · [冻结协议](protocol.json) · [主实验响应统计与补丁](evidence.json) · [收尾指令复测](summary_ab.json) · [生产指令复验](deployed.json) · [原始失败筛选](../holdout_v341/late_stops.json)

## 问题与实验设计

这次要测的是，在 Agent 已完成修改、刚通过测试且余额不够再发送完整上下文时，能否用一次无工具短请求正常结束。主指标是端到端成功，要求模型正常结束，且独立验收同时通过可见和隐藏测试。模型自己报出的测试结果没有计分权。

从上轮七个正确补丁但超预算的样本里，预先选出上一步最后一个工具为成功的 `run_tests` 的全部四题。沿用 Flash 服务标识、镜像、仓库切片、每题的路由、16 步、96,000 Token 和 32,000 字符上下文。组内只切换 `AgentRuntime(enable_grace_turn=...)`。两侧都保留调用前预测、旧结果压缩和停止检查。每题两侧顺序交替，保留失败和未触发记录。每个补丁在隔离工作树上做两次独立判定。

| 组别 | 固定什么 | 重新做什么 | 能回答的问题 |
|---|---|---|---|
| 重放原决策 | 原末轮之前的模型工具请求和已消耗用量 | 在新沙箱执行原工具请求，包括编辑和 pytest。此后允许模型实时继续，或按预算规则直接停止 | 到达原失败位置时，开启宽限能否挽救已经正确的补丁 |
| 从头运行 | 题面、初始代码、配置 | 两侧都从零请求模型、选择工具、修改和测试 | 独立运行时有多少次自然触发，哪些任务根本没有到达收尾阶段 |

重放组核验工具决策摘要、编辑后末次测试退出码、干预前余额、最终补丁 SHA-256 和独立测试判定。工具结果均由当前沙箱重新生成，耗时和日志不保证逐字相同。关闭组若在调用前被预测器拦截，新增模型用量即为零。四题都来自历史失败集，每题只做一对完整运行，非随机留出样本。不能将两组相加估算总体提升，也不能把自然运行中未触发机制的胜负归因于收尾宽限。

## 对照后优化

重放组两侧的补丁都与历史补丁一致。关闭时三次由预算预测直接拦截，只有 distro 继续发出一次真实请求。开启后四次都使用短请求，三次正常结束。四次实际用量均未跨越 96,000 Token，本实验测到的是提前缩短上下文的收益，无法单独证明允许超额本身有效。

从头运行时，开启组的 distro 正常结束，但没有触发宽限。marshmallow 与 pyflakes 两侧没有生成补丁。validators 的两份补丁都通过独立验收，但包含临时检查脚本，仍需人工审查。末轮前均未满足立即收尾条件。

原版收尾指令在 pyflakes 上达到 384 Token 输出上限，返回被截断。尽管补丁验收成功，主实验仍按端到端失败记录。保留四份实际收尾输入，进行两轮交替顺序的真实请求，每次仅替换系统指令。新指令要求两行，第一行简述修改，第二行复述 pytest 范围与通过、跳过计数。上限、模型、用户消息和有效性检查均保持不变。计数核对依赖字面匹配，不能验证对补丁的全部描述。

原版主实验使用标签 `v3.4.2-grace-ab`。生产版本采用后续指令，未重算原实验。两套数据都保留，服务标识和统一费率无法证明上游权重或实际账单。

## 验证方式

在仓库根目录运行。离线审计复算已归档统计，不发模型请求。原始模型交流、密钥和本机路径没有放入归档。

```powershell
.\.venv\Scripts\python.exe -B scripts/audit_grace_ab.py
.\.venv\Scripts\python.exe -B -m pytest -q tests/test_grace_ab.py tests/test_v341_runtime.py
```

Docker 重放要求同一镜像和 WSL2 发行版。下列命令独立重验 16 份补丁。初次缺少上游缓存时会下载已锁定的源码归档。它不调用模型，也不会复现在线生成的随机性。

```powershell
$dir = Join-Path $env:TEMP ("grace-replay-" + [guid]::NewGuid())
$code = Join-Path $dir 'code'
git worktree add --detach $code v3.4.2-grace-ab
.\.venv\Scripts\python.exe -B "$code\scripts\run_grace_ab.py" replay --work "$dir\work" --archive benchmarks/grace_v342/evidence.json
git worktree remove $code
.\.venv\Scripts\python.exe -B scripts/run_grace_ab.py replay --work "$dir\short" --archive benchmarks/grace_v342/deployed.json
```

重新执行付费主实验需原 96k 实验的私有 `traces` 目录及原模型配置。使用冻结标签中的 `scripts/run_grace_ab.py`，将 `--source` 指到包含 `traces` 的父目录，`--work` 指到不存在的新目录，依次执行 `freeze` 和 `run`。仅有公开补丁无法恢复全部模型决策。

执行指令对照可将 `summary_ab.json` 的 `protocol` 对象保存至新目录的 `summary_protocol.json`，使用主分支的 `python scripts/compare_grace_summary.py run --work <新目录>`。复验部署版四条原决策使用 `python scripts/verify_grace_short.py --source <原96k目录> --work <新目录>`。这两步都会调用模型。部署版复验和最后一条 Docker 命令对应 `v3.4.2` 标签，后续运行时变化请切换至该版本。
