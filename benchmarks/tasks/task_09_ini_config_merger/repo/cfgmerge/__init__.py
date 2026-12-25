"""Layered INI configuration parser, merger, and variable interpolator."""

from cfgmerge.errors import (
    CircularReferenceError,
    ConfigError,
    ConfigSyntaxError,
    MissingReferenceError,
)
from cfgmerge.interpolator import resolve_config
from cfgmerge.merger import load_layered_config, merge_configs
from cfgmerge.parser import DEFAULT_SECTION, ConfigDocument, parse_ini, serialize_ini

__all__ = [
    "CircularReferenceError",
    "ConfigDocument",
    "ConfigError",
    "ConfigSyntaxError",
    "DEFAULT_SECTION",
    "MissingReferenceError",
    "load_layered_config",
    "merge_configs",
    "parse_ini",
    "resolve_config",
    "serialize_ini",
]
