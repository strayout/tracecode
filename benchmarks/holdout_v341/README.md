# V3.4.1 预算与引用工具对照

[结果表](report.md) · [预算组协议](budget/protocol.json) · [预算组补丁与判定](budget/evidence.json) · [提示词组协议](prompt/protocol.json) · [提示词组补丁与判定](prompt/evidence.json) · [工具记录](references.json) · [中断记录](interruptions.json)

## 这两组实验能回答什么

预算放宽后，补丁通过从 43/90 增至 52/90，端到端成功从 30/90 增至 45/90。每次成功的参考费用从 ¥2.22 升至 ¥2.28。若把所有限流中断都计作端到端失败，新预算首轮为 42/90。[末轮摘录](late_stops.json) 中仍有七份补丁通过后因 Token 耗尽而停止，其中四次在前一步末尾已有通过的测试。它们适合后续单独检验收尾机制。

| 问题 | 控制组 | 实验组 | 保持一致的条件 |
|---|---|---|---|
| 放宽预算后，多少正确补丁能正常结束 | 原 V3.4 的 12 步、48,000 Token | 16 步、96,000 Token | `60ff946` 的运行时、15 个仓库切片、两个模型、三种策略、镜像、服务配置摘要、参考费率 |
| 显式提示是否让模型调用引用检索 | 复用预算组的六条动态运行 | `80dc488` 增加一段工具引导 | 两模型各做 bidict、pathspec、tenacity 三题，16 步、96,000 Token，工具定义与评测器一致 |

选择三题的原因分别是反向映射的类方法、匹配逻辑的多种实现、重试等待策略的调度。处理组运行前已将题号、模型范围和预算写入 `v3.4.1-prompt` 标签说明。模型每个组合只跑一次，调用次序没有随机化，题目在前一轮已见。两档预算同时调整了步数和 Token 数，无法分解各自的贡献。模型标识来自服务配置，无法独立核验底层权重。

提示后，Astra 三题都在第 2 步调用了 `find_references`，对照组为零次。查询 `_set_reversed`、`match_file`、`BaseRetrying._run_wait` 分别显示 1、26、1 条引用。Flash 两组都没有成功调用引用检索。两组均为 Astra 三题通过且正常结束、Flash 三题补丁未通过。观察到的变化限于工具使用。这六对样本没有显示修复率提升。

## 统计与复验边界

- 每个仓库是一个配对单位。补丁通过要求独立可见和隐藏测试成功且通过测试路径审计。端到端还要求运行正常结束。每份补丁在隔离工作树中独立验证两次。原始切片的边界见 [V3.4 说明](../holdout_v34/README.md)。
- 预算组最初以 12 路运行，遇到 7 次服务限流，仅对这些中断以 2 路各补跑一次，包括已经产生可通过补丁的尝试。首轮中断有一条未返回用量和可评分记录。其余六条的首轮补丁判定和全部已知用量保存在中断记录。无论补跑成败，都采用补跑记录。正常完成、预算停止与步数耗尽的任务均未重试。提示词组并发为 3。
- 价格按每百万输入 ¥14.4、输出 ¥57.6 比较，缓存按输入全价。中断消耗另列。费用是标准化工作量，实际账单由服务方决定。
- 工具记录由本机轨迹按步骤和工具调用 ID 提取，同步核对归档的请求序列。命中数只计算可见输出中的 Python 路径行。离线脚本能检查摘录和请求的一致性，不能从补丁反推原始模型交流。私有轨迹和接入凭据均未提交。
- 生产默认值为 14 步和 96,000 Token。调用预测、收尾宽限、同范围测试比较和提前压缩在冻结对照之后实现。评测数据不支持对这些机制做收益归因。规则及边界见[架构说明](../../docs/ARCHITECTURE.md)。

## 离线审计

在主分支根目录运行，无需模型、Docker 或网络。

```powershell
.\.venv\Scripts\python.exe -B scripts/audit_v34.py
.\.venv\Scripts\python.exe -B scripts/audit_v341.py
.\.venv\Scripts\python.exe -B -m pytest -q tests/test_v341_runtime.py tests/test_v341_audit.py
git diff v3.4-eval v3.4.1-prompt -- tracecode/runtime/loop.py
```

## Docker 重放

在项目根目录的 PowerShell 中执行。需要同一 WSL2 Docker 镜像，缺少源码缓存时会下载已锁定的上游归档。命令创建两个临时工作树和独立重放目录，原实验、预算对照和提示词对照依次应有 90、90、6 条匹配。重放不请求模型。请使用全新目录，保留运行时摘要检查。

```powershell
$root = (Get-Location).Path
$py = Join-Path $root '.venv\Scripts\python.exe'
$temp = Join-Path $env:TEMP ("tracecode-replay-" + [guid]::NewGuid())
$base = Join-Path $temp 'base'
$prompt = Join-Path $temp 'prompt'
git worktree add --detach $base v3.4-eval
git worktree add --detach $prompt v3.4.1-prompt
& $py -B "$base\scripts\run_holdout_v34.py" replay --work "$temp\old" --jobs 4
& $py -B "$base\scripts\run_holdout_v34.py" replay --work "$temp\high" --jobs 4 "$root\benchmarks\holdout_v341\budget\evidence.json"
& $py -B "$prompt\scripts\run_holdout_v34.py" replay --work "$temp\refs" --jobs 3 "$root\benchmarks\holdout_v341\prompt\evidence.json"
git worktree remove $base
git worktree remove $prompt
```

若本机发行版或镜像配置与默认值不同，请通过环境变量指定 `TRACECODE_WSL_DISTRO` 和 `TRACECODE_DOCKER_IMAGE`。原协议的服务摘要只用于模型运行检查。Docker 重放只需要源码、镜像和评测输入。
