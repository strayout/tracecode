"""Verify zero secret leakage across exported deliverables and single-file web bundle."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEXT_EXTS = {".md", ".py", ".ts", ".tsx", ".js", ".json", ".csv", ".html", ".css", ".yml", ".yaml", ".toml", ".bat", ".sh", ".ps1", ".txt", ".rs"}


def collect_secrets() -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    env_file = ROOT / ".env"
    if not env_file.is_file():
        return found
    for raw in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k in {"OPENAI_API_KEY", "OPENAI_BASE_URL"} and len(v) >= 8:
            found.append((k, v))
    return found


def scan_dir(target: Path, secrets: list[tuple[str, str]]) -> list[str]:
    hits: list[str] = []
    if not target.exists():
        return hits
    files = [target] if target.is_file() else [p for p in target.rglob("*") if p.is_file()]
    for p in files:
        if p.name == ".env" or p.name.startswith(".env.") and p.name != ".env.example":
            hits.append(f"FORBIDDEN_ENV_FILE: {p}")
            continue
        if p.suffix.lower() not in TEXT_EXTS:
            continue
        if p.stat().st_size > 20 * 1024 * 1024:
            continue
        try:
            content = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for key, val in secrets:
            if val in content:
                hits.append(f"SECRET_LEAK({key}): {p}")
    return hits


def main() -> int:
    secrets = collect_secrets()
    targets = [
        ROOT / "web" / "dist" / "index.html",
        ROOT / "workbench-web" / "dist" / "index.html",
        ROOT / "docs",
        ROOT / "benchmarks" / "results" / "v3_eval",
        ROOT / "benchmarks" / "upstream" / "evidence",
        ROOT / "benchmarks" / "holdout",
        ROOT / "benchmarks" / "holdout_v34",
        ROOT / "benchmarks" / "holdout_v341",
        ROOT / "benchmarks" / "grace_v342",
        ROOT / "期末作业交付",
    ]
    all_hits: list[str] = []
    for t in targets:
        all_hits.extend(scan_dir(t, secrets))
    if all_hits:
        print("ZERO_SECRET_AUDIT_FAILED:")
        for h in all_hits:
            print("  -", h)
        return 1
    print(f"ZERO_SECRET_AUDIT_PASSED (checked {len(secrets)} secret values across {len(targets)} targets including holdout)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
