"""Custom exception types for the mini template engine."""


class TemplateError(Exception):
    """Base exception for all template engine errors."""


class TemplateSyntaxError(TemplateError):
    """Raised when a template cannot be tokenized or parsed."""


class TemplateRenderError(TemplateError):
    """Raised when an error occurs while rendering a template."""


class FilterNotFoundError(TemplateRenderError):
    """Raised when a template references an unregistered filter."""
