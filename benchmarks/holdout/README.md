# 三个留出仓库的补丁复验

问题是换一批仓库后，按符号读取代码的 ast 模式能否用更低的总成本获得同样多的通过结果。仓库未参与此前路由调参，无法排除模型预训练见过公开补丁。每题每种模式只运行一次。使用锁定提交中的相关源码和测试，未执行完整仓库测试，也不属于官方 SWE-bench 分数。

| 上游任务 | 主要检查 |
|---|---|
| [humanize #329](https://github.com/python-humanize/humanize/pull/329) | 文件大小四舍五入后的单位进位 |
| [more-itertools #1276](https://github.com/more-itertools/more-itertools/pull/1276) | 浮点与时间序列反向迭代的边界 |
| [parse #223](https://github.com/r1chardj0n3s/parse/pull/223) | 秒的小数部分精度 |

[协议](protocol.json) 固定源码、隐藏测试、运行时代码摘要、镜像 ID 和预算。模型为 gpt-6.3-astra，每次上限 12 步、65,000 Token，上下文预算 32,000 字符。按每百万输入和输出 Token 分别 ¥14.4 和 ¥57.6 估算，含失败尝试，未扣缓存折扣。三路并发下的耗时受资源争用影响。

## 离线复算

在仓库根目录的 PowerShell 运行。仅读取[归档](evidence.json)，不启动容器或模型。

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -B scripts/score_holdout.py benchmarks/holdout/evidence.json --format markdown --gate
```

两种模式均正常结束并通过 3/3。text 使用 125,718 Token，估价 ¥1.951733。ast 使用 132,887 Token，估价 ¥2.131344。费用双侧符号检验 p = 0.25，样本不足以判断总体优劣。退出码 0 表示没有从 text 成功变为 ast 失败的任务，1 表示发现此类退化，2 表示证据无效。

## 不调用模型，重新执行测试

需要可访问 GitHub，已配置 WSL2 Docker 并保留协议指定的本地镜像。镜像 ID 是 Docker image ID，缺失时脚本会拒绝复验。重新构建同名镜像可能产生不同 ID。

```powershell
$d = Join-Path $env:TEMP ("tc-" + [guid]::NewGuid())
& $py -B scripts/run_holdout.py stage --work $d
& $py -B scripts/run_holdout.py replay --work $d --jobs 3
& $py -B scripts/probe_humanize.py
```

前两步应产生 6 条 REPLAY MATCH。最后一步独立下载 humanize，在四个隔离环境中比较原版、上游修复和两份模型补丁。[事后检查](compatibility.json) 中，带前后缀的格式使 text 和上游版本在 5 例中各触发 3 次 ValueError，ast 未抛异常。这批检查是在阅读补丁后新增的，未改动冻结分数。下一次实验应预先纳入这些用例。

## 重新运行模型会计费

先配置模型和费用参数。另建工作目录，保留原归档。当前代码和镜像重新冻结后属于新实验。不要把私有轨迹和模型配置提交到仓库。

```powershell
$new = Join-Path $env:TEMP ("tc-live-" + [guid]::NewGuid())
& $py -B scripts/run_holdout.py stage --work $new
& $py -B scripts/run_holdout.py freeze --work $new
& $py -B scripts/run_holdout.py run --work $new --jobs 3
& $py -B scripts/score_holdout.py "$new\evidence.json" --format markdown --gate
```
