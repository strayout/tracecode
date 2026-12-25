"""Configuration file and environment variable loaders."""

from __future__ import annotations

import configparser
import json
from pathlib import Path
from typing import Any, Mapping

from .errors import ConfigError


def load_config_file(path: str | Path, section: str = "app") -> dict[str, Any]:
    """Load option values from a JSON or INI config file."""
    file_path = Path(path)
    if not file_path.exists():
        raise ConfigError(f"Config file not found: {file_path}")
    suffix = file_path.suffix.lower()
    raw_text = file_path.read_text(encoding="utf-8")

    if suffix == ".json":
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"Invalid JSON config {file_path}: {exc}") from exc
        if not isinstance(data, dict):
            raise ConfigError(f"JSON config root must be an object: {file_path}")
        return {k.replace("-", "_"): v for k, v in data.items()}

    if suffix in (".ini", ".cfg"):
        parser = configparser.ConfigParser()
        parser.read_string(raw_text)
        if not parser.has_section(section):
            return {}
        return {k.replace("-", "_"): v for k, v in parser.items(section)}

    raise ConfigError(f"Unsupported config format: {file_path.suffix!r}")


def load_env_values(
    environ: Mapping[str, str],
    prefix: str = "",
) -> dict[str, str]:
    """Extract normalized option keys matching an optional prefix."""
    norm_prefix = f"{prefix}_" if prefix and not prefix.endswith("_") else prefix
    result: dict[str, str] = {}
    for key, value in environ.items():
        if norm_prefix:
            if not key.startswith(norm_prefix):
                continue
            stripped = key[len(norm_prefix) :]
        else:
            stripped = key
        result[stripped.lower().replace("-", "_")] = value
    return result
