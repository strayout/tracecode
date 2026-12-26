# TraceCode v3.0 Evaluation Report

- Generated At: `2026-12-26T03:37:49.681254+00:00`
- Evaluator Version: `v3.0`
- Model: `gpt-6.3-astra` | Sandbox: `docker_wsl` (`tracecode-sandbox:py311`)
- Matrix Completeness: `6/6` runs (missing=`0`, env_fail=`0`, cache_hits=`0`, live=`6`)
- Session Live Spend (BudgetGuard): `$0.6608` / `$1.50` USD
- Matrix Total Cost (All Runs incl. Cached): `¥4.7575` (`~$0.6608` USD)

## Suite: `longhorizon` (6 tasks x 1 trial(s) = 6 expected runs)

| Mode | Pass@1 (mean ± std) | Pass@k | Solved/Exp | Cost/Solved (¥) | Avg Steps | Avg Tokens | Cache Hit | Compactions | Cache Breaks | Par Saved | Edit Fail/Rec | Goal Judge | Matrix Cost (¥) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `auto` | 100.0% ± 0.0% | 100.0% (pass@1) | 6/6 | ¥0.7929 | 6.83 | 47624.3 | 55.8% | 16 | 3 | 32046ms | 0/0 | 0 | ¥4.7575 |

### Failure Categories Breakdown

| Mode | passed | premature_stop | no_patch | incorrect_patch | budget_fail | edit_fail | env_fail | tool_fail | cheat_fail | missing |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `auto` | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

