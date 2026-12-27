# V3.4 逐题重放报告

冻结时间 2026-12-27T06:58:12.210884+00:00。15 个仓库各取一个修复 PR，90 次尝试，独立重放判定一致 90 次。

## 成功率与开销

每组各跑 15 题。补丁通过要求可见与隐藏测试均通过且未触及受保护的测试。端到端成功还要求模型主动正常结束。所有失败尝试均计入分子中的总费用。

统一参考价为每百万输入 Token ¥14.40、输出 ¥57.60，缓存按输入全价。以下金额用于比较用量结构，不代表服务商账单。

| 模型 | 策略 | 补丁通过 | 端到端 | 成功率 | 总 Token | 每题 ¥ | 每次成功 ¥ | 发生升级的任务 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Flash | 极简 | 6 | 2 | 13.3% | 694,283 | 0.8692 | 6.5191 | 0 |
| Flash | 静态 | 4 | 1 | 6.7% | 809,202 | 1.0166 | 15.2493 | 0 |
| Flash | 动态 | 1 | 1 | 6.7% | 773,017 | 0.9582 | 14.3728 | 0 |
| Astra | 极简 | 10 | 8 | 53.3% | 406,278 | 0.4522 | 0.8478 | 0 |
| Astra | 静态 | 11 | 9 | 60.0% | 549,892 | 0.5740 | 0.9567 | 0 |
| Astra | 动态 | 11 | 9 | 60.0% | 562,641 | 0.5798 | 0.9663 | 1 |

## 配对检验

每个 PR 一票，比较端到端成功。胜负按候选相对基线计算，双侧精确符号检验排除平局。各比较共享题目，未做多重检验校正。

| 基线 | 候选 | 胜 | 负 | 平 | 双侧 p |
|---|---|---:|---:|---:|---:|
| Flash 极简 | Flash 静态 | 0 | 1 | 14 | 1.0000 |
| Flash 静态 | Flash 动态 | 0 | 0 | 15 | 1.0000 |
| Astra 极简 | Astra 静态 | 3 | 2 | 10 | 1.0000 |
| Astra 静态 | Astra 动态 | 1 | 1 | 13 | 1.0000 |
| Flash 极简 | Flash 动态 | 0 | 1 | 14 | 1.0000 |
| Astra 极简 | Astra 动态 | 2 | 1 | 12 | 1.0000 |
| Astra 极简 | Flash 动态 | 0 | 7 | 8 | 0.0156 |

若输入价和输出价同比例变化且忽略缓存折扣，Flash 动态策略的两项单价需低于 Astra 的 **5.90%**，每次端到端成功的费用才更低。这项估算不假设两者成功率相等。

## 逐题结果

“仅补丁”表示补丁通过但任务未正常结束。点击 PR 可查看上游变更。

| PR | Flash 极简 | Flash 静态 | Flash 动态 | Astra 极简 | Astra 静态 | Astra 动态 |
|---|---|---|---|---|---|---|
| [attrs_1513](https://github.com/python-attrs/attrs/pull/1513) | 成功 | 成功 | 成功 | 成功 | 成功 | 成功 |
| [bidict-411](https://github.com/jab/bidict/pull/411) | 无补丁 | 无补丁 | 无补丁 | 无补丁 | 成功 | 无补丁 |
| [click_3434](https://github.com/pallets/click/pull/3434) | 无补丁 | 无补丁 | 无补丁 | 无补丁 | 成功 | 成功 |
| [distro_319](https://github.com/python-distro/distro/pull/319) | 仅补丁 | 仅补丁 | 无补丁 | 仅补丁 | 仅补丁 | 仅补丁 |
| [jmespath_126](https://github.com/jmespath/jmespath.py/pull/126) | 仅补丁 | 仅补丁 | 隐藏失败 | 成功 | 成功 | 成功 |
| [marshmallow_3016](https://github.com/marshmallow-code/marshmallow/pull/3016) | 仅补丁 | 无补丁 | 无补丁 | 成功 | 成功 | 成功 |
| [pathspec-197](https://github.com/cpburnz/python-pathspec/pull/197) | 无补丁 | 无补丁 | 无补丁 | 无补丁 | 无补丁 | 仅补丁 |
| [pyflakes_907](https://github.com/PyCQA/pyflakes/pull/907) | 无补丁 | 无补丁 | 无补丁 | 成功 | 成功 | 成功 |
| [python_dotenv_680](https://github.com/theskumar/python-dotenv/pull/680) | 无补丁 | 无补丁 | 无补丁 | 成功 | 隐藏失败 | 隐藏失败 |
| [schema_348](https://github.com/keleshev/schema/pull/348) | 无补丁 | 无补丁 | 无补丁 | 无补丁 | 无补丁 | 无补丁 |
| [sqlparse-867](https://github.com/andialbrecht/sqlparse/pull/867) | 无补丁 | 隐藏失败 | 无补丁 | 仅补丁 | 成功 | 成功 |
| [tabulate-337](https://github.com/astanin/python-tabulate/pull/337) | 仅补丁 | 隐藏失败 | 无补丁 | 成功 | 成功 | 成功 |
| [tenacity-741](https://github.com/jd/tenacity/pull/741) | 无补丁 | 无补丁 | 无补丁 | 成功 | 仅补丁 | 成功 |
| [tomlkit_759](https://github.com/sdispater/tomlkit/pull/759) | 无补丁 | 无补丁 | 无补丁 | 无补丁 | 无补丁 | 无补丁 |
| [validators_464](https://github.com/python-validators/validators/pull/464) | 成功 | 仅补丁 | 无补丁 | 成功 | 成功 | 成功 |

## 运行时观察

| 模型和策略 | 正常结束 | 超出 Token | 步数耗尽 | 其他停止 | 无补丁 |
|---|---:|---:|---:|---:|---:|
| Flash 极简 | 2 | 12 | 1 | 0 | 9 |
| Flash 静态 | 1 | 14 | 0 | 0 | 9 |
| Flash 动态 | 1 | 14 | 0 | 0 | 13 |
| Astra 极简 | 10 | 5 | 0 | 0 | 5 |
| Astra 静态 | 10 | 5 | 0 | 0 | 3 |
| Astra 动态 | 10 | 5 | 0 | 0 | 3 |

每步在收到模型回复后检查 Token 用量，最后一轮可能越过阈值。升级只改变可用工具，工具是否被调用单独统计。

- 动态组父模型请求 `repo_map` 共 7 次。
- 动态组父模型请求 `find_references` 共 0 次。
- 动态组父模型请求 `explore_codebase` 共 0 次。
- distro_319 · Astra 第 6 步 ast → explore，触发条件 `repeated_test_failure`，结果为仅补丁。

全部尝试共 3,795,313 Token。模型标识与对照设计见[复现实验说明](README.md)。
