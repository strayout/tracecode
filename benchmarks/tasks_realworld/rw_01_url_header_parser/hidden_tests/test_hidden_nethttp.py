import pytest

from nethttp import (
    HeaderDict,
    InvalidHeaderError,
    InvalidURLError,
    format_headers,
    join_url,
    normalize_url,
    parse_cookie_header,
    parse_headers,
    parse_set_cookie,
    parse_url,
)


def test_ipv6_userinfo_and_ports():
    assert normalize_url("https://user:pass@[FE80::1]:443/a") == "https://user:pass@[fe80::1]/a"
    parsed = parse_url("http://[::1]/")
    assert parsed.is_ipv6 is True
    assert parsed.netloc == "[::1]"
    assert parsed.to_url() == "http://[::1]/"


def test_ipv6_join_url():
    assert join_url("http://[2001:DB8::1]:8080/a/b", "../c") == "http://[2001:db8::1]:8080/c"


def test_percent_encoding_unreserved_and_reserved():
    url = "http://example.com/%41%42%43%2d%2e%5f%7e/%3a%2f%3f%23"
    assert normalize_url(url) == "http://example.com/ABC-._~/%3A%2F%3F%23"
    q_url = "http://example.com/search?q=%7ehello%20world&a=%2f#sec%3a1"
    assert normalize_url(q_url) == "http://example.com/search?q=~hello%20world&a=%2F#sec%3A1"


def test_dot_segment_uppercase_and_mixed_encoding():
    assert normalize_url("http://example.com/a/b/%2E%2e/c/%2E/d") == "http://example.com/a/c/d"
    assert normalize_url("http://example.com/%2e%2e/root") == "http://example.com/root"


def test_default_ports_for_other_schemes():
    assert normalize_url("ws://example.com:80/sock") == "ws://example.com/sock"
    assert normalize_url("wss://example.com:443/sock") == "wss://example.com/sock"
    assert normalize_url("ftp://example.com:21/files") == "ftp://example.com/files"
    assert normalize_url("http://example.com:443/stay") == "http://example.com:443/stay"


def test_header_folding_multiple_headers_and_bytes():
    raw = (
        b"X-First: line1\r\n"
        b"\tline2\r\n"
        b"   \t line3\r\n"
        b"X-Second: single\r\n"
        b"X-Empty:\r\n"
        b"  continued\r\n"
    )
    headers = parse_headers(raw)
    assert headers["x-first"] == "line1 line2 line3"
    assert headers["X-Second"] == "single"
    assert headers["X-Empty"] == "continued"


def test_leading_continuation_line_rejected():
    with pytest.raises(InvalidHeaderError):
        parse_headers("  orphan: value\r\n")


def test_set_cookie_with_commas_and_case_variants():
    raw = (
        "Set-Cookie: a=1; Expires=Wed, 21 Oct 2026 07:28:00 GMT; Path=/\r\n"
        "SET-COOKIE: b=2; Secure;\r\n"
        "  SameSite=Lax\r\n"
        "set-cookie: c=3\r\n"
    )
    h = parse_headers(raw)
    all_cookies = h.get_all("set-cookie")
    assert all_cookies == [
        "a=1; Expires=Wed, 21 Oct 2026 07:28:00 GMT; Path=/",
        "b=2; Secure; SameSite=Lax",
        "c=3",
    ]
    parsed = [parse_set_cookie(c) for c in all_cookies]
    assert [p.name for p in parsed] == ["a", "b", "c"]
    assert parsed[1].attributes["samesite"] == "Lax"
    assert format_headers(h).count("\r\n") == 2


def test_header_dict_add_and_set_semantics():
    h = HeaderDict()
    h.add("X-Multi", "one")
    h.add("x-multi", "two")
    assert h.get_all("X-MULTI") == ["one", "two"]
    assert h.get("X-Multi") == "one, two"
    assert list(h) == ["X-Multi"]
    h.set("X-Multi", "only")
    assert h.get_all("x-multi") == ["only"]
    assert parse_cookie_header("sid=1; theme=dark") == {"sid": "1", "theme": "dark"}


def test_invalid_port_rejected():
    with pytest.raises(InvalidURLError):
        parse_url("http://example.com:99999/a")
    with pytest.raises(InvalidURLError):
        parse_url("http://[::1]:abc/a")
