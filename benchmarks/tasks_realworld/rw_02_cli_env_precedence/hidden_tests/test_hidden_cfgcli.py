import json
import pytest

from cfgcli import CommandParser, OptionParseError, OptionSpec, load_config_file


def _make_parser() -> CommandParser:
    return CommandParser(
        [
            OptionSpec("retries", ("--retries", "-r"), type_name="int", default=5, env="SVC_RETRIES"),
            OptionSpec("timeout", ("--timeout",), type_name="float", default=10.5, env="SVC_TIMEOUT"),
            OptionSpec("debug", ("--debug",), type_name="bool", default=True, env="SVC_DEBUG"),
            OptionSpec("prefix", ("--prefix",), type_name="str", default="svc", env="SVC_PREFIX"),
            OptionSpec("tag", ("--tag",), type_name="str", default=["def"], multiple=True, env="SVC_TAGS"),
        ],
        env_prefix="SVC",
    )


def test_no_flag_and_explicit_false_variants():
    parser = _make_parser()
    res = parser.parse(argv=["--no-debug"], environ={"SVC_DEBUG": "true"}, config={"debug": True})
    assert res["debug"] is False
    assert res.sources["debug"] == "cli"

    for token in ("0", "false", "FALSE", "No", "off"):
        r = parser.parse(argv=[], environ={"SVC_DEBUG": token}, config={"debug": True})
        assert r["debug"] is False
        assert r.sources["debug"] == "env"


def test_zero_float_and_empty_string_precedence_all_tiers():
    parser = _make_parser()
    r1 = parser.parse(argv=["--timeout", "0.0"], environ={"SVC_TIMEOUT": "3.0"}, config={"timeout": 2.0})
    assert r1["timeout"] == 0.0 and r1.sources["timeout"] == "cli"

    r2 = parser.parse(argv=[], environ={"SVC_PREFIX": ""}, config={"prefix": "cfg"})
    assert r2["prefix"] == "" and r2.sources["prefix"] == "env"

    r3 = parser.parse(argv=[], config={"retries": 0, "timeout": 0.0, "debug": False, "prefix": ""})
    assert r3["retries"] == 0 and r3.sources["retries"] == "config"
    assert r3["timeout"] == 0.0 and r3.sources["timeout"] == "config"
    assert r3["debug"] is False and r3.sources["debug"] == "config"
    assert r3["prefix"] == "" and r3.sources["prefix"] == "config"


def test_multiple_list_precedence_and_explicit_empty():
    parser = _make_parser()
    r_cfg = parser.parse(argv=[], config={"tag": ["one", "two"]})
    assert r_cfg["tag"] == ["one", "two"] and r_cfg.sources["tag"] == "config"

    r_env = parser.parse(argv=[], environ={"SVC_TAGS": "e1, e2"}, config={"tag": ["one"]})
    # Note: option key is "tag" while explicit env name is "SVC_TAGS"
    assert r_env["tag"] == ["e1", "e2"] and r_env.sources["tag"] == "env"

    r_clear = parser.parse(argv=["--tag="], environ={"SVC_TAGS": "e1"}, config={"tag": ["one"]})
    assert r_clear["tag"] == [] and r_clear.sources["tag"] == "cli"

    r_empty_cfg = parser.parse(argv=[], config={"tag": []})
    assert r_empty_cfg["tag"] == [] and r_empty_cfg.sources["tag"] == "config"

    r_def = parser.parse(argv=[])
    assert r_def["tag"] == ["def"] and r_def.sources["tag"] == "default"


def test_default_mutable_list_not_shared():
    parser = _make_parser()
    r1 = parser.parse(argv=[])
    r2 = parser.parse(argv=[])
    r1["tag"].append("mutated")
    assert r2["tag"] == ["def"]


def test_json_config_loader_and_positionals(tmp_path):
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(json.dumps({"retries": 0, "debug": False, "tag": ["j1"]}), encoding="utf-8")
    loaded = load_config_file(cfg_file)
    parser = _make_parser()
    res = parser.parse(argv=["--", "--literal-pos", "arg1"], config=loaded)
    assert res["retries"] == 0 and res["debug"] is False and res["tag"] == ["j1"]
    assert res.positionals == ["--literal-pos", "arg1"]


def test_bool_rejected_for_int_and_float():
    parser = _make_parser()
    with pytest.raises(OptionParseError):
        parser.parse(argv=[], config={"retries": False})
    with pytest.raises(OptionParseError):
        parser.parse(argv=[], config={"timeout": True})
