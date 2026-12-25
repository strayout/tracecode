"""minitpl: minimal Jinja-style template engine with autoescaping."""

from .engine import Environment, Template
from .errors import TemplateError, TemplateSyntaxError
from .markup import Markup, escape

__all__ = [
    "Environment",
    "Markup",
    "Template",
    "TemplateError",
    "TemplateSyntaxError",
    "escape",
]
