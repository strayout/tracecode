from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field


def _resolve_project_root() -> Path:
    env_home = os.getenv("TRACECODE_HOME", "").strip()
    if env_home:
        return Path(env_home).resolve()
    if getattr(sys, "frozen", False):
        cwd = Path.cwd().resolve()
        if (cwd / "benchmarks").is_dir():
            return cwd
        exe_dir = Path(sys.executable).resolve().parent
        for cand in (exe_dir, *list(exe_dir.parents)[:4]):
            if (cand / "benchmarks").is_dir():
                return cand
        return cwd
    return Path(__file__).resolve().parent.parent


PROJECT_ROOT = _resolve_project_root()
DEFAULT_MAX_STEPS = 14
DEFAULT_MAX_TOKENS = 96_000


class Settings(BaseModel):
    openai_base_url: str = Field(default="")
    openai_api_key: str = Field(default="")
    model: str = Field(default="gpt-6.3-astra")
    api_mode: Literal["auto", "chat", "responses"] = Field(default="auto")
    max_steps: int = Field(default=DEFAULT_MAX_STEPS, ge=1, le=50)
    max_tokens: int = Field(default=DEFAULT_MAX_TOKENS, ge=1000)
    context_char_budget: int = Field(default=32000, ge=4000)
    sandbox_backend: Literal["docker_wsl", "docker_local", "local_temp"] = Field(default="docker_wsl")
    wsl_distro: str = Field(default="Ubuntu-E")
    docker_image: str = Field(default="tracecode-sandbox:py311")
    docker_reuse_container: bool = Field(default=False)
    cmd_timeout_sec: int = Field(default=20, ge=1, le=300)
    db_path: Path = Field(default_factory=lambda: PROJECT_ROOT / "data" / "tracecode.db")
    runs_dir: Path = Field(default_factory=lambda: PROJECT_ROOT / "data" / "runs")
    artifacts_dir: Path = Field(default_factory=lambda: PROJECT_ROOT / "data" / "artifacts")
    transcripts_dir: Path = Field(default_factory=lambda: PROJECT_ROOT / "data" / "transcripts")
    storage_backend: Literal["auto", "sqlite", "mysql"] = Field(default="auto")
    mysql_url: str = Field(default="")
    event_bus: Literal["auto", "memory", "redis"] = Field(default="auto")
    redis_url: str = Field(default="")
    max_concurrent_runs: int = Field(default=4, ge=1, le=32)
    usd_to_cny: float = Field(default=7.2)
    input_cost_per_1m_usd: float = Field(default=2.0)
    output_cost_per_1m_usd: float = Field(default=8.0)


def load_settings(env_file: Path | str | None = None) -> Settings:
    path = Path(env_file) if env_file is not None else PROJECT_ROOT / ".env"
    if path.exists():
        load_dotenv(dotenv_path=path, override=False)

    api_mode_raw = os.getenv("TRACECODE_API_MODE", "auto").strip().lower()
    if api_mode_raw not in {"auto", "chat", "responses"}:
        api_mode_raw = "auto"

    sandbox_raw = os.getenv("TRACECODE_SANDBOX_BACKEND", "docker_wsl").strip().lower()
    if sandbox_raw not in {"docker_wsl", "docker_local", "local_temp"}:
        sandbox_raw = "docker_wsl"

    storage_raw = os.getenv("TRACECODE_STORAGE_BACKEND", "auto").strip().lower()
    if storage_raw not in {"auto", "sqlite", "mysql"}:
        storage_raw = "auto"

    bus_raw = os.getenv("TRACECODE_EVENT_BUS", "auto").strip().lower()
    if bus_raw not in {"auto", "memory", "redis"}:
        bus_raw = "auto"

    db_env = os.getenv("TRACECODE_DB_PATH", "").strip()
    runs_env = os.getenv("TRACECODE_RUNS_DIR", "").strip()
    art_env = os.getenv("TRACECODE_ARTIFACTS_DIR", "").strip()
    tr_env = os.getenv("TRACECODE_TRANSCRIPTS_DIR", "").strip()

    docker_reuse_raw = os.getenv("TRACECODE_DOCKER_REUSE_CONTAINER", "").strip().lower()
    docker_reuse = docker_reuse_raw in {"1", "true", "yes"}

    return Settings(
        openai_base_url=os.getenv("OPENAI_BASE_URL", "").strip(),
        openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        model=os.getenv("TRACECODE_MODEL", "gpt-6.3-astra").strip() or "gpt-6.3-astra",
        api_mode=api_mode_raw,  # type: ignore[arg-type]
        max_steps=int(os.getenv("TRACECODE_MAX_STEPS", str(DEFAULT_MAX_STEPS))),
        max_tokens=int(os.getenv("TRACECODE_MAX_TOKENS", str(DEFAULT_MAX_TOKENS))),
        context_char_budget=int(os.getenv("TRACECODE_CONTEXT_CHAR_BUDGET", "32000")),
        sandbox_backend=sandbox_raw,  # type: ignore[arg-type]
        wsl_distro=os.getenv("TRACECODE_WSL_DISTRO", "Ubuntu-E").strip() or "Ubuntu-E",
        docker_image=os.getenv("TRACECODE_DOCKER_IMAGE", "tracecode-sandbox:py311").strip()
        or "tracecode-sandbox:py311",
        docker_reuse_container=docker_reuse,
        cmd_timeout_sec=int(os.getenv("TRACECODE_CMD_TIMEOUT", "20")),
        db_path=Path(db_env) if db_env else PROJECT_ROOT / "data" / "tracecode.db",
        runs_dir=Path(runs_env) if runs_env else PROJECT_ROOT / "data" / "runs",
        artifacts_dir=Path(art_env) if art_env else PROJECT_ROOT / "data" / "artifacts",
        transcripts_dir=Path(tr_env) if tr_env else PROJECT_ROOT / "data" / "transcripts",
        storage_backend=storage_raw,  # type: ignore[arg-type]
        mysql_url=os.getenv("TRACECODE_MYSQL_URL", "").strip(),
        event_bus=bus_raw,  # type: ignore[arg-type]
        redis_url=os.getenv("TRACECODE_REDIS_URL", "").strip(),
        max_concurrent_runs=int(os.getenv("TRACECODE_MAX_CONCURRENT_RUNS", "4")),
        usd_to_cny=float(os.getenv("TRACECODE_USD_TO_CNY", "7.2")),
        input_cost_per_1m_usd=float(os.getenv("TRACECODE_INPUT_COST_PER_1M_USD", "2.0")),
        output_cost_per_1m_usd=float(os.getenv("TRACECODE_OUTPUT_COST_PER_1M_USD", "8.0")),
    )
