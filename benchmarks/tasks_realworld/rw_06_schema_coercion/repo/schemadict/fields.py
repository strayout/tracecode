"""Schema field definitions."""

from __future__ import annotations

import copy
import math
from typing import Any, Callable, Mapping, Optional, Sequence

from .coercion import coerce_bool, coerce_float, coerce_int
from .errors import FieldError, ValidationError


class _MissingType:
    def __repr__(self) -> str:
        return "MISSING"


MISSING = _MissingType()


class Field:
    """Base schema field supporting required/nullable/default handling."""

    def __init__(
        self,
        *,
        required: bool = True,
        nullable: bool = False,
        default: Any = MISSING,
        default_factory: Optional[Callable[[], Any]] = None,
    ):
        self.required = required if (default is MISSING and default_factory is None) else False
        self.nullable = nullable
        self.default = default
        self.default_factory = default_factory

    def get_default(self) -> Any:
        if self.default_factory is not None:
            return self.default_factory()
        if self.default is not MISSING:
            return self.default
        return MISSING

    def validate(self, value: Any, *, path: str = "", coerce: bool = False) -> Any:
        if value is None:
            if self.nullable:
                return None
            raise ValidationError([FieldError(path, "value cannot be None")])
        return self._validate_value(value, path=path, coerce=coerce)

    def _validate_value(self, value: Any, *, path: str, coerce: bool) -> Any:
        raise NotImplementedError


class StrField(Field):
    """String field with optional length bounds."""

    def __init__(
        self,
        *,
        min_length: Optional[int] = None,
        max_length: Optional[int] = None,
        **kwargs: Any,
    ):
        super().__init__(**kwargs)
        self.min_length = min_length
        self.max_length = max_length

    def _validate_value(self, value: Any, *, path: str, coerce: bool) -> str:
        if isinstance(value, str):
            result = value
        elif coerce and isinstance(value, (int, float)) and not isinstance(value, bool):
            result = str(value)
        else:
            raise ValidationError([FieldError(path, f"expected str, got {type(value).__name__}")])
        if self.min_length is not None and len(result) < self.min_length:
            raise ValidationError([FieldError(path, f"length must be >= {self.min_length}")])
        if self.max_length is not None and len(result) > self.max_length:
            raise ValidationError([FieldError(path, f"length must be <= {self.max_length}")])
        return result


class IntField(Field):
    """Integer field with optional numeric bounds."""

    def __init__(
        self,
        *,
        min_value: Optional[int] = None,
        max_value: Optional[int] = None,
        **kwargs: Any,
    ):
        super().__init__(**kwargs)
        self.min_value = min_value
        self.max_value = max_value

    def _validate_value(self, value: Any, *, path: str, coerce: bool) -> int:
        if isinstance(value, int):
            result = int(value)
        elif coerce:
            try:
                result = coerce_int(value)
            except ValueError as exc:
                raise ValidationError([FieldError(path, str(exc))]) from exc
        else:
            raise ValidationError([FieldError(path, f"expected int, got {type(value).__name__}")])
        if self.min_value is not None and result < self.min_value:
            raise ValidationError([FieldError(path, f"value must be >= {self.min_value}")])
        if self.max_value is not None and result > self.max_value:
            raise ValidationError([FieldError(path, f"value must be <= {self.max_value}")])
        return result


class FloatField(Field):
    """Floating-point field rejecting NaN and Inf."""

    def _validate_value(self, value: Any, *, path: str, coerce: bool) -> float:
        if isinstance(value, (int, float)):
            result = float(value)
            if not math.isfinite(result):
                raise ValidationError([FieldError(path, "value must be finite")])
        elif coerce:
            try:
                result = coerce_float(value)
            except ValueError as exc:
                raise ValidationError([FieldError(path, str(exc))]) from exc
        else:
            raise ValidationError([FieldError(path, f"expected float, got {type(value).__name__}")])
        return result


