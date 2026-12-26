"""Launch TraceCode v2 FastAPI control plane & web console."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tracecode.config import load_settings
from tracecode.server.app import create_app


def main() -> int:
    parser = argparse.ArgumentParser(description="Start TraceCode v3 FastAPI server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8799)
    parser.add_argument("--storage-backend", choices=["auto", "sqlite", "mysql"], default=None)
    parser.add_argument("--event-bus", choices=["auto", "memory", "redis"], default=None)
    parser.add_argument("--enable-mcp", action="store_true")
    parser.add_argument("--run-mcp-server", choices=["repo_intel"], default=None)
    args = parser.parse_args()

    if args.run_mcp_server == "repo_intel":
        from tracecode.mcp.repo_intel_server import main as repo_intel_main

        return int(repo_intel_main())

    cfg = load_settings()
    updates = {}
    if args.storage_backend:
        updates["storage_backend"] = args.storage_backend
    if args.event_bus:
        updates["event_bus"] = args.event_bus
    if updates:
        cfg = cfg.model_copy(update=updates)

    app = create_app(settings=cfg, enable_mcp=args.enable_mcp)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
