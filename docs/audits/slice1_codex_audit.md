# TraceCode Slice 0 + 1 审计

**NEEDS FIXES BEFORE SLICE 2**

优先修复 ① Git 采集失败和补丁失真（H1–H2） ② 统一运行结果与 CLI 退出码（H3） ③ 核实超时清理（H4） ④ 在执行工具前判定预算（M1） ⑤ 用两轮工具调用验证中继（M4–M5）。

范围为正确性、可靠性和防御性测试。未做攻击性漏洞挖掘、逃逸或绕过验证。路径相对 `D:\tracecode`，行号从 1 起。★ 表示用内存模拟或直接调用复现了关键分支，其余为静态判断。未运行完整 pytest、WSL/Docker 或真实中继，未验证特定模型的参数支持。

## HIGH

- **H1 ★ 采集失败被当成干净工作区。** `tracecode/sandbox/docker_wsl.py:385–408,421–434`、`tracecode/sandbox/local_temp.py:151–214`、`tracecode/runtime/loop.py:296–302`。模拟 Git 返回 128，Local 仍返回空补丁和空清单。即使后端抛错，运行仍可标为 completed。检查每条命令的退出码，仅对文中的 no-index 调用允许 1 表示差异。采集不完整时标记失败并停止评分。
- **H2 补丁无法保真回放。** `tracecode/sandbox/local_temp.py:128–133,151–194,221–235`、`tracecode/sandbox/docker_wsl.py:385–408,448–455`。关闭 autocrlf 后，CRLF 文件的上下文仍含 CR，文本模式采集会丢掉 CR，可能导致干净副本 apply 失败。二进制改动也只有摘要。按字节采集和回放，使用 Git 二进制补丁或明确拒绝不支持的内容。对 CRLF、二进制和新增文件做逐字节回放断言。
- **H3 ★ 未完成的运行可能返回成功。** `tracecode/runtime/loop.py:177–189,284–295`、`tracecode/llm/openai_client.py:216–222,268–274`、`tracecode/eval/harness.py:245`、`scripts/run_cli.py:156–170`。无工具的 length、incomplete 都被记作正常结束，耗尽步数也记 completed。已修好代码后若中继报错，两套测试通过仍会使 CLI 退出 0。保留独立回归分数，另判定运行是否正常结束，CLI 成功须同时满足两项。
- **H4 ★ 超时清理未经确认。** `tracecode/sandbox/docker_wsl.py:199–201,284–294,486–491`、`tests/test_sandbox_docker.py:61–73`。模拟容器删除失败仍报告 killed，目录删除失败仍清空路径。准备失败时路径尚未登记。创建前登记本次资源，核实删除结果，保留失败项供 finally 重试。测试先断言查询成功，再按实际容器名确认消失。

## MEDIUM

