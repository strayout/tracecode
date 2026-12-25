import pytest

from schemadict import (
    BoolField,
    DictField,
    FloatField,
    IntField,
    ListField,
    ObjectField,
    Schema,
    StrField,
    UnionField,
    ValidationError,
)
from schemadict.coercion import coerce_float, coerce_int


def test_coerce_helpers_reject_booleans():
    for bad in (True, False):
        with pytest.raises(ValueError):
            coerce_int(bad)
        with pytest.raises(ValueError):
            coerce_float(bad)
    assert coerce_int("42") == 42
    assert coerce_int(3.0) == 3
    assert coerce_float("3.5") == 3.5


def test_bool_rejected_in_nested_list_dict_and_coerce_mode():
    schema = Schema(
        {
            "nums": ListField(IntField()),
            "weights": DictField(FloatField()),
        }
    )
    with pytest.raises(ValidationError):
        schema.validate({"nums": [1, False], "weights": {"a": 1.0}}, coerce=True)
    with pytest.raises(ValidationError):
        schema.validate({"nums": [1, 2], "weights": {"a": True}}, coerce=True)


def test_union_int_or_str_rejects_bool():
    schema = Schema({"val": UnionField([IntField(), StrField()])})
    with pytest.raises(ValidationError):
        schema.validate({"val": False})
    with pytest.raises(ValidationError):
        schema.validate({"val": True}, coerce=True)


def test_deeply_nested_mutable_defaults_isolated():
    schema = Schema(
        {
            "cfg": ObjectField(
                {"opts": DictField(ListField(StrField())), "items": ListField(StrField(), default=[])},
                default={"opts": {"a": ["seed"]}},
            )
        }
    )
    r1 = schema.validate({})
    r2 = schema.validate({})
    r1["cfg"]["opts"]["a"].append("mutated")
    r1["cfg"]["opts"]["b"] = ["new"]
    assert r2["cfg"]["opts"] == {"a": ["seed"]}


def test_unknown_field_modes():
    strict_s = Schema({"a": IntField()}, unknown="forbid")
    with pytest.raises(ValidationError):
        strict_s.validate({"a": 1, "b": 2})

    strip_s = Schema({"a": IntField()}, unknown="strip")
    assert strip_s.validate({"a": 1, "b": 2}) == {"a": 1}

    allow_s = Schema({"a": IntField()}, unknown="allow")
    out = allow_s.validate({"a": 1, "b": [1, 2]})
    assert out == {"a": 1, "b": [1, 2]}
    out["b"].append(3)


def test_nan_and_inf_rejected():
    schema = Schema({"x": FloatField()})
    with pytest.raises(ValidationError):
        schema.validate({"x": float("nan")})
    with pytest.raises(ValidationError):
        schema.validate({"x": "inf"}, coerce=True)
