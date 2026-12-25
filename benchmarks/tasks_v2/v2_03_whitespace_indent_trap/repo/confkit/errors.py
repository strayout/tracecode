"""Exception hierarchy for confkit."""


class ConfigError(Exception):
    """Base error for configuration parsing and resolution."""


class ConfigSyntaxError(ConfigError):
    """Raised when configuration text contains invalid syntax."""

    def __init__(self, message: str, line_no: int | None = None) -> None:
        self.line_no = line_no
        prefix = f"line {line_no}: " if line_no is not None else ""
        super().__init__(f"{prefix}{message}")
