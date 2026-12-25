import pytest

from resolver import ConflictError, Registry, Version, resolve


def test_simple_linear_dependency():
    reg = Registry()
    reg.publish("app", "1.0.0", {"lib": ">=1.0.0"})
    reg.publish("lib", "1.0.0")
    reg.publish("lib", "1.2.0")
    result = resolve({"app": "==1.0.0"}, reg)
    assert result == {"app": Version.parse("1.0.0"), "lib": Version.parse("1.2.0")}


def test_version_numeric_ordering():
    assert Version.parse("1.10.0") > Version.parse("1.2.0")


def test_diamond_backtracking():
    reg = Registry()
    reg.publish("a", "2.0.0", {"c": ">=2.0.0"})
    reg.publish("a", "1.0.0", {"c": ">=1.0.0"})
    reg.publish("b", "1.0.0", {"c": "<2.0.0"})
    reg.publish("c", "1.5.0")
    reg.publish("c", "2.0.0")
    result = resolve({"a": ">=1.0.0", "b": ">=1.0.0"}, reg)
    assert result == {
        "a": Version.parse("1.0.0"),
        "b": Version.parse("1.0.0"),
        "c": Version.parse("1.5.0"),
    }


def test_unsatisfiable_conflict_raises():
    reg = Registry()
    reg.publish("a", "1.0.0", {"c": ">=2.0.0"})
    reg.publish("b", "1.0.0", {"c": "<2.0.0"})
    reg.publish("c", "1.0.0")
    reg.publish("c", "2.0.0")
    with pytest.raises(ConflictError):
        resolve({"a": "==1.0.0", "b": "==1.0.0"}, reg)
