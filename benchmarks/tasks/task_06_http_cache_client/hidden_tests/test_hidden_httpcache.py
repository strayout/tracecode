from httpcache import (
    CachePolicy,
    CacheStore,
    CachedHttpClient,
    HttpRequest,
    HttpResponse,
    merge_304_headers,
)


def test_request_no_store_prevents_caching():
    policy = CachePolicy()
    req = HttpRequest("GET", "https://example.com/a", {"Cache-Control": "no-store"})
    resp = HttpResponse(200, {"Cache-Control": "max-age=300"}, b"ok")
    assert policy.is_storable(req, resp) is False


def test_request_no_cache_forces_revalidation_even_when_fresh():
    calls = []
    now = 100.0

    def transport(req):
        calls.append(req)
        if req.headers.get("If-None-Match") == '"e1"':
            return HttpResponse(304, {"ETag": '"e1"', "Cache-Control": "max-age=60"})
        return HttpResponse(200, {"ETag": '"e1"', "Cache-Control": "max-age=60"}, b"v1")

    client = CachedHttpClient(transport, clock=lambda: now)
    assert client.send(HttpRequest("GET", "https://example.com/r")).body == b"v1"
    now = 110.0
    resp = client.send(HttpRequest("GET", "https://example.com/r", {"Cache-Control": "no-cache"}))
    assert resp.body == b"v1"
    assert len(calls) == 2
    assert calls[1].headers.get("If-None-Match") == '"e1"'


def test_response_no_cache_with_max_age_still_revalidates():
    calls = []

    def transport(req):
        calls.append(req)
        if req.headers.get("If-None-Match") == '"e2"':
            return HttpResponse(304, {"ETag": '"e2"', "Cache-Control": "no-cache, max-age=600"})
        return HttpResponse(200, {"ETag": '"e2"', "Cache-Control": "no-cache, max-age=600"}, b"data")

    client = CachedHttpClient(transport, clock=lambda: 100.0)
    req = HttpRequest("GET", "https://example.com/nc")
    client.send(req)
    client.send(req)
    assert len(calls) == 2
    assert calls[1].headers.get("If-None-Match") == '"e2"'


def test_vary_normalization_case_and_order_insensitive():
    store = CacheStore()
    req_store = HttpRequest(
        "GET",
        "https://example.com/doc",
        {"Accept-Encoding": "gzip", "Accept-Language": "en"},
    )
    resp = HttpResponse(200, {"Vary": "Accept-Language, Accept-Encoding", "Cache-Control": "max-age=60"}, b"en-gz")
    store.put(req_store, resp, 100.0)

    req_lookup = HttpRequest(
        "GET",
        "https://example.com/doc",
        {"accept-encoding": "gzip", "accept-language": "en"},
    )
    hit = store.get(req_lookup)
    assert hit is not None
    assert hit.response.body == b"en-gz"


def test_vary_multiple_variants_coexist():
    store = CacheStore()
    req_gz = HttpRequest("GET", "https://example.com/doc", {"Accept-Encoding": "gzip"})
    req_br = HttpRequest("GET", "https://example.com/doc", {"Accept-Encoding": "br"})
    store.put(req_gz, HttpResponse(200, {"Vary": "Accept-Encoding"}, b"gz"), 100.0)
    store.put(req_br, HttpResponse(200, {"Vary": "accept-encoding"}, b"br"), 100.0)

    assert store.count() == 2
    assert store.get(req_gz).response.body == b"gz"
    assert store.get(req_br).response.body == b"br"


def test_vary_missing_vs_empty_header_are_distinct():
    store = CacheStore()
    req_missing = HttpRequest("GET", "https://example.com/v", {})
    req_empty = HttpRequest("GET", "https://example.com/v", {"X-Lang": ""})
    store.put(req_missing, HttpResponse(200, {"Vary": "X-Lang"}, b"missing"), 100.0)

    assert store.get(req_missing) is not None
    assert store.get(req_empty) is None


def test_vary_star_never_matches():
    store = CacheStore()
    req = HttpRequest("GET", "https://example.com/dyn", {"Accept": "text/html"})
    store.put(req, HttpResponse(200, {"Vary": "*", "Cache-Control": "max-age=60"}, b"dyn"), 100.0)
    assert store.get(req) is None


def test_304_merge_case_insensitive_and_preserves_custom_headers():
    stored = {
        "Content-Type": "application/json",
        "Content-Length": "42",
        "X-Custom": "keep-me",
        "ETag": '"old"',
        "Cache-Control": "max-age=1",
    }
    not_mod = {
        "etag": '"new"',
        "CACHE-CONTROL": "max-age=120",
        "X-Fresh": "yes",
    }
    merged = merge_304_headers(stored, not_mod)
    assert merged == {
        "content-type": "application/json",
        "content-length": "42",
        "x-custom": "keep-me",
        "etag": '"new"',
        "cache-control": "max-age=120",
        "x-fresh": "yes",
    }


def test_304_via_client_persists_updated_headers_and_body():
    now = 100.0
    calls = []

    def transport(req):
        calls.append(req)
        if len(calls) == 1:
            return HttpResponse(
                200,
                {"Content-Type": "text/plain", "ETag": '"1"', "Cache-Control": "max-age=10"},
                b"original-body",
            )
        return HttpResponse(304, {"ETag": '"2"', "Cache-Control": "max-age=300"})

    client = CachedHttpClient(transport, clock=lambda: now)
    req = HttpRequest("GET", "https://example.com/doc")
    client.send(req)
    now = 120.0
    r2 = client.send(req)
    assert r2.status == 200
    assert r2.body == b"original-body"
    assert r2.headers["content-type"] == "text/plain"
    assert r2.headers["etag"] == '"2"'
    assert r2.headers["cache-control"] == "max-age=300"

    now = 200.0
    r3 = client.send(req)
    assert r3.body == b"original-body"
    assert len(calls) == 2
