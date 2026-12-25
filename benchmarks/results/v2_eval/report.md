# TraceCode v2.0 综合对照评测报告

- 生成时间：`2026-12-25T17:34:54.210589+00:00`
- 模型：`gpt-6.3-astra` ｜ 沙箱：`docker_wsl`
- 总运行数：`28` ｜ 预算消耗：`$0.000` / `$10.00` USD

## 套件：v2_stress

| Mode | Pass (Reg) | Avg Steps | Avg Tokens | Cache Hit | Compactions | Parallel Saved | Cost (¥) | Avg Time (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `v1_legacy` | 6/6 (100.0%) | 6.17 | 31062.0 | 65.5% | 0 | 0ms | ¥3.1174 | 77.59 |
| `text` | 6/6 (100.0%) | 5.17 | 27065.5 | 64.5% | 2 | 12051ms | ¥2.7613 | 67.44 |

## 套件：realworld

| Mode | Pass (Reg) | Avg Steps | Avg Tokens | Cache Hit | Compactions | Parallel Saved | Cost (¥) | Avg Time (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `miniswe` | 6/8 (75.0%) | 5.12 | 19170.4 | 57.8% | 0 | 0ms | ¥2.7674 | 96.04 |
| `text` | 8/8 (100.0%) | 5.25 | 21478.1 | 61.0% | 0 | 47369ms | ¥2.8082 | 50.43 |

