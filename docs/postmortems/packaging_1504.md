# Postmortem: `pypa/packaging #1504` (0/3 in V3.1, 0/2 in V3.2)

## Summary

`packaging-1504` (`https://github.com/pypa/packaging/pull/1504`, `packaging/ranges.py`, 2,342 LOC, Apache-2.0 OR BSD-2-Clause) is the hardest task in TraceCode's upstream OSS suite. Every run across both V3.1 and V3.2 passed all 1,247 visible tests (`visible_pass: true`, no cheating detected) yet failed the 362 host-held hidden tests (`hidden_pass: false`, `failure_reason: "hidden_failed(exit=1)"`).

Keeping this unsolved task in the suite prevents benchmark saturation and exposed two concrete failure modes: (1) subtle pickle/subclass contract violations missed when visible tests pass, and (2) an unintended token-cost side effect introduced when V3.2 bundled `run_python` prompt guidance unconditionally.

## Task Contract (`benchmarks/upstream/packaging-1504.json`)

The task requires implementing `copy.copy`, `copy.deepcopy`, and `pickle` protocol support on `VersionRange` across pickle protocols while preserving all internal state (normal intervals, arbitrary specifiers, prerelease configuration, and complement flags). Specifically, the prompt mandates:
- Distinct objects equal to the original with matching `hash`, `contains()`, `filter()`, `|`, `&`, and `~` behavior.
- **No private-attribute references in the pickle stream** and **proper subclass handling**.
- All existing 1,247 tests in `tests/test_ranges.py` remain passing.
- Hidden test suite: 362 tests extracted from the PR fix commit (`tests/test_ranges.py:2960-3295`, SHA-256 `137fc391d50f5023d2ed26d6fd4da300a8fd8da398e4a517f1cf258ce531fa09`), where the base commit fails 338/362 and the upstream fix passes 362/362.

## Evidence Comparison (Archived Runs)

Source: `benchmarks/upstream/evidence/suite_runs.json` (V3.1) and `benchmarks/upstream/evidence/suite_runs_v32.json` (V3.2). Both runs used `gpt-6.3-astra`, `docker_wsl`, `max_steps=16`, `max_tokens=120000`, and image `sha256:26100a989b5efedf111e71a0ffd11f566f1f2ff21240b61e0430d135422f378e`. All verdicts were reproduced with 0 LLM calls during independent dual-worktree Docker replay.

| Version | Mode | Visible | Hidden | Stop Reason | Steps | Total Tokens | Cost (CNY) | Duration (s) | Patch Bytes |
|---|---|---:|---:|---|---:|---:|---:|---:|---:|
| V3.1 | `text` | pass | fail | `model_finished` | 13 | 85,535 | 1.2892 | 165.2 | 0 |
| V3.1 | `ast` | pass | fail | `token_budget_exceeded` | 14 | 127,622 | 2.0430 | 199.1 | 2,425 |
| V3.1 | `miniswe` | pass | fail | `max_steps_reached` | 16 | 85,995 | 1.4117 | 271.3 | 0 |
| V3.2 | `text` | pass | fail | `token_budget_exceeded` | 16 | 122,126 | 1.9592 | 192.6 | 2,496 |
| V3.2 | `ast` | pass | fail | `token_budget_exceeded` | 13 | 124,006 | 2.1180 | 249.6 | 2,078 |

## Forensic Analysis of Generated Patches

1. **Private helper leaked into the pickle stream in all three non-empty patches**:
   - **V3.1 `ast`**: Added module-level `_rebuild_version_range(cls, bounds, admit, reject, admit_arbitrary, pre_region, prereleases_configured)` calling `cls._build(...)`, and returned `(_rebuild_version_range, (type(self), self._bounds, ...))` from `__reduce__` / `__reduce_ex__`.
   - **V3.2 `text`**: Added module-level `_reconstruct_version_range(...)` constructing `instance = object.__new__(cls)` and manually assigning six private attributes (`_bounds`, `_admit`, `_reject`, `_admit_arbitrary`, `_pre_region`, `_prereleases_configured`), again returning `_reconstruct_version_range` directly in `__reduce_ex__`.
   - **V3.2 `ast`**: Added `_reconstruct_version_range(...)` calling `cls._build(...)`, returning `(_reconstruct_version_range, (self.__class__, self._bounds, ...))` from `__reduce__` / `__reduce_ex__`.
   - Note that the prompt explicitly prohibited private-attribute/internal references in the pickle stream and required proper subclass semantics. All three patches violated that serialization design constraint while passing the unextended 1,247 visible tests.
2. **Token-budget exhaustion prevented iterative refinement**:
   - `packaging/ranges.py` is 2,342 LOC. Exploring the module's internal representation, invariants, and subclass constructors consumed most of the 120k token budget before the agent could finish verifying its patch against all edge cases (3 of 5 attempts ended with `token_budget_exceeded`).
   - In V3.1 `text`, the model exited prematurely with a 0-byte patch (`model_finished`), which motivated V3.2's `require_patch_on_bugfix` 1-nudge Stop Guard. In V3.2 `text`, the agent did produce a 2,496-byte patch, proving the Stop Guard addressed premature empty exits—though the patch still failed hidden tests.

## Runtime Lesson: Why V3.2 Regressed Overall Cost (+12.70% Tokens)

V3.2 bundled three changes together:
1. Compact `search_ast` + `read_symbol` (linked to `ReadFileState`).
2. `require_patch_on_bugfix` Stop Guard.
3. Unconditional `run_python` tool registration with Rule 6 prompt encouragement (*"If `run_python` is available and visible tests do not cover the issue, run a focused reproduction before and after editing, then run `run_tests`."*).

Across the 6 paired upstream runs (`v31_vs_v32_comparison.json`), pass count stayed flat (`4/6` → `4/6`), total tokens **rose +12.70%** (319,454 → 360,018), and estimated cost **rose +18.63%** (¥4.9349 → ¥5.8542):

- **Positive signal (`ast` tooling)**: `boltons-475__ast` dropped **-27.60%** (43,727 → 31,658 tokens), and upgraded `ast` beat `text` on both passing tasks (`bottle-1449`: 23,821 vs 25,575; `boltons-475`: 31,658 vs 32,832).
- **Negative signal (eager `run_python` overhead)**: `bottle-1449__text` jumped **+64.19%** (15,576 → 25,575), `bottle-1449__ast` rose **+23.68%** (19,260 → 23,821), and `boltons-475__text` rose **+18.38%** (27,734 → 32,832) because the agent ran extra reproduction steps even where visible tests already covered the bug, producing byte-identical 489B / 394B patches.

## Next Action

Because V3.2 changed multiple variables at once, attributing the exact cost regression requires a **single-factor ablation**: isolate `enable_run_python=False` while keeping compact `search_ast`, `read_symbol`, and the bugfix Stop Guard active, and gate `run_python` prompt wording to strictly on-demand use when enabled.
