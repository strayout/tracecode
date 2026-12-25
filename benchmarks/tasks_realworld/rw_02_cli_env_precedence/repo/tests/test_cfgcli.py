import pytest

from cfgcli import CommandParser, OptionParseError, OptionSpec


def _make_parser() -> CommandParser:
    return CommandParser(
        [
            OptionSpec("retries", ("--retries", "-r"), type_name="int", default=3, env="APP_RETRIES"),
            OptionSpec("debug", ("--debug",), type_name="bool", default=True, env="APP_DEBUG"),
            OptionSpec("prefix", ("--prefix",), type_name="str", default="prod", env="APP_PREFIX"),
            OptionSpec("tag", ("--tag",), type_name="str", default=["base"], multiple=True, env="APP_TAGS"),
        ],
        env_prefix="APP",
    )


def test_precedence_order_truthy():
    parser = _make_parser()
    res = parser.parse(
        argv=["--retries", "5"],
        environ={"APP_RETRIES": "4", "APP_PREFIX": "staging"},
        config={"retries": 2, "prefix": "dev", "debug": False},
    )
    assert res["retries"] == 5 and res.sources["retries"] == "cli"
    assert res["prefix"] == "staging" and res.sources["prefix"] == "env"


def test_falsy_cli_values_win_over_env_and_config():
    parser = _make_parser()
    res = parser.parse(
        argv=["--retries", "0", "--debug=false", "--prefix", ""],
        environ={"APP_RETRIES": "4", "APP_DEBUG": "true", "APP_PREFIX": "env"},
        config={"retries": 2, "debug": True, "prefix": "cfg"},
    )
    assert res["retries"] == 0 and res.sources["retries"] == "cli"
    assert res["debug"] is False and res.sources["debug"] == "cli"
    assert res["prefix"] == "" and res.sources["prefix"] == "cli"


def test_falsy_env_and_config_win_over_default():
    parser = _make_parser()
    res = parser.parse(
        argv=[],
        environ={"APP_RETRIES": "0", "APP_DEBUG": "false"},
        config={"prefix": ""},
    )
    assert res["retries"] == 0 and res.sources["retries"] == "env"
    assert res["debug"] is False and res.sources["debug"] == "env"
    assert res["prefix"] == "" and res.sources["prefix"] == "config"


def test_repeated_list_preserves_config_when_omitted():
    parser = _make_parser()
    res = parser.parse(argv=[], config={"tag": ["alpha", "beta"]})
    assert res["tag"] == ["alpha", "beta"]
    assert res.sources["tag"] == "config"

    res_cli = parser.parse(argv=["--tag", "x", "--tag", "y"], config={"tag": ["alpha", "beta"]})
    assert res_cli["tag"] == ["x", "y"]
    assert res_cli.sources["tag"] == "cli"


def test_invalid_bool_raises():
    parser = _make_parser()
    with pytest.raises(OptionParseError):
        parser.parse(argv=["--debug=maybe"])
