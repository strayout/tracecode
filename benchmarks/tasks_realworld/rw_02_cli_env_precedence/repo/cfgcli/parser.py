"""Core CLI argument parser with layered source precedence."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

from .errors import OptionParseError
from .sources import load_env_values
from .types import convert_value, split_list


@dataclass(frozen=True)
class OptionSpec:
    """Declarative specification for a single command option."""

    name: str
    flags: tuple[str, ...]
    type_name: str = "str"
    default: Any = None
    env: Optional[str] = None
    multiple: bool = False
    help: str = ""

    @property
    def key(self) -> str:
        return self.name.replace("-", "_")


@dataclass
class ParsedResult:
    """Resolved option values and provenance per option key."""

    values: dict[str, Any] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)
    positionals: list[str] = field(default_factory=list)

    def __getitem__(self, key: str) -> Any:
        return self.values[key]


class CommandParser:
    """Parses options with precedence: CLI > ENV > config > default."""

    def __init__(self, options: Sequence[OptionSpec], env_prefix: str = ""):
        self.options = list(options)
        self.env_prefix = env_prefix
        self._by_flag: dict[str, OptionSpec] = {}
        self._by_key: dict[str, OptionSpec] = {}
        for opt in self.options:
            self._by_key[opt.key] = opt
            for flag in opt.flags:
                self._by_flag[flag] = opt

    def _parse_argv(
        self, argv: Sequence[str]
    ) -> tuple[dict[str, Any], list[str]]:
        cli_values: dict[str, Any] = {}
        for opt in self.options:
            if opt.multiple:
                cli_values[opt.key] = []

        positionals: list[str] = []
        idx = 0
        end_of_flags = False

        while idx < len(argv):
            token = argv[idx]
            if end_of_flags:
                positionals.append(token)
                idx += 1
                continue
            if token == "--":
                end_of_flags = True
                idx += 1
                continue

            if token.startswith("--no-") and token[5:].replace("-", "_") in self._by_key:
                key = token[5:].replace("-", "_")
                spec = self._by_key[key]
                if spec.type_name == "bool":
                    cli_values[spec.key] = False
                    idx += 1
                    continue

            if "=" in token and token.startswith("-"):
                flag, raw_val = token.split("=", 1)
                spec = self._by_flag.get(flag)
                if spec is None:
                    raise OptionParseError(f"Unknown option: {flag!r}")
                self._record_cli_value(cli_values, spec, raw_val)
                idx += 1
                continue

            spec = self._by_flag.get(token)
            if spec is not None:
                if spec.type_name == "bool" and not spec.multiple:
                    cli_values[spec.key] = True
                    idx += 1
                    continue
                if idx + 1 >= len(argv):
                    raise OptionParseError(f"Option {token!r} requires a value")
                raw_val = argv[idx + 1]
                self._record_cli_value(cli_values, spec, raw_val)
                idx += 2
                continue

            if token.startswith("-"):
                raise OptionParseError(f"Unknown option: {token!r}")
            positionals.append(token)
            idx += 1

        return cli_values, positionals

    def _record_cli_value(
        self, cli_values: dict[str, Any], spec: OptionSpec, raw_val: str
    ) -> None:
        if spec.multiple:
            items = split_list(raw_val)
            converted = [convert_value(item, spec.type_name, spec.name) for item in items]
            existing = cli_values.setdefault(spec.key, [])
            existing.extend(converted)
        else:
            cli_values[spec.key] = convert_value(raw_val, spec.type_name, spec.name)

    def _coerce_source_value(self, spec: OptionSpec, raw_val: Any) -> Any:
        if spec.multiple:
            items = split_list(raw_val)
            return [convert_value(item, spec.type_name, spec.name) for item in items]
        return convert_value(raw_val, spec.type_name, spec.name)

    def parse(
        self,
        argv: Sequence[str] = (),
        environ: Optional[Mapping[str, str]] = None,
        config: Optional[Mapping[str, Any]] = None,
    ) -> ParsedResult:
        cli_values, positionals = self._parse_argv(argv)
        env_raw = environ if environ is not None else {}
        env_prefixed = load_env_values(env_raw, prefix=self.env_prefix)
        cfg_norm = {
            k.replace("-", "_"): v for k, v in (config.items() if config else ())
        }

        values: dict[str, Any] = {}
        sources: dict[str, str] = {}

        for spec in self.options:
            cli_val = cli_values.get(spec.key)
            env_val: Any = None
            if spec.env and spec.env in env_raw:
                env_val = env_raw[spec.env]
            elif spec.key in env_prefixed:
                env_val = env_prefixed[spec.key]
            cfg_val = cfg_norm.get(spec.key)

            if cli_val:
                values[spec.key] = cli_val
                sources[spec.key] = "cli"
            elif env_val:
                values[spec.key] = self._coerce_source_value(spec, env_val)
                sources[spec.key] = "env"
            elif cfg_val:
                values[spec.key] = self._coerce_source_value(spec, cfg_val)
                sources[spec.key] = "config"
            else:
                values[spec.key] = copy.deepcopy(spec.default)
                sources[spec.key] = "default"

        return ParsedResult(values=values, sources=sources, positionals=positionals)
