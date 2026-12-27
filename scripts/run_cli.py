"""Unified CLI runner wrapper delegating to `tracecode.cli:main`."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tracecode.cli import _build_mock_interval_client, main

__all__ = ["_build_mock_interval_client", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
