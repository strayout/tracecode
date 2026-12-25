"""Exception hierarchy for minitpl."""


class TemplateError(Exception):
    """Base error raised during template compilation or rendering."""


class TemplateSyntaxError(TemplateError):
    """Raised when template syntax is invalid or unbalanced."""
