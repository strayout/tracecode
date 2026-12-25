# TraceCode

**Observable, controllable lightweight Coding Agent runtime with hardened Docker sandbox & anti-cheat evaluation.**

Current milestone: **Slice 0 + Slice 1** (Core pure-Python Agent Loop, WSL2 Docker isolation, tool registry with `replace_in_file` and toggleable AST search, two-stage anti-cheat evaluator, SQLite + JSON trace persistence).

## Architecture

```text
CLI / (Slice 3: FastAPI + SSE + React Console)
        │
        ▼
AgentRuntime (tracecode/runtime/loop.py)
  • Pure-Python autonomous tool loop (no LangChain/LangGraph)
  • Context compaction, repeat-call circuit breaker, step/token budgets, HITL hook
        │
        ▼
ToolRegistry (tracecode/tools/)
  • list_files · search_text · read_file · replace_in_file (exact unique edit)
  • search_ast (toggleable for text vs AST ablation) · run_tests · get_diff
        │
        ▼
WSL2DockerSandbox (tracecode/sandbox/docker_wsl.py)
  • Disposable ext4 copy under /var/lib/tracecode_ws/<run_id> (host repo never mounted)
  • --network=none --memory 512m --cpus 1 --pids-limit 64 --read-only
  • --tmpfs /tmp:rw,nosuid,nodev,size=64m --security-opt=no-new-privileges
  • --cap-drop=ALL --user 1000:1000 + hard timeout container force-kill
        │
        ▼
AntiCheatEvaluator (tracecode/eval/harness.py)
  • Stage A: audit unified git diff & strip any edits to test/config files
  • Stage B: fresh clean container from pristine repo -> apply source-only diff
             -> run visible tests -> inject host-owned hidden tests -> report
```

## Quickstart

```powershell
# 1. Run test suite (includes real WSL2 Docker isolation & anti-cheat tests)
D:\tracecode\.venv\Scripts\python.exe -m pytest -v

# 2. Run offline mock demo in real WSL2 Docker sandbox
D:\tracecode\.venv\Scripts\python.exe scripts\run_cli.py --mock --backend docker_wsl

# 3. Real OpenAI-compatible relay check (after copying .env.example -> .env)
Copy-Item .env.example .env
# Edit .env with OPENAI_BASE_URL and OPENAI_API_KEY (never commit .env!)
D:\tracecode\.venv\Scripts\python.exe scripts\check_llm.py
```

## Honest Scope (Slice 0 + Slice 1)

- Implemented and verified offline + inside real WSL2 Docker (`tracecode-sandbox:py311`):
  - Autonomous tool loop, guardrails, HITL approval callback, SQLite + JSON trace store
  - Non-root read-only offline Docker sandbox with resource caps and timeout force-kill
  - Two-stage anti-cheat evaluator rejecting/stripping test & config tampering
  - 3 pure-Python benchmark tasks (`task_01_interval_scheduler`, `task_02_mini_url_router`, `task_03_cheat_trap_ledger`)
- Not yet implemented (planned for Slices 2–4):
  - Real `gpt-6.3-astra` relay runs & 12–15 task text-vs-AST ablation study
  - FastAPI SSE backend + React/TS console & static replay site
  - MySQL/Redis upgrade & MCP tool protocol