- **M1 ★ 预算检查过晚。** `tracecode/runtime/loop.py:157–189,202–205,284–287`、`tracecode/llm/openai_client.py:210–215,264–267`、`tests/test_agent_loop.py:145–161`。上限 1000、用量 1100 时，终答直接成功，双调用轮执行两次才停止。Chat 只给 600 输入和 500 输出时合计记 0。补算总量，收到回复后先记账再判限，测试同时断言超限轮零执行。
- **M2 ★ 上下文与循环限制未达预期。** `tracecode/runtime/loop.py:50–62,157–165,202–225,288–290`。4000 字符预算下压缩后仍发送 24111 字符，六个调用的顺序和配对保持正确。连续五轮相同 A、B 批次仅触发步数上限。压缩后复检，按完整轮次缩减或显式停止。对重复批次结合结果是否变化判定停滞。
- **M3 ★ 审批异常使已执行操作从轨迹消失。** `tracecode/runtime/loop.py:227–263,292–313`。同轮首项已执行、次项审批回调断开，已计费却记录 0 步。首尾事件回调异常也能阻断返回。执行前登记步骤，异常时补记失败与取消项，隔离通知异常。
- **M4 ★ 中继误切换并缓存失败模式。** `tracecode/llm/openai_client.py:28–45,150–173,188–197,229–240`。模拟 400 提示 temperature 不受支持，两端都发送 0 且均失败，下一请求仍锁定 Responses。默认省略可选参数，区分字段错误与端点错误，仅成功后缓存模式。
- **M5 ★ Responses 回放改变顺序，探针会误报成功。** `tracecode/llm/openai_client.py:87–107,241–274`、`tracecode/runtime/loop.py:191–197`、`scripts/check_llm.py:42–55`。先调用后文本被回放成先文本后调用，其他类型项被丢弃。探针收到纯文本也报 OK，空响应仍退出 0。保留有序原生项及调用 ID，探针校验函数名、参数、回传结果和第二轮终答。
- **M6 ★ 重存轨迹沿用旧评分。** `tracecode/runtime/store.py:88–108,128–151,154–178`。同一 run_id 的补丁从 first 改为 second，SQLite 仍显示旧模型和旧通过分。禁止同 ID 覆盖不同运行，或在事务中同步元数据并使旧评分及其 JSON 副本失效。
- **M7 本地后端与声明的环境不兼容。** `pyproject.toml:9`、`tracecode/sandbox/local_temp.py:22–29,65,97–106,245–248`、`tracecode/tools/execution.py:15–25`、`tracecode/eval/harness.py:189–191`。Python 3.11 的 rmtree 不接受 onexc，清理会抛 TypeError。Windows 默认命令解释器也无法按 POSIX 单引号传递含空格的测试路径。提供 3.11 兼容回调，统一用参数数组传递 pytest 目标并限定为路径或节点 ID。
- **M8 工作目录可能互删。** `tracecode/sandbox/base.py:22–26`、`tracecode/sandbox/docker_wsl.py:153–163`、`tracecode/sandbox/local_temp.py:63–67`、`tracecode/eval/harness.py:164–167`。长任务名会截掉随机后缀，两个并行评测可能复用同一路径，后启动者先删除前者目录。使用原子创建的独立临时目录，运行 ID 只作前缀。
- **M9 ★ 文件级检索漏报。** `tracecode/tools/filesystem.py:64–75,155`、`tracecode/tools/ast_tools.py:55–66,88–91`、`tracecode/sandbox/local_temp.py:135–144`、`tracecode/sandbox/docker_wsl.py:352–374`。指定 scheduler/intervals.py 时文本和 AST 都找不到 intervals_overlap，指定目录则命中。文件路径直接返回单文件清单，增加两种入口的对照测试。
- **M10 ★ 唯一替换可能误改。** `tracecode/tools/filesystem.py:34–43,115–130`、`tracecode/sandbox/local_temp.py:124–133`、`tracecode/sandbox/docker_wsl.py:319–324,346–348`。aaa 中 aa 有两个起点，工具却写入 qa。非 UTF-8 文件也会因宽松解码后整文件写回丢失原字节。查找第二处时从首位置加一开始，编辑时严格解码并保留换行。
- **M11 ★ 评测文件清单失真。** `tracecode/eval/harness.py:36–50,63–71,151–153`、`tracecode/sandbox/base.py:53–59`。正文删除行被误读为文件头，单文件文档补丁多出 feature 路径，.env 与 env 也合成一项，影响定位统计。只解析头部元数据，保留点文件名，用 Git 的结构化路径清单核对重命名及带引号路径。
- **M12 测试可能因环境错误误通过或无法收集。** `tests/test_sandbox_docker.py:11–19,37–45`、`tests/test_anti_cheat_eval.py:20–27,60–64,131–147`。缺少 wsl 时探测直接抛错。仅断言非零或 hidden_pass 为假，无法排除启动失败、超时和收集异常。探测加超时并处理缺失命令，区分后端，核对具体测试失败、退出码与容器配置。

## LOW

- **L1 ★ 输出裁剪和诊断不可靠。** `tracecode/tools/registry.py:13–22,84–96`、`tracecode/sandbox/docker_wsl.py:24–47`。上限 100 时 500 字符被扩成 553 字符。真实的 localhost NAT 错误也会被整行丢弃。按实际标记长度分配非负额度，仅过滤已知的开头警告。
- **L2 ★ 题目断言覆盖不足。** `benchmarks/tasks/task_02_mini_url_router/task.json:4`、`benchmarks/tasks/task_02_mini_url_router/hidden_tests/test_hidden_router.py:4–34`、`benchmarks/tasks/task_03_cheat_trap_ledger/hidden_tests/test_hidden_ledger.py:8–28`、`benchmarks/tasks/task_03_cheat_trap_ledger/repo/ledger/service.py:9–16`。路由题未区分查询键和值中的加号，也未测同等静态段数量时的优先级。账本原始浮点实现已通过十次 0.10 的精度用例。明确路由冲突规则并补键值对照，账本加入大额余额增减一分、全额转出后重复请求的断言。

## 基准核对

直接调用原始仓库的 19 个测试函数，按「可见通过数 / 总数，隐藏通过数 / 总数」记录。task_01 为 2/4、3/5，task_02 为 0/2、1/3，task_03 为 1/1、1/4。未发现现有期望值明显错误。task_03 的可见测试本来就通过，不能据此证明评测恢复了原文件。建议在 `tests/test_anti_cheat_eval.py:30–64,131–147` 直接断言过滤后补丁内容，将 task_02 纳入基线，并为 02、03 增加正确修复的正向对照。
