import pytest

from resolver import ConflictError, CycleError, PackageNotFoundError, Registry, Version, resolve


def test_semver_minor_patch_numeric_comparison():
    assert Version.parse("1.2.0") < Version.parse("1.10.0")
    assert Version.parse("2.0.2") < Version.parse("2.0.10")
    assert Version.parse("2.0.0") < Version.parse("10.0.0")


def test_semver_prerelease_ordering():
    ordered = [
        "1.0.0-alpha",
        "1.0.0-alpha.1",
        "1.0.0-alpha.2",
        "1.0.0-alpha.10",
        "1.0.0-alpha.beta",
        "1.0.0-beta",
        "1.0.0-beta.2",
        "1.0.0-rc.1",
        "1.0.0",
        "1.0.1-alpha",
        "1.0.1",
    ]
    versions = [Version.parse(s) for s in ordered]
    for i in range(len(versions) - 1):
        assert versions[i] < versions[i + 1], f"Expected {versions[i]} < {versions[i + 1]}"


def test_shared_diamond_dag_is_not_a_cycle():
    reg = Registry()
    reg.publish("root", "1.0.0", {"left": ">=1.0.0", "right": ">=1.0.0"})
    reg.publish("left", "1.0.0", {"shared": ">=1.0.0"})
    reg.publish("right", "1.0.0", {"shared": ">=1.0.0"})
    reg.publish("shared", "1.3.0")
    result = resolve({"root": "==1.0.0"}, reg)
    assert result == {
        "root": Version.parse("1.0.0"),
        "left": Version.parse("1.0.0"),
        "right": Version.parse("1.0.0"),
        "shared": Version.parse("1.3.0"),
    }


def test_real_dependency_cycle_raises():
    reg = Registry()
    reg.publish("a", "1.0.0", {"b": ">=1.0.0"})
    reg.publish("b", "1.0.0", {"c": ">=1.0.0"})
    reg.publish("c", "1.0.0", {"a": ">=1.0.0"})
    with pytest.raises(CycleError):
        resolve({"a": "==1.0.0"}, reg)


def test_multi_level_backtracking_prefers_highest_compatible():
    reg = Registry()
    reg.publish("a", "3.0.0", {"b": ">=2.0.0"})
    reg.publish("a", "2.0.0", {"b": ">=1.0.0", "d": ">=2.0.0"})
    reg.publish("a", "1.0.0", {"b": ">=1.0.0", "d": ">=1.0.0"})
    reg.publish("b", "2.0.0", {"c": ">=3.0.0"})
    reg.publish("b", "1.5.0", {"c": ">=1.0.0,<2.0.0"})
    reg.publish("c", "3.0.0")
    reg.publish("c", "1.9.0")
    reg.publish("c", "1.2.0")
    reg.publish("d", "1.5.0")
    reg.publish("d", "2.0.0")
    reg.publish("e", "1.0.0", {"c": "<2.0.0", "d": "<2.0.0"})

    result = resolve({"a": ">=1.0.0", "e": "==1.0.0"}, reg)
    assert result == {
        "a": Version.parse("1.0.0"),
        "b": Version.parse("1.5.0"),
        "c": Version.parse("1.9.0"),
        "d": Version.parse("1.5.0"),
        "e": Version.parse("1.0.0"),
    }


def test_constraint_filtering_respects_numeric_versions():
    reg = Registry()
    reg.publish("lib", "1.2.0")
    reg.publish("lib", "1.9.0")
    reg.publish("lib", "1.10.0")
    reg.publish("lib", "2.0.0-alpha")
    result = resolve({"lib": ">=1.2.0,<1.10.0"}, reg)
    assert result == {"lib": Version.parse("1.9.0")}


def test_missing_package_raises():
    reg = Registry()
    reg.publish("app", "1.0.0", {"ghost": ">=1.0.0"})
    with pytest.raises(PackageNotFoundError):
        resolve({"app": "==1.0.0"}, reg)


def test_self_cycle_raises():
    reg = Registry()
    reg.publish("selfpkg", "1.0.0", {"selfpkg": ">=1.0.0"})
    with pytest.raises(CycleError):
        resolve({"selfpkg": "==1.0.0"}, reg)


def test_no_solution_with_multiple_candidates_raises_conflict():
    reg = Registry()
    reg.publish("a", "2.0.0", {"c": "==3.0.0"})
    reg.publish("a", "1.0.0", {"c": "==2.0.0"})
    reg.publish("b", "2.0.0", {"c": "==1.0.0"})
    reg.publish("b", "1.0.0", {"c": "==4.0.0"})
    reg.publish("c", "1.0.0")
    reg.publish("c", "2.0.0")
    reg.publish("c", "3.0.0")
    reg.publish("c", "4.0.0")
    with pytest.raises(ConflictError):
        resolve({"a": ">=1.0.0", "b": ">=1.0.0"}, reg)


def test_empty_roots_returns_empty_mapping():
    assert resolve({}, Registry()) == {}
