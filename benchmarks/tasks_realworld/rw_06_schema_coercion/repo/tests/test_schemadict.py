import pytest

from schemadict import (
    BoolField,
    DictField,
    FloatField,
    IntField,
    ListField,
    Schema,
    StrField,
    UnionField,
    ValidationError,
    validate,
)


def test_basic_nested_validation_and_coercion():
    schema = Schema(
        {
            "name": StrField(min_length=1),
            "age": IntField(min_value=0),
            "score": FloatField(),
            "active": BoolField(),
        }
    )
    out = schema.validate({"name": "Ada", "age": "36", "score": "9.5", "active": "true"}, coerce=True)
    assert out == {"name": "Ada", "age": 36, "score": 9.5, "active": True}


def test_bool_rejected_as_int_and_float():
    schema = Schema({"count": IntField(), "ratio": FloatField()})
    with pytest.raises(ValidationError):
        schema.validate({"count": True, "ratio": 1.0})
    with pytest.raises(ValidationError):
        schema.validate({"count": 1, "ratio": False})
    with pytest.raises(ValidationError):
        schema.validate({"count": True, "ratio": 1.0}, coerce=True)


def test_mutable_defaults_not_shared():
    schema = Schema(
        {
            "tags": ListField(StrField(), default=[]),
            "meta": DictField(StrField(), default={}),
        }
    )
    first = schema.validate({})
    second = schema.validate({})
    first["tags"].append("alpha")
    first["meta"]["env"] = "prod"
    assert second["tags"] == []
    assert second["meta"] == {}


def test_union_distinguishes_int_and_bool():
    schema = Schema({"flag": UnionField([IntField(), BoolField()])})
    res = schema.validate({"flag": True})
    assert type(res["flag"]) is bool and res["flag"] is True
