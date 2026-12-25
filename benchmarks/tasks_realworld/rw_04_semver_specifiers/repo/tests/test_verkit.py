import pytest

from verkit import InvalidVersionError, SpecifierSet, Version, best_match, parse_version, sort_versions


def test_core_version_ordering_and_build_metadata():
    assert parse_version("1.0.0+build.1") == parse_version("1.0.0+build.2")
    assert parse_version("1.2.3") < parse_version("1.10.0")
    assert parse_version("1.0.0-alpha") < parse_version("1.0.0")


def test_prerelease_numeric_vs_lexical_order():
    items = ["1.0.0-alpha.10", "1.0.0-alpha.2", "1.0.0-alpha.1", "1.0.0-alpha", "1.0.0-1", "1.0.0-alpha.beta"]
    ordered = [str(v) for v in sort_versions(items)]
    assert ordered == [
        "1.0.0-1",
        "1.0.0-alpha",
        "1.0.0-alpha.1",
        "1.0.0-alpha.2",
        "1.0.0-alpha.10",
        "1.0.0-alpha.beta",
    ]


def test_caret_zero_major_and_zero_minor():
    s = SpecifierSet("^0.2.3")
    assert "0.2.3" in s
    assert "0.2.9" in s
    assert "0.3.0" not in s
    assert "0.4.0" not in s

    s_patch = SpecifierSet("^0.0.3")
    assert "0.0.3" in s_patch
    assert "0.0.4" not in s_patch


def test_best_match_with_caret():
    pool = ["0.2.2", "0.2.3", "0.2.7", "0.3.0", "0.9.0", "1.0.0"]
    assert str(best_match(pool, "^0.2.3")) == "0.2.7"


def test_invalid_leading_zero_prerelease():
    with pytest.raises(InvalidVersionError):
        parse_version("1.0.0-01")
