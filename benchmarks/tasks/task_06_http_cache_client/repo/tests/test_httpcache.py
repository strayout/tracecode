from httpcache import CachedHttpClient, HttpRequest, HttpResponse, merge_304_headers


def test_fresh_cache_hit():
    calls = []
    now = 100.0

    def transport(req):
        calls.append(req)
        return HttpResponse(200, {"Cache-Control": "max-age=60"}, b"hello")

    client = CachedHttpClient(transport, clock=lambda: now)
    req = HttpRequest("GET", "https://example.com/data")
    assert client.send(req).body == b"hello"
    now = 120.0
    assert client.send(req).body == b"hello"
    assert len(calls) == 1


def test_no_store_is_not_cached():
    calls = []

    def transport(req):
        calls.append(req)
        return HttpResponse(200, {"Cache-Control": "no-store, max-age=60"}, b"secret")

    client = CachedHttpClient(transport, clock=lambda: 100.0)
    req = HttpRequest("GET", "https://example.com/secret")
    client.send(req)
    client.send(req)
    assert len(calls) == 2
    assert client.store.count() == 0


def test_no_cache_stores_and_revalidates():
    calls = []

    def transport(req):
        calls.append(req)
        if req.headers.get("If-None-Match") == '"v1"':
            return HttpResponse(304, {"ETag": '"v1"', "Cache-Control": "no-cache"})
        return HttpResponse(200, {"ETag": '"v1"', "Cache-Control": "no-cache"}, b"payload")

    client = CachedHttpClient(transport, clock=lambda: 100.0)
    req = HttpRequest("GET", "https://example.com/item")
    assert client.send(req).body == b"payload"
    assert client.store.count() == 1
    assert client.send(req).body == b"payload"
    assert len(calls) == 2
    assert calls[1].headers.get("If-None-Match") == '"v1"'


def test_merge_304_updates_new_and_preserves_old():
    merged = merge_304_headers(
        {"Content-Type": "text/plain", "ETag": '"v1"', "Cache-Control": "max-age=10"},
        {"ETag": '"v2"', "Cache-Control": "max-age=300", "Date": "Mon, 01 Jan 2024 00:00:00 GMT"},
    )
    assert merged["content-type"] == "text/plain"
    assert merged["etag"] == '"v2"'
    assert merged["cache-control"] == "max-age=300"
    assert merged["date"] == "Mon, 01 Jan 2024 00:00:00 GMT"
