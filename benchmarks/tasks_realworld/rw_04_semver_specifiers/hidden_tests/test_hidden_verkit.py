import pytest

from verkit import (
    InvalidSpecifierError,
    InvalidVersionError,
    SpecifierSet,
    best_match,
    filter_versions,
    highest_compatible,
    parse_version,
    sort_versions,
)


def test_semver_spec_full_precedence_chain():
    # Official example sequence from SemVer 2.0 section 11.4.4
    expected = [
        "1.0.0-alpha",
        "1.0.0-alpha.1",
        "1.0.0-alpha.beta",
        "1.0.0-beta",
        "1.0.0-beta.2",
        "1.0.0-beta.11",
        "1.0.0-rc.1",
        "1.0.0",
    ]
    shuffled = [
        "1.0.0-beta.11",
        "1.0.0",
        "1.0.0-alpha.beta",
        "1.0.0-alpha.1",
        "1.0.0-rc.1",
        "1.0.0-beta.2",
        "1.0.0-alpha",
        "1.0.0-beta",
    ]
    assert [str(v) for v in sort_versions(shuffled)] == expected


def test_prerelease_numeric_always_less_than_alphanumeric():
    assert parse_version("1.0.0-99") < parse_version("1.0.0-alpha")
    assert parse_version("1.0.0-99") < parse_version("1.0.0-0a")
    assert parse_version("1.0.0-alpha.2") < parse_version("1.0.0-alpha.10")
    assert parse_version("1.0.0-alpha.10") < parse_version("1.0.0-alpha.10a")
    assert parse_version("1.0.0-alpha") < parse_version("1.0.0-alpha.0")


def test_caret_all_zero_branches():
    s_major = SpecifierSet("^1.2.3")
    assert "1.2.3" in s_major and "1.9.9" in s_major and "2.0.0" not in s_major

    s_minor = SpecifierSet("^0.2.3")
    assert "0.2.2" not in s_minor and "0.2.3" in s_minor and "0.2.99" in s_minor and "0.3.0" not in s_minor

    s_patch = SpecifierSet("^0.0.3")
    assert "0.0.2" not in s_patch and "0.0.3" in s_patch and "0.0.4" not in s_patch

    s_zero = SpecifierSet("^0.0.0")
    assert "0.0.0" in s_zero and "0.0.1" not in s_zero

    s_zero_minor = SpecifierSet("^0.0.0-alpha.1")
    assert "0.0.0-alpha.2" in s_zero_minor and "0.0.1" not in s_zero_minor


def test_prerelease_excluded_unless_requested_or_in_spec():
    pool = ["0.2.3", "0.2.9", "0.3.0-alpha.1", "0.3.0"]
    assert [str(v) for v in filter_versions(pool, "^0.2.3")] == ["0.2.3", "0.2.9"]
    assert str(highest_compatible(pool, "0.2.3")) == "0.2.9"

    s_pre = SpecifierSet(">=1.0.0-alpha.2,<1.0.0-alpha.10")
    assert "1.0.0-alpha.3" in s_pre
    assert "1.0.0-alpha.9" in s_pre
    assert "1.0.0-alpha.10" not in s_pre


def test_tilde_and_compound_specifiers():
    s = SpecifierSet(">=1.2.0,!=1.2.5,~=1.2.3")
    assert "1.2.3" in s and "1.2.4" in s and "1.2.5" not in s and "1.3.0" not in s


def test_invalid_inputs():
    with pytest.raises(InvalidVersionError):
        parse_version("01.2.3")
    with pytest.raises(InvalidSpecifierError):
        SpecifierSet("??1.2.3")
    with pytest.raises((InvalidSpecifierError, InvalidVersionError)):
        SpecifierSet("~~1.2.3")
