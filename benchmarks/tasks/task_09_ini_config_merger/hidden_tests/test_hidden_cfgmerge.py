import pytest

from cfgmerge import (
    CircularReferenceError,
    MissingReferenceError,
    load_layered_config,
    merge_configs,
    parse_ini,
    resolve_config,
)


def test_direct_and_cross_section_cycles_raise_circular_error():
    self_cycle = parse_ini(
        """
        [sec]
        loop = prefix-${loop}
        """
    )
    with pytest.raises(CircularReferenceError):
        resolve_config(self_cycle)

    cross_cycle = parse_ini(
        """
        [alpha]
        x = ${beta.y}

        [beta]
        y = ${gamma.z}

        [gamma]
        z = ${alpha.x}
        """
    )
    with pytest.raises(CircularReferenceError):
        resolve_config(cross_cycle)


def test_escaped_placeholders_mixed_and_chained():
    doc = parse_ini(
        """
        [DEFAULT]
        env = prod

        [deploy]
        literal_only = $${env}
        mixed = $${env}-${env}-$${keep.me}
        chained = outer:${literal_only}:${env}
        """
    )
    resolved = resolve_config(doc)
    assert resolved.get("deploy", "literal_only") == "${env}"
    assert resolved.get("deploy", "mixed") == "${env}-prod-${keep.me}"
    assert resolved.get("deploy", "chained") == "outer:${env}:prod"


def test_escaped_placeholder_does_not_fail_when_key_missing():
    doc = parse_ini(
        """
        [shell]
        cmd = echo $${DOES_NOT_EXIST}
        """
    )
    resolved = resolve_config(doc)
    assert resolved.get("shell", "cmd") == "echo ${DOES_NOT_EXIST}"


def test_multilayer_merge_preserves_sections_and_does_not_mutate_inputs():
    layer1 = parse_ini(
        """
        [DEFAULT]
        region = us-east-1

        [db]
        host = db1.local
        port = 5432
        ssl = false

        [cache]
        ttl = 60
        """
    )
    layer2 = parse_ini(
        """
        [db]
        ssl = true
        dsn = postgres://${host}:${port}/${DEFAULT.region}
        """
    )
    layer3 = parse_ini(
        """
        [db]
        host = db.prod.internal

        [metrics]
        enabled = true
        """
    )
    merged = merge_configs(layer1, layer2, layer3)
    resolved = resolve_config(merged)

    assert resolved.section("db") == {
        "host": "db.prod.internal",
        "port": "5432",
        "ssl": "true",
        "dsn": "postgres://db.prod.internal:5432/us-east-1",
    }
    assert resolved.section("cache") == {"ttl": "60"}
    assert resolved.section("metrics") == {"enabled": "true"}

    # Original layers must remain untouched.
    assert layer1.get("db", "host") == "db1.local"
    assert layer1.get("db", "ssl") == "false"
    assert layer2.get("db", "host") is None


def test_load_layered_config_end_to_end_and_missing_ref():
    cfg = load_layered_config(
        [
            "[svc]\nhost = base.local\nport = 8000\n",
            "[svc]\nport = 9000\nurl = http://${host}:${port}/$${path}\n",
        ]
    )
    assert cfg.get("svc", "url") == "http://base.local:9000/${path}"

    with pytest.raises(MissingReferenceError):
        load_layered_config(["[svc]\nx = ${missing.key}\n"])
