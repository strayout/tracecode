# TraceCode v3.0 Evaluation Report

- Generated At: `2026-12-26T01:02:20.902604+00:00`
- Evaluator Version: `v3.0`
- Model: `gpt-6.3-astra` | Sandbox: `docker_wsl` (`tracecode-sandbox:py311`)
- Matrix Completeness: `84/84` runs (missing=`0`, env_fail=`0`, cache_hits=`36`, live=`48`)
- Session Live Spend (BudgetGuard): `$2.5972` / `$10.50` USD
- Matrix Total Cost (All Runs incl. Cached): `¥48.4025` (`~$6.7226` USD)

## Suite: `realworld_multitrial` (8 tasks x 3 trial(s) = 48 expected runs)

| Mode | Pass@1 (mean ± std) | Pass@k | Solved/Exp | Cost/Solved (¥) | Avg Steps | Avg Tokens | Cache Hit | Compactions | Cache Breaks | Par Saved | Edit Fail/Rec | Goal Judge | Matrix Cost (¥) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `miniswe` | 83.3% ± 11.8% | 100.0% (pass@3) | 20/24 | ¥0.4996 | 5.92 | 23908.3 | 59.4% | 0 | 0 | 0ms | 0/0 | 0 | ¥9.9923 |
| `text` | 100.0% ± 0.0% | 100.0% (pass@3) | 24/24 | ¥0.3628 | 5.21 | 22134.7 | 59.6% | 1 | 0 | 182139ms | 0/0 | 0 | ¥8.7073 |

### Failure Categories Breakdown

| Mode | passed | premature_stop | no_patch | incorrect_patch | budget_fail | edit_fail | env_fail | tool_fail | cheat_fail | missing |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `miniswe` | 20 | 0 | 3 | 1 | 0 | 0 | 0 | 0 | 0 | 0 |
| `text` | 24 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## Suite: `longhorizon` (6 tasks x 1 trial(s) = 18 expected runs)

| Mode | Pass@1 (mean ± std) | Pass@k | Solved/Exp | Cost/Solved (¥) | Avg Steps | Avg Tokens | Cache Hit | Compactions | Cache Breaks | Par Saved | Edit Fail/Rec | Goal Judge | Matrix Cost (¥) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `text` | 100.0% ± 0.0% | 100.0% (pass@1) | 6/6 | ¥0.8600 | 7.50 | 51726.3 | 58.4% | 21 | 2 | 56389ms | 0/0 | 0 | ¥5.1601 |
| `explore` | 83.3% ± 0.0% | 83.3% (pass@1) | 5/6 | ¥1.4629 | 9.00 | 72970.8 | 56.4% | 33 | 4 | 53632ms | 0/0 | 0 | ¥7.3143 |
| `auto` | 83.3% ± 0.0% | 83.3% (pass@1) | 5/6 | ¥1.1927 | 7.17 | 58754.0 | 50.7% | 28 | 4 | 43665ms | 0/0 | 0 | ¥5.9633 |

### Failure Categories Breakdown

| Mode | passed | premature_stop | no_patch | incorrect_patch | budget_fail | edit_fail | env_fail | tool_fail | cheat_fail | missing |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `text` | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `explore` | 5 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 |
| `auto` | 5 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 |

## Suite: `recovery` (6 tasks x 1 trial(s) = 18 expected runs)

| Mode | Pass@1 (mean ± std) | Pass@k | Solved/Exp | Cost/Solved (¥) | Avg Steps | Avg Tokens | Cache Hit | Compactions | Cache Breaks | Par Saved | Edit Fail/Rec | Goal Judge | Matrix Cost (¥) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `text` | 100.0% ± 0.0% | 100.0% (pass@1) | 6/6 | ¥0.4371 | 5.00 | 25610.5 | 64.4% | 1 | 0 | 18041ms | 0/0 | 0 | ¥2.6226 |
| `goal` | 100.0% ± 0.0% | 100.0% (pass@1) | 6/6 | ¥0.9755 | 8.50 | 59098.8 | 65.2% | 11 | 2 | 16205ms | 0/0 | 8 | ¥5.8531 |
| `auto` | 100.0% ± 0.0% | 100.0% (pass@1) | 6/6 | ¥0.4649 | 5.17 | 27385.0 | 64.6% | 1 | 0 | 10167ms | 0/0 | 0 | ¥2.7895 |

### Failure Categories Breakdown

| Mode | passed | premature_stop | no_patch | incorrect_patch | budget_fail | edit_fail | env_fail | tool_fail | cheat_fail | missing |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `text` | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `goal` | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `auto` | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

