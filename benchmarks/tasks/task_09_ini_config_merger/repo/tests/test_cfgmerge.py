import pytest

from cfgmerge import (
    CircularReferenceError,
    load_layered_config,
    merge_configs,
    parse_ini,
    resolve_config,
)


def test_basic_cross_section_interpolation():
    doc = parse_ini(
        """
        [network]
        host = api.internal
        port = 8443

        [service]
        url = https://${network.host}:${network.port}/v1
        """
    )
    resolved = resolve_config(doc)
    assert resolved.get("service", "url") == "https://api.internal:8443/v1"


def test_layered_merge_preserves_untouched_keys():
    base = parse_ini(
        """
        [database]
        host = localhost
        port = 5432
        pool = 10
        """
    )
    override = parse_ini(
        """
        [database]
        host = db.prod.internal
        """
    )
    merged = merge_configs(base, override)
    assert merged.get("database", "host") == "db.prod.internal"
    assert merged.get("database", "port") == "5432"
    assert merged.get("database", "pool") == "10"


def test_escaped_placeholder_renders_literally():
    cfg = load_layered_config(
        [
            """
            [template]
            expr = $${user.id}
            """
        ]
    )
    assert cfg.get("template", "expr") == "${user.id}"


def test_circular_reference_raises_clear_error():
    doc = parse_ini(
        """
        [app]
        a = ${b}
        b = ${a}
        """
    )
    with pytest.raises(CircularReferenceError):
        resolve_config(doc)
