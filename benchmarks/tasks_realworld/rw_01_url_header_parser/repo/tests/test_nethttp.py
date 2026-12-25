import pytest

from nethttp import (
    HeaderDict,
    InvalidHeaderError,
    InvalidURLError,
    format_headers,
    join_url,
    normalize_url,
    parse_headers,
    parse_set_cookie,
    parse_url,
)


def test_basic_url_normalization():
    assert normalize_url("HTTP://EXAMPLE.COM:80/a/b/../c") == "http://example.com/a/c"
    assert normalize_url("https://example.com:443") == "https://example.com/"
    assert normalize_url("https://example.com:8443/v1/./items") == "https://example.com:8443/v1/items"


def test_ipv6_brackets_preserved():
    assert normalize_url("http://[2001:DB8::1]:80/status") == "http://[2001:db8::1]/status"
    assert normalize_url("https://[2001:DB8::1]:8443/api") == "https://[2001:db8::1]:8443/api"
    parsed = parse_url("http://[::1]:8080/health")
    assert parsed.netloc == "[::1]:8080"


def test_percent_encoding_and_encoded_dot_segments():
    assert normalize_url("http://example.com/%7ealice/file%2f1") == "http://example.com/~alice/file%2F1"
    assert normalize_url("http://example.com/a/b/%2e%2e/c") == "http://example.com/a/c"


def test_join_url_relative():
    assert join_url("https://example.com/docs/v1/intro.html", "../v2/api.html") == (
        "https://example.com/docs/v2/api.html"
    )


def test_invalid_urls():
    with pytest.raises(InvalidURLError):
        parse_url("")
    with pytest.raises(InvalidURLError):
        parse_url("http://[::1/bad")


def test_header_folding_unfolded():
    raw = (
        "Host: example.com\r\n"
        "X-Note: hello\r\n"
        "   world\r\n"
        "\tagain\r\n"
    )
    headers = parse_headers(raw)
    assert headers["host"] == "example.com"
    assert headers["X-NOTE"] == "hello world again"


def test_set_cookie_multi_value_preserved():
    raw = (
        "Content-Type: text/html\r\n"
        "Set-Cookie: sid=abc; Path=/; HttpOnly\r\n"
        "set-cookie: theme=dark; Expires=Wed, 21 Oct 2026 07:28:00 GMT\r\n"
    )
    headers = parse_headers(raw)
    cookies = headers.get_all("SET-COOKIE")
    assert len(cookies) == 2
    assert parse_set_cookie(cookies[0]).name == "sid"
    assert parse_set_cookie(cookies[1]).name == "theme"
    wire = format_headers(headers)
    assert wire.count("Set-Cookie:") == 2


def test_header_dict_malformed():
    with pytest.raises(InvalidHeaderError):
        parse_headers("BadLineWithoutColon\r\n")
    h = HeaderDict([("X-Test", "1")])
    assert "x-test" in h
