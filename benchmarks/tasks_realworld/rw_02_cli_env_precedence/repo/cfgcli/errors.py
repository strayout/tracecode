"""Exception classes for cfgcli."""


class ConfigError(Exception):
    """Base error for configuration loading and resolution."""


class OptionParseError(ConfigError):
    """Raised when a CLI flag, env var, or config value cannot be parsed."""
