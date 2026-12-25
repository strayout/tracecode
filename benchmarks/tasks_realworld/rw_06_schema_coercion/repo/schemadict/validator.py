"""Top-level Schema wrapper and validate convenience entry point."""

from __future__ import annotations

from typing import Any, Mapping

from .fields import Field, ObjectField


class Schema:
    """Reusable object schema validating dictionary payloads."""

    def __init__(
        self,
        fields: Mapping[str, Field],
        *,
        unknown: str = "forbid",
    ):
        self.root = ObjectField(fields, unknown=unknown)

    def validate(self, data: Mapping[str, Any], *, coerce: bool = False) -> dict[str, Any]:
        return self.root.validate(data, path="", coerce=coerce)


def validate(
    schema: Schema | Mapping[str, Field],
    data: Mapping[str, Any],
    *,
    coerce: bool = False,
    unknown: str = "forbid",
) -> dict[str, Any]:
    """Validate a payload dictionary against a Schema or field mapping."""
    compiled = schema if isinstance(schema, Schema) else Schema(schema, unknown=unknown)
    return compiled.validate(data, coerce=coerce)