class BoolField(Field):
    """Boolean field."""

    def _validate_value(self, value: Any, *, path: str, coerce: bool) -> bool:
        if isinstance(value, bool):
            return value
        if coerce:
            try:
                return coerce_bool(value)
            except ValueError as exc:
                raise ValidationError([FieldError(path, str(exc))]) from exc
        raise ValidationError([FieldError(path, f"expected bool, got {type(value).__name__}")])


class ListField(Field):
    """List field validating each element with an item schema."""

    def __init__(self, item_field: Field, **kwargs: Any):
        super().__init__(**kwargs)
        self.item_field = item_field

    def _validate_value(self, value: Any, *, path: str, coerce: bool) -> list[Any]:
        if not isinstance(value, list):
            raise ValidationError([FieldError(path, f"expected list, got {type(value).__name__}")])
        out: list[Any] = []
        errors: list[FieldError] = []
        for idx, item in enumerate(value):
            item_path = f"{path}[{idx}]" if path else f"[{idx}]"
            try:
                out.append(self.item_field.validate(item, path=item_path, coerce=coerce))
            except ValidationError as exc:
                errors.extend(exc.errors)
        if errors:
            raise ValidationError(errors)
        return out


class DictField(Field):
    """Mapping field with homogeneous value validation."""

    def __init__(self, value_field: Field, **kwargs: Any):
        super().__init__(**kwargs)
        self.value_field = value_field

    def _validate_value(self, value: Any, *, path: str, coerce: bool) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            raise ValidationError([FieldError(path, f"expected dict, got {type(value).__name__}")])
        out: dict[str, Any] = {}
        errors: list[FieldError] = []
        for key, item in value.items():
            key_path = f"{path}.{key}" if path else str(key)
            try:
                out[str(key)] = self.value_field.validate(item, path=key_path, coerce=coerce)
            except ValidationError as exc:
                errors.extend(exc.errors)
        if errors:
            raise ValidationError(errors)
        return out


class ObjectField(Field):
    """Nested object schema with configurable unknown-key behavior."""

    def __init__(
        self,
        fields: Mapping[str, Field],
        *,
        unknown: str = "forbid",
        **kwargs: Any,
    ):
        super().__init__(**kwargs)
        self.fields = dict(fields)
        self.unknown = unknown

    def _validate_value(self, value: Any, *, path: str, coerce: bool) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            raise ValidationError([FieldError(path, f"expected object, got {type(value).__name__}")])
        out: dict[str, Any] = {}
        errors: list[FieldError] = []

        for name, field_def in self.fields.items():
            field_path = f"{path}.{name}" if path else name
            if name not in value:
                default_val = field_def.get_default()
                if default_val is not MISSING:
                    out[name] = default_val
                elif field_def.required:
                    errors.append(FieldError(field_path, "missing required field"))
                continue
            try:
                out[name] = field_def.validate(value[name], path=field_path, coerce=coerce)
            except ValidationError as exc:
                errors.extend(exc.errors)

        for extra_key, extra_val in value.items():
            if extra_key in self.fields:
                continue
            extra_path = f"{path}.{extra_key}" if path else str(extra_key)
            if self.unknown == "forbid":
                errors.append(FieldError(extra_path, "unknown field"))
            elif self.unknown == "allow":
                out[extra_key] = copy.deepcopy(extra_val)

        if errors:
            raise ValidationError(errors)
        return out


class UnionField(Field):
    """Accepts values matching any of the candidate field schemas in order."""

    def __init__(self, variants: Sequence[Field], **kwargs: Any):
        super().__init__(**kwargs)
        self.variants = tuple(variants)

    def _validate_value(self, value: Any, *, path: str, coerce: bool) -> Any:
        for variant in self.variants:
            try:
                return variant.validate(value, path=path, coerce=coerce)
            except ValidationError:
                continue
        raise ValidationError([FieldError(path, f"value {value!r} did not match any union variant")])
